from __future__ import annotations
from collections.abc import Collection, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
import psycopg
from psycopg.types.json import Jsonb
from config import Config
from postgres.cluster import Cluster, ClusterDeclaration
from postgres.role import Role, RoleName
from reconciling.writing.change import TargetKind
from store.declaration import (
    Platform,
    PlatformName,
    ClusterSettings,
    load_catalogs,
    load_membership_admins,
    load_roles,
    require_end_dates,
    save_grant,
    save_memberships,
    save_role_row,
    save_schema,
)
from store.results import (
    PLAN_JSON,
    DropRoleResult,
    ReconcileCatalogResult,
    ReconcileClusterRoleResult,
    ReconcileClusterResult,
    Result,
    StepPart,
)
from store.tables import CREATE_TABLES, StoreTables
from validation import require_reconcile_minutes, require_unique_names

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Store:
    """No PostgreSQL equivalent: what is declared for each cluster of the config's
    platform, and how reconciling them went. It is kept in the tables of store.tables.

    Nothing is committed until commit is called, or the block of connect ends."""

    connection: psycopg.Connection  # to the catalog that the store's tables are in
    config: Config

    @classmethod
    @contextmanager
    def connect(cls, config: Config) -> Generator[Store]:
        """To the catalog that the libpq environment variables name. Commits when the
        block ends, and rolls back when it raises."""
        with psycopg.connect() as connection:
            yield cls(connection=connection, config=config)

    @property
    def _tables(self) -> StoreTables:
        return StoreTables(connection=self.connection, schema=self.config.store_schema)

    def commit(self) -> None:
        self.connection.commit()

    def rollback(self) -> None:
        self.connection.rollback()

    def create_tables(self) -> None:
        """Creates the schema config.store_schema and its tables where they do not
        exist yet. Run it in a catalog that the app does not manage."""
        self._tables.execute(query=CREATE_TABLES)

    def all_settings(self) -> list[ClusterSettings]:
        """One for each cluster of the config's platform."""
        rows = self._tables.execute(
            query="SELECT name, host, port, reconcile_minutes "
            "FROM {schema}.cluster WHERE platform = %s ORDER BY name",
            parameters=(self.config.platform_name,),
        )
        return [
            ClusterSettings(
                name=name,
                host=host,
                port=port,
                reconcile_minutes=reconcile_minutes,
            )
            for name, host, port, reconcile_minutes in rows
        ]

    def settings(self, cluster: Cluster) -> ClusterSettings:
        """Raises LookupError for a cluster that the platform does not have."""
        for settings in self.all_settings():
            if settings.name == cluster.name:
                return settings
        raise self._unknown(cluster=cluster.name)

    def _unknown(self, cluster: str) -> LookupError:
        return LookupError(
            f"platform {self.config.platform_name!r} has no cluster named {cluster!r}"
        )

    def platform(self) -> Platform:
        return Platform(
            name=PlatformName(self.config.platform_name), clusters=self.all_settings()
        )

    def roles(self, cluster: str) -> tuple[Role, ...]:
        """The roles that are declared for the cluster, by name."""
        return load_roles(tables=self._tables, cluster=cluster)

    def track_clusters(self, clusters: Collection[Cluster]) -> None:
        """Stores each of these that is not stored yet, with nothing declared, and
        the host and port of those that have moved. A stored cluster that is not given
        stays. The URI is not stored."""
        stored = {each.name: each for each in self.all_settings()}
        for cluster in clusters:
            before = stored.get(cluster.name)
            if before is not None and (before.host, before.port) == (
                cluster.host,
                cluster.port,
            ):
                continue
            # The row of one that is stored keeps its results and its timer.
            saved = self._tables.execute(
                query="""
                    INSERT INTO {schema}.cluster AS cluster (
                        name, platform, host, port, reconcile_minutes
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (name) DO UPDATE
                        SET host = excluded.host, port = excluded.port
                        WHERE cluster.platform = excluded.platform
                    """,
                parameters=(
                    cluster.name,
                    self.config.platform_name,
                    cluster.host,
                    cluster.port,
                    # 0 in the config = a new cluster starts with the timer off.
                    self.config.reconcile_minutes or None,
                ),
            )
            if saved.rowcount == 0:
                logger.error("cluster %s is part of another platform", cluster.name)
            elif before is None:
                logger.info("cluster %s is now tracked", cluster.name)

    def set_reconcile_minutes(
        self,
        cluster: str,
        minutes: int | None,
    ) -> bool:
        """Whether the platform has a cluster of that name. None turns the timer off for
        it."""
        if minutes is not None:
            require_reconcile_minutes(minutes=minutes)
        updated = self._tables.execute(
            query="UPDATE {schema}.cluster SET reconcile_minutes = %s "
            "WHERE name = %s AND platform = %s",
            parameters=(minutes, cluster, self.config.platform_name),
        )
        return updated.rowcount == 1

    def save_cluster_declaration(self, cluster_declaration: ClusterDeclaration) -> None:
        """Replaces everything that is declared for the cluster of that name, which must
        be tracked already: see track_clusters.

        Of a catalog only the name, the grants and the schemas are stored, and the
        order of roles, memberships and table creators is not: get_cluster_declaration returns them
        by name.

        Raises LookupError when the platform has no such cluster, and ValueError for a
        declaration with another config than the store's, which could not be loaded
        again the way it was declared.
        """
        name = cluster_declaration.name
        if cluster_declaration.config != self.config:
            raise ValueError(
                f"the declaration of cluster {name!r} has another config than the store"
            )
        require_end_dates(roles=cluster_declaration.roles)
        self._lock_cluster(cluster=name)
        # Everything else that is declared hangs on a role or a catalog.
        self._tables.execute(
            query="DELETE FROM {schema}.catalog WHERE cluster = %s", parameters=(name,)
        )
        self._tables.execute(
            query="DELETE FROM {schema}.role WHERE cluster = %s", parameters=(name,)
        )
        for role in cluster_declaration.roles:
            save_role_row(tables=self._tables, cluster=name, role=role)
        # After every role: a membership points at two of them.
        for role in cluster_declaration.roles:
            save_memberships(tables=self._tables, cluster=name, role=role)
        for role_name, admins in cluster_declaration.membership_admins.items():
            for admin in admins:
                self._tables.execute(
                    query="INSERT INTO {schema}.membership_admin (cluster, role, admin) "
                    "VALUES (%s, %s, %s)",
                    parameters=(name, role_name, admin),
                )
        for catalog in cluster_declaration.catalogs:
            self._tables.execute(
                query="INSERT INTO {schema}.catalog (cluster, name) VALUES (%s, %s)",
                parameters=(name, catalog.name),
            )
            for grant in catalog.grants:
                save_grant(
                    tables=self._tables,
                    cluster=name,
                    catalog=catalog.name,
                    schema=None,
                    target=TargetKind.CATALOG,
                    grant=grant,
                )
            for schema in catalog.schemas:
                save_schema(
                    tables=self._tables,
                    cluster=name,
                    catalog=catalog.name,
                    schema=schema,
                )

    def save_roles(
        self,
        cluster: str,
        roles: Collection[Role],
    ) -> None:
        """Creates each declared role or replaces it, with the roles it is a member of.
        Roles that are not given are left alone. A password stays when the given role has
        none.

        Raises LookupError when the platform has no such cluster, and ValueError when the
        declaration would break a rule; the caller must then roll back.
        """
        require_end_dates(roles=roles)
        self._lock_cluster(cluster=cluster)
        require_unique_names(kind="role", names=(role.name for role in roles))
        for role in roles:
            require_unique_names(kind="parent role", names=role.member_of)
            save_role_row(tables=self._tables, cluster=cluster, role=role)
        # After every role: a membership can point at another one that is given.
        declared = {
            each.name for each in load_roles(tables=self._tables, cluster=cluster)
        }
        for role in roles:
            undeclared = sorted(set(role.member_of) - declared)
            if undeclared:
                raise ValueError(
                    f"role {role.name!r} cannot be a member of roles that are not "
                    f"declared: {', '.join(undeclared)}"
                )
            self._tables.execute(
                query="DELETE FROM {schema}.membership WHERE cluster = %s AND member = %s",
                parameters=(cluster, role.name),
            )
            save_memberships(tables=self._tables, cluster=cluster, role=role)
        # Building the declaration checks every rule.
        self._load_declaration(cluster=cluster)

    def delete_role(self, cluster: str, name: RoleName) -> None:
        """Deletes the declared role with its memberships and grants.

        Raises LookupError when there is no such cluster or role, and ValueError when the
        role owns a declared schema, which the store would delete with it, or when the
        declaration would break a rule without the role; the caller must then roll back.
        """
        self._lock_cluster(cluster=cluster)
        owned = self._tables.execute(
            query="SELECT catalog, name FROM {schema}.schema "
            "WHERE cluster = %s AND owner = %s ORDER BY catalog, name",
            parameters=(cluster, name),
        ).fetchall()
        if owned:
            schemas = ", ".join(f"{catalog}.{schema}" for catalog, schema in owned)
            raise ValueError(f"role {name!r} is the declared owner of {schemas}")
        deleted = self._tables.execute(
            query="DELETE FROM {schema}.role WHERE cluster = %s AND name = %s",
            parameters=(cluster, name),
        )
        if deleted.rowcount == 0:
            raise LookupError(f"cluster {cluster!r} declares no role named {name!r}")
        # Building the declaration checks every rule.
        self._load_declaration(cluster=cluster)

    def get_cluster_declaration(self, cluster: Cluster) -> ClusterDeclaration:
        """Raises LookupError for a cluster that the platform does not have, and what
        ClusterDeclaration and its parts raise when what is stored breaks their
        rules."""
        self.settings(cluster=cluster)
        return self._load_declaration(cluster=cluster.name)

    def _load_declaration(self, cluster: str) -> ClusterDeclaration:
        return ClusterDeclaration(
            name=cluster,
            config=self.config,
            roles=load_roles(tables=self._tables, cluster=cluster),
            catalogs=load_catalogs(tables=self._tables, cluster=cluster),
            membership_admins=load_membership_admins(
                tables=self._tables, cluster=cluster
            ),
        )

    def _lock_cluster(self, cluster: str) -> None:
        """Lets one edit of the cluster through at a time: two that are each allowed can
        break a rule together, such as a circular membership."""
        found = self._tables.execute(
            query="SELECT FROM {schema}.cluster WHERE name = %s AND platform = %s "
            "FOR NO KEY UPDATE",
            parameters=(cluster, self.config.platform_name),
        ).fetchone()
        if found is None:
            raise self._unknown(cluster=cluster)

    def cluster_due_for_reconcile(self, cluster: Cluster) -> bool:
        """Whether its timer is on, and it was last reconciled at least its
        reconcile_minutes ago or never. Not for a cluster of another platform."""
        found = self._tables.execute(
            query="""
                SELECT
                FROM {schema}.cluster AS cluster
                WHERE name = %s
                    AND platform = %s
                    AND reconcile_minutes IS NOT NULL
                    AND NOT EXISTS (
                        SELECT
                        FROM {schema}.reconcile_result
                        WHERE reconcile_result.cluster = cluster.name
                            AND reconcile_result.started_at
                                > clock_timestamp() - make_interval(mins => reconcile_minutes)
                    )
                """,
            parameters=(cluster.name, self.config.platform_name),
        )
        return found.fetchone() is not None

    def save_reconcile_cluster_result(
        self,
        cluster: str,
        started_at: datetime,
        finished_at: datetime,
        reconcile_cluster_role_result: ReconcileClusterRoleResult,
        reconcile_catalog_results: Sequence[ReconcileCatalogResult] = (),
        drop_role_result: DropRoleResult | None = None,
    ) -> ReconcileClusterResult:
        """Stores how it went to reconcile the cluster."""
        row = self._tables.execute(
            query="INSERT INTO {schema}.reconcile_result (cluster, started_at, finished_at) "
            "VALUES (%s, %s, %s) RETURNING id",
            parameters=(cluster, started_at, finished_at),
        ).fetchone()
        if row is None:
            raise RuntimeError("the id of the new result was not returned")
        (id,) = row
        self._save_step(
            reconcile_result=id,
            part=StepPart.ROLES,
            result=reconcile_cluster_role_result,
        )
        for reconcile_catalog_result in reconcile_catalog_results:
            self._save_step(
                reconcile_result=id,
                part=StepPart.CATALOG,
                result=reconcile_catalog_result,
            )
        if drop_role_result is not None:
            self._save_step(
                reconcile_result=id, part=StepPart.CLEANUP, result=drop_role_result
            )
        return ReconcileClusterResult(
            id=id,
            cluster=cluster,
            started_at=started_at,
            finished_at=finished_at,
            roles=reconcile_cluster_role_result,
            catalogs=tuple(reconcile_catalog_results),
            cleanup=drop_role_result,
        )

    def _save_step(self, reconcile_result: int, part: StepPart, result: Result) -> None:
        plan = result.plan
        self._tables.execute(
            query="""
                INSERT INTO {schema}.reconcile_step (
                    reconcile_result, part, catalog, started_at, finished_at, success, error,
                    plan
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
            parameters=(
                reconcile_result,
                part,
                result.catalog if isinstance(result, ReconcileCatalogResult) else None,
                result.started_at,
                result.finished_at,
                result.success,
                result.error,
                None
                if plan is None
                else Jsonb(PLAN_JSON.dump_python(plan, mode="json")),
            ),
        )

    def reconcile_cluster_results(
        self, limit: int, cluster: str | None = None
    ) -> list[ReconcileClusterResult]:
        """One for each time a cluster was reconciled, the latest first. Only those of
        one cluster, when given."""
        rows = self._tables.execute(
            query="""
                SELECT
                    reconcile_result.id, reconcile_result.cluster, reconcile_result.started_at,
                    reconcile_result.finished_at
                FROM {schema}.reconcile_result
                JOIN {schema}.cluster AS cluster ON cluster.name = reconcile_result.cluster
                WHERE cluster.platform = %s
                    AND (%s::text IS NULL OR reconcile_result.cluster = %s)
                ORDER BY reconcile_result.id DESC
                LIMIT %s
                """,
            parameters=(self.config.platform_name, cluster, cluster, limit),
        ).fetchall()
        return self._with_steps(rows=rows)

    def _with_steps(
        self, rows: Sequence[tuple[int, str, datetime, datetime]]
    ) -> list[ReconcileClusterResult]:
        """Each row is the id, cluster, started_at and finished_at of a result."""
        roles: dict[int, ReconcileClusterRoleResult] = {}
        cleanups: dict[int, DropRoleResult] = {}
        catalogs: dict[int, list[ReconcileCatalogResult]] = {id: [] for id, *_ in rows}
        for (
            reconcile_result,
            part,
            catalog,
            started_at,
            finished_at,
            success,
            error,
            plan,
        ) in self._tables.execute(
            query="""
                SELECT
                    reconcile_result, part, catalog, started_at, finished_at, success, error,
                    plan
                FROM {schema}.reconcile_step
                WHERE reconcile_result = ANY(%s)
                ORDER BY id
                """,
            parameters=(list(catalogs),),
        ):
            summary = None if plan is None else PLAN_JSON.validate_python(plan)
            if part == StepPart.CATALOG:
                catalogs[reconcile_result].append(
                    ReconcileCatalogResult(
                        catalog=catalog,
                        started_at=started_at,
                        finished_at=finished_at,
                        success=success,
                        error=error,
                        plan=summary,
                    )
                )
                continue
            if part == StepPart.ROLES:
                roles[reconcile_result] = ReconcileClusterRoleResult(
                    started_at=started_at,
                    finished_at=finished_at,
                    success=success,
                    error=error,
                    plan=summary,
                )
                continue
            cleanups[reconcile_result] = DropRoleResult(
                started_at=started_at,
                finished_at=finished_at,
                success=success,
                error=error,
                plan=summary,
            )
        return [
            ReconcileClusterResult(
                id=id,
                cluster=cluster,
                started_at=started_at,
                finished_at=finished_at,
                roles=roles[id],
                catalogs=tuple(catalogs[id]),
                cleanup=cleanups.get(id),
            )
            for id, cluster, started_at, finished_at in rows
        ]
