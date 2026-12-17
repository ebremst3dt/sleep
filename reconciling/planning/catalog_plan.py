from __future__ import annotations
from dataclasses import dataclass
from postgres.catalog import Catalog
from postgres.cluster import ClusterRoleDeclaration
from reconciling.change import (
    CatalogChange,
    CreateSchema,
    GrantPrivileges,
    RevokePrivileges,
    TakeBackPrivileges,
)
from reconciling.planning.plan import (
    OrphanedRole,
    Plan,
    PlanSummary,
    PlanWarning,
    known_roles,
    raise_all,
    removal_warnings,
    require_prefix,
    without_removals,
)
from reconciling.planning.privileges import plan_privileges, table_creators
from reconciling.planning.roles import undeclared_roles
from reconciling.state import CatalogState, ClusterState


@dataclass(frozen=True, kw_only=True)
class CatalogPlan(Plan):
    """No PostgreSQL equivalent: the changes to the schemas and privileges in one catalog.
    It must be applied on a connection to that catalog.

    orphaned_roles only has those that own something in it. It warns about a schema that
    does not exist yet, unless the config's create_schemas creates it."""

    catalog: str  # current_database(): the catalog that every change is in
    changes: tuple[CatalogChange, ...]

    @classmethod
    def make(
        cls,
        cluster_role_declaration: ClusterRoleDeclaration,
        catalog: Catalog,
        cluster_state: ClusterState,
        catalog_state: CatalogState,
        remove_undeclared: bool = True,
    ) -> CatalogPlan:
        """Both states must have been read in the catalog. Roles that are declared and not
        there yet are taken to be created before, by a ClusterRolePlan. Needs no connection.

        Raises for a table creator that is neither declared nor in the cluster, and for a
        state that was read for another environment or in another catalog."""
        for state in (cluster_state, catalog_state):
            require_prefix(
                cluster_role_declaration=cluster_role_declaration, state=state
            )
            if state.catalog != catalog.name:
                raise ValueError(
                    f"the state was read in catalog {state.catalog!r}, "
                    f"not in {catalog.name!r}"
                )
        _require_creators_exist(
            cluster_role_declaration=cluster_role_declaration,
            catalog=catalog,
            cluster_state=cluster_state,
            catalog_state=catalog_state,
        )
        create_schemas = cluster_role_declaration.config.create_schemas
        privileges = plan_privileges(
            catalog=catalog, catalog_state=catalog_state, create_schemas=create_schemas
        )
        undeclared = undeclared_roles(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        )
        changes: list[CatalogChange] = [
            *(each for each in privileges if isinstance(each, CreateSchema)),
            *(each for each in privileges if isinstance(each, GrantPrivileges)),
            *(each for each in privileges if isinstance(each, RevokePrivileges)),
            *(
                TakeBackPrivileges(name=name)
                for name in undeclared
                if name not in cluster_state.owned_objects
                and catalog.name in cluster_state.catalogs_used.get(name, ())
            ),
        ]
        warnings = [
            PlanWarning(
                message=f"schema {schema.name} does not exist yet, so its grants "
                "were not planned",
                catalog=catalog.name,
            )
            for schema in catalog.schemas
            if schema.name not in catalog_state.schemas and not create_schemas
        ]
        if not remove_undeclared:
            warnings += removal_warnings(changes=changes, catalog=catalog.name)
            changes = without_removals(changes=changes)
        plan = cls(
            host=cluster_state.host,
            port=cluster_state.port,
            catalog=catalog.name,
            changes=tuple(changes),
            orphaned_roles=tuple(
                OrphanedRole(
                    name=name, owned_objects=cluster_state.owned_in_catalog[name]
                )
                for name in undeclared
                if name in cluster_state.owned_in_catalog
            ),
            warnings=tuple(warnings),
        )
        plan.log(of=f"catalog {catalog.name}")
        return plan

    def summary(self) -> PlanSummary:
        return self._summary(catalog=self.catalog)


def _require_creators_exist(
    cluster_role_declaration: ClusterRoleDeclaration,
    catalog: Catalog,
    cluster_state: ClusterState,
    catalog_state: CatalogState,
) -> None:
    known = known_roles(
        cluster_role_declaration=cluster_role_declaration,
        cluster_state=cluster_state,
    )
    raise_all(
        errors=[
            f"{creator} is a table creator for schema {schema.name}, "
            "but is neither declared nor in the cluster"
            for schema in catalog.schemas
            # Only the schemas that are planned: see plan_privileges.
            if schema.name in catalog_state.schemas
            or cluster_role_declaration.config.create_schemas
            for creator in table_creators(declared=schema, catalog_state=catalog_state)
            if creator not in known
        ]
    )
