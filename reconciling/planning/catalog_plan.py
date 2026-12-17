from __future__ import annotations
from dataclasses import dataclass
from postgres.catalog import Catalog
from reconciling.change import (
    CatalogChange,
    CreateSchema,
    GrantPrivileges,
    RevokePrivileges,
)
from reconciling.planning.plan import (
    Plan,
    PlanWarning,
    removal_warnings,
    require_prefix,
    without_removals,
)
from reconciling.planning.privileges import plan_privileges
from reconciling.state import CatalogState
from role_names import RoleNames


@dataclass(frozen=True, kw_only=True)
class CatalogPlan(Plan):
    """No PostgreSQL equivalent: the changes to the schemas and privileges in one catalog.
    It must be applied on a connection to that catalog.

    It warns about a schema that does not exist yet, unless create_schemas creates it."""

    catalog: str  # current_database(): the catalog that every change is in
    changes: tuple[CatalogChange, ...]

    @classmethod
    def make(
        cls,
        catalog: Catalog,
        catalog_state: CatalogState,
        role_names: RoleNames,
        create_schemas: bool,
        remove_undeclared: bool = True,
    ) -> CatalogPlan:
        """The roles that the catalog names are taken to exist when the plan is applied:
        PostgreSQL refuses it otherwise. Needs no connection.

        Raises for a state that was read for another environment or in another catalog."""
        require_prefix(role_names=role_names, state=catalog_state)
        if catalog_state.catalog != catalog.name:
            raise ValueError(
                f"the state was read in catalog {catalog_state.catalog!r}, "
                f"not in {catalog.name!r}"
            )
        privileges = plan_privileges(
            catalog=catalog, catalog_state=catalog_state, create_schemas=create_schemas
        )
        changes: list[CatalogChange] = [
            *(each for each in privileges if isinstance(each, CreateSchema)),
            *(each for each in privileges if isinstance(each, GrantPrivileges)),
            *(each for each in privileges if isinstance(each, RevokePrivileges)),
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
            host=catalog_state.host,
            port=catalog_state.port,
            catalog=catalog.name,
            changes=tuple(changes),
            orphaned_roles=(),
            warnings=tuple(warnings),
        )
        plan.log(of=f"catalog {catalog.name}")
        return plan
