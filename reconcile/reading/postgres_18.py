"""The queries that read a cluster's state from PostgreSQL 18.

Every supported version has a file like this one, with the same names, each returning
the columns its comment gives, in that order.

%(prefix)s is what the role names of the environment start with. A privilege query
returns only what those roles hold, and what PUBLIC holds as a NULL grantee. The
privileges an owner has on what it owns are left out: they come with ownership and
are not grants to add or take back.
"""

from __future__ import annotations

# pg_roles with a flag from pg_shdepend, for the environment's roles: (rolname,
# rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, rolreplication,
# rolbypassrls, rolconnlimit, rolvaliduntil as seconds since 1970 or NULL for never,
# comment or NULL, rolconfig as an array of name=value or NULL,
# is used in a catalog other than the connected one).
ROLES = """
    SELECT
        role.rolname,
        role.rolsuper,
        role.rolinherit,
        role.rolcreaterole,
        role.rolcreatedb,
        role.rolcanlogin,
        role.rolreplication,
        role.rolbypassrls,
        role.rolconnlimit,
        CASE
            WHEN role.rolvaliduntil IS NULL THEN NULL
            WHEN role.rolvaliduntil = 'infinity' THEN NULL
            ELSE extract(epoch FROM role.rolvaliduntil)::float8
        END,
        shobj_description(role.oid, 'pg_authid'),
        role.rolconfig,
        EXISTS (
            SELECT
            FROM pg_shdepend AS dependency
            WHERE dependency.refclassid = 'pg_authid'::regclass
                AND dependency.refobjid = role.oid
                AND dependency.dbid <> 0
                AND dependency.dbid <> (
                    SELECT oid
                    FROM pg_database
                    WHERE datname = current_database()
                )
        )
    FROM pg_roles AS role
    WHERE starts_with(role.rolname, %(prefix)s)
"""

# pg_shdepend, for owners in the environment: (rolname, what it owns). An object in
# the connected catalog, or one that belongs to no catalog, such as a catalog
# itself, is its type and its name with the schema, from pg_identify_object, such
# as "table raw.orders". Objects
# in another catalog cannot be described from here: they are one row, "objects in
# catalog X".
OWNED_OBJECTS = """
    SELECT DISTINCT
        role.rolname,
        CASE
            WHEN dependency.dbid = 0 OR database.datname = current_database()
                THEN (
                    SELECT object.type || ' ' || object.identity
                    FROM pg_identify_object(
                        dependency.classid, dependency.objid, dependency.objsubid
                    ) AS object
                )
            ELSE 'objects in catalog ' || database.datname
        END
    FROM pg_shdepend AS dependency
    JOIN pg_roles AS role ON role.oid = dependency.refobjid
    LEFT JOIN pg_database AS database ON database.oid = dependency.dbid
    WHERE dependency.refclassid = 'pg_authid'::regclass
        AND dependency.deptype = 'o'
        AND starts_with(role.rolname, %(prefix)s)
"""

# pg_roles: (rolname,) of every role outside the environment.
OTHER_ROLES = """
    SELECT rolname
    FROM pg_roles
    WHERE NOT starts_with(rolname, %(prefix)s)
"""

# pg_auth_members, for members in the environment: (member, role), without the
# pairs that only carry ADMIN.
MEMBERSHIPS = """
    SELECT
        member.rolname,
        granted.rolname
    FROM pg_auth_members AS membership
    JOIN pg_roles AS member ON member.oid = membership.member
    JOIN pg_roles AS granted ON granted.oid = membership.roleid
    WHERE starts_with(member.rolname, %(prefix)s)
        AND (membership.inherit_option OR membership.set_option)
"""

# (current_database(),)
CATALOG = "SELECT current_database()"

# datacl: (grantee, privilege).
CATALOG_PRIVILEGES = """
    SELECT
        grantee.rolname,
        acl.privilege_type
    FROM pg_database AS catalog
    CROSS JOIN LATERAL aclexplode(
        coalesce(catalog.datacl, acldefault('d', catalog.datdba))
    ) AS acl
    LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
    WHERE catalog.datname = current_database()
        AND acl.grantee <> catalog.datdba
        AND (acl.grantee = 0 OR starts_with(grantee.rolname, %(prefix)s))
"""

# pg_namespace: (nspname,)
SCHEMAS = "SELECT nspname FROM pg_namespace"

# nspacl: (schema, grantee, privilege).
SCHEMA_PRIVILEGES = """
    SELECT
        schema.nspname,
        grantee.rolname,
        acl.privilege_type
    FROM pg_namespace AS schema
    CROSS JOIN LATERAL aclexplode(
        coalesce(schema.nspacl, acldefault('n', schema.nspowner))
    ) AS acl
    LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
    WHERE acl.grantee <> schema.nspowner
        AND (acl.grantee = 0 OR starts_with(grantee.rolname, %(prefix)s))
"""

# pg_class outside the system schemas: (schema, name, is a sequence).
RELATIONS = """
    SELECT
        schema.nspname,
        relation.relname,
        relation.relkind = 'S'
    FROM pg_class AS relation
    JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
    WHERE relation.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
        AND schema.nspname !~ '^pg_'
        AND schema.nspname <> 'information_schema'
"""

# relacl: (schema, name, is a sequence, grantee, privilege).
RELATION_PRIVILEGES = """
    SELECT
        schema.nspname,
        relation.relname,
        relation.relkind = 'S',
        grantee.rolname,
        acl.privilege_type
    FROM pg_class AS relation
    JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
    CROSS JOIN LATERAL aclexplode(
        coalesce(
            relation.relacl,
            acldefault(
                CASE WHEN relation.relkind = 'S' THEN 's' ELSE 'r' END::"char",
                relation.relowner
            )
        )
    ) AS acl
    LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
    WHERE acl.grantee <> relation.relowner
        AND relation.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
        AND schema.nspname !~ '^pg_'
        AND schema.nspname <> 'information_schema'
        AND (acl.grantee = 0 OR starts_with(grantee.rolname, %(prefix)s))
"""

# pg_default_acl: (creating role, schema, is for sequences, grantee, privilege).
DEFAULT_PRIVILEGES = """
    SELECT
        creator.rolname,
        schema.nspname,
        defaults.defaclobjtype = 'S',
        grantee.rolname,
        acl.privilege_type
    FROM pg_default_acl AS defaults
    JOIN pg_roles AS creator ON creator.oid = defaults.defaclrole
    JOIN pg_namespace AS schema ON schema.oid = defaults.defaclnamespace
    CROSS JOIN LATERAL aclexplode(defaults.defaclacl) AS acl
    LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
    WHERE acl.grantee <> defaults.defaclrole
        AND defaults.defaclobjtype IN ('r', 'S')
        AND (acl.grantee = 0 OR starts_with(grantee.rolname, %(prefix)s))
"""
