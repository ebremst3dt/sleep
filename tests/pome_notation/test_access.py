from __future__ import annotations
from dataclasses import replace
from gui.server.pome_notation.access import access_roles, plain_access_role
from shared.postgres.role import Role
from tests.pome_notation.examples import ACCESS, JUNE_ENDS, RAW_READ, RAW_WRITE, name


def test_the_roles_of_schemas_and_catalogs_are_found() -> None:
    others = (
        Role(name=name(short="team")),
        Role(name=name(short="human_x"), login=True),
    )
    assert access_roles(roles=(*ACCESS, *others)) == {role.name for role in ACCESS}


def test_read_role_needs_a_write_role_that_is_its_member() -> None:
    read, write = Role(name=RAW_READ), Role(name=RAW_WRITE)
    assert access_roles(roles=(read,)) == frozenset()
    assert access_roles(roles=(read, write)) == frozenset()
    tied = replace(write, member_of=(RAW_READ,))
    assert access_roles(roles=(read, tied)) == {RAW_READ, RAW_WRITE}


def test_team_with_a_member_that_ends_like_a_write_role_is_not_one() -> None:
    team = Role(name=name(short="team"))
    tied = Role(name=name(short="team_write"), member_of=(team.name,))
    assert access_roles(roles=(team, tied)) == frozenset()


def test_role_that_can_log_in_is_never_one() -> None:
    assert (
        access_roles(roles=(Role(name=name(short="human_create"), login=True),))
        == frozenset()
    )


def test_plain_is_as_schema_roles_makes_them() -> None:
    for role in ACCESS:
        assert plain_access_role(role=role) == role
        changed = replace(
            role,
            member_of=(*role.member_of, name(short="team")),
            member_until={name(short="team"): JUNE_ENDS},
            comment="x",
            create_catalog=True,
            unlimited_connections=False,
            connection_limit=3,
            valid_until=JUNE_ENDS,
        )
        assert plain_access_role(role=changed) == role


def test_plain_keeps_what_the_app_does_not_edit() -> None:
    role = replace(ACCESS[0], inherit=False)
    assert plain_access_role(role=replace(role, comment="x")) == role
