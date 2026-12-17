from __future__ import annotations
from collections.abc import Collection, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
import psycopg
from psycopg.types.json import Jsonb
from config import Config
from postgres.cluster import Cluster, ClusterDeclaration
from postgres.role import Role, RoleName
from reconciling.change import TargetKind
from reconciling.planning.summary import PlanSummary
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
from store.runs import PLAN_JSON, Pulse, Run, RunOutcome
from store.tables import CREATE_TABLES, StoreTables
from validation import require_pulse_minutes, require_unique_names

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Store:
    """No PostgreSQL equivalent: what is declared for each cluster of the config's
    platform, and how its pulses went. It is kept in the tables of store.tables.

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
            query="SELECT name, host, port, apply_changes, pulse_minutes "
            "FROM {schema}.cluster WHERE platform = %s ORDER BY name",
            parameters=(self.config.platform_name,),
        )
        return [
            ClusterSettings(
                name=name,
                host=host,
                port=port,
                apply_changes=apply_changes,
                pulse_minutes=pulse_minutes,
            )
            for name, host, port, apply_changes, pulse_minutes in rows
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

    def catalogs(self, cluster: str) -> list[str]:
        """The names of the catalogs that are declared for the cluster."""
        rows = self._tables.execute(
            query="SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name",
            parameters=(cluster,),
        )
        return [name for (name,) in rows]

    def roles(self, cluster: str) -> tuple[Role, ...]:
        """The roles that are declared for the cluster, by name."""
        return load_roles(tables=self._tables, cluster=cluster)

    def track_clusters(self, clusters: Collection[Cluster]) -> None:
        """Stores each of these that is not stored yet, with nothing declared and its
        changes not applied, and the host and port of those that have moved. A stored
        cluster that is not given stays. The URI is not stored."""
        stored = {each.name: each for each in self.all_settings()}
        for cluster in clusters:
            before = stored.get(cluster.name)
            if before is not None and (before.host, before.port) == (
                cluster.host,
                cluster.port,
            ):
                continue
            # The row of one that is stored keeps its pulses, its timer and whether its
            # changes are applied.
            saved = self._tables.execute(
                query="""
                    INSERT INTO {schema}.cluster AS cluster (
                        name, platform, host, port, pulse_minutes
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
                    self.config.pulse_minutes or None,
                ),
            )
            if saved.rowcount == 0:
                logger.error("cluster %s is part of another platform", cluster.name)
            elif before is None:
                logger.info("cluster %s is now tracked", cluster.name)

    def set_apply_changes(self, cluster: str, apply: bool) -> bool:
        """Whether the platform has a cluster of that name."""
        updated = self._tables.execute(
            query="UPDATE {schema}.cluster SET apply_changes = %s "
            "WHERE name = %s AND platform = %s",
            parameters=(apply, cluster, self.config.platform_name),
        )
        return updated.rowcount == 1

    def set_pulse_minutes(
        self,
        cluster: str,
        minutes: int | None,
    ) -> bool:
        """Whether the platform has a cluster of that name. None turns the timer off for
        it."""
        if minutes is not None:
            require_pulse_minutes(minutes=minutes)
        updated = self._tables.execute(
            query="UPDATE {schema}.cluster SET pulse_minutes = %s "
            "WHERE name = %s AND platform = %s",
            parameters=(minutes, cluster, self.config.platform_name),
        )
        return updated.rowcount == 1

    def save_declaration(self, declaration: ClusterDeclaration) -> None:
        """Replaces everything that is declared for the cluster of that name, which must
        be tracked already: see track_clusters.

        Of a catalog only the name, the grants and the schemas are stored, and the
        order of roles, memberships and table creators is not: declaration returns them
        by name.

        Raises LookupError when the platform has no such cluster, and ValueError for a
        declaration with another config than the store's, which could not be loaded
        again the way it was declared.
        """
        name = declaration.name
        if declaration.config != self.config:
            raise ValueError(
                f"the declaration of cluster {name!r} has another config than the store"
            )
        require_end_dates(roles=declaration.roles)
        self._lock_cluster(cluster=name)
        # Everything else that is declared hangs on a role or a catalog.
        self._tables.execute(
            query="DELETE FROM {schema}.catalog WHERE cluster = %s", parameters=(name,)
        )
        self._tables.execute(
            query="DELETE FROM {schema}.role WHERE cluster = %s", parameters=(name,)
        )
        for role in declaration.roles:
            save_role_row(tables=self._tables, cluster=name, role=role)
        # After every role: a membership points at two of them.
        for role in declaration.roles:
            save_memberships(tables=self._tables, cluster=name, role=role)
        for role_name, admins in declaration.membership_admins.items():
            for admin in admins:
                self._tables.execute(
                    query="INSERT INTO {schema}.membership_admin (cluster, role, admin) "
                    "VALUES (%s, %s, %s)",
                    parameters=(name, role_name, admin),
                )
        for catalog in declaration.catalogs:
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
        role owns a declared schema, which the store would delete with it.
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

    def declaration(self, cluster: Cluster) -> ClusterDeclaration:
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

    def is_due_for_reconciliation(self, cluster: Cluster) -> bool:
        """Whether its timer is on, and its latest pulse started at least its
        pulse_minutes ago or it never had one. Not for a cluster of another platform."""
        found = self._tables.execute(
            query="""
                SELECT
                FROM {schema}.cluster AS cluster
                WHERE name = %s
                    AND platform = %s
                    AND pulse_minutes IS NOT NULL
                    AND NOT EXISTS (
                        SELECT
                        FROM {schema}.pulse AS pulse
                        WHERE pulse.cluster = cluster.name
                            AND pulse.started_at
                                > clock_timestamp() - make_interval(mins => pulse_minutes)
                    )
                """,
            parameters=(cluster.name, self.config.platform_name),
        )
        return found.fetchone() is not None

    def start_pulse(self, cluster: str) -> Pulse:
        """The new pulse, which is not finished."""
        row = self._tables.execute(
            query="INSERT INTO {schema}.pulse (cluster) VALUES (%s) "
            "RETURNING id, cluster, started_at, finished_at",
            parameters=(cluster,),
        ).fetchone()
        if row is None:
            raise RuntimeError("the new pulse was not returned")
        return Pulse(*row)

    def finish_pulse(self, pulse: Pulse) -> Pulse:
        """The pulse with the time it finished, which is now."""
        row = self._tables.execute(
            query="UPDATE {schema}.pulse SET finished_at = clock_timestamp() WHERE id = %s "
            "RETURNING id, cluster, started_at, finished_at",
            parameters=(pulse.id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"pulse {pulse.id} is not stored")
        return Pulse(*row)

    def record_run(
        self,
        pulse: Pulse,
        catalog: str,
        started_at: datetime,
        outcome: RunOutcome,
        error: str | None,
        plan: PlanSummary | None,
    ) -> None:
        """The run finished now."""
        plan_json = (
            None if plan is None else Jsonb(PLAN_JSON.dump_python(plan, mode="json"))
        )
        self._tables.execute(
            query="""
                INSERT INTO {schema}.run (
                    pulse, catalog, started_at, finished_at, outcome, error, plan
                )
                VALUES (%s, %s, %s, clock_timestamp(), %s, %s, %s)
                """,
            parameters=(pulse.id, catalog, started_at, outcome, error, plan_json),
        )

    def pulses(
        self,
        limit: int,
        cluster: str | None = None,
    ) -> list[Pulse]:
        """The platform's pulses, the latest first. Only those of one cluster, when
        given."""
        rows = self._tables.execute(
            query="""
                SELECT pulse.id, pulse.cluster, pulse.started_at, pulse.finished_at
                FROM {schema}.pulse AS pulse
                JOIN {schema}.cluster AS cluster ON cluster.name = pulse.cluster
                WHERE cluster.platform = %s AND (%s::text IS NULL OR pulse.cluster = %s)
                ORDER BY pulse.id DESC
                LIMIT %s
                """,
            parameters=(self.config.platform_name, cluster, cluster, limit),
        )
        return [
            Pulse(
                id=id,
                cluster=of_cluster,
                started_at=started_at,
                finished_at=finished_at,
            )
            for id, of_cluster, started_at, finished_at in rows
        ]

    def runs(
        self,
        limit: int,
        cluster: str | None = None,
        pulse: int | None = None,
    ) -> list[Run]:
        """The platform's runs, the latest first. Only those of one cluster, or of one
        pulse, when given."""
        rows = self._tables.execute(
            query="""
                SELECT
                    run.id, run.pulse, pulse.cluster, run.catalog, run.started_at,
                    run.finished_at, run.outcome, run.error, run.plan
                FROM {schema}.run AS run
                JOIN {schema}.pulse AS pulse ON pulse.id = run.pulse
                JOIN {schema}.cluster AS cluster ON cluster.name = pulse.cluster
                WHERE cluster.platform = %s
                    AND (%s::text IS NULL OR pulse.cluster = %s)
                    AND (%s::bigint IS NULL OR run.pulse = %s)
                ORDER BY run.id DESC
                LIMIT %s
                """,
            parameters=(
                self.config.platform_name,
                cluster,
                cluster,
                pulse,
                pulse,
                limit,
            ),
        )
        return [
            Run(
                id=id,
                pulse=in_pulse,
                cluster=of_cluster,
                catalog=catalog,
                started_at=started_at,
                finished_at=finished_at,
                outcome=RunOutcome(value=outcome),
                error=error,
                plan=None if plan is None else PLAN_JSON.validate_python(plan),
            )
            for (
                id,
                in_pulse,
                of_cluster,
                catalog,
                started_at,
                finished_at,
                outcome,
                error,
                plan,
            ) in rows
        ]
