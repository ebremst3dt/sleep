from __future__ import annotations
import logging
import psycopg
import pytest
from api.reconciling.writing.apply import apply_changes
from api.reconciling.writing.change import AlterRole, CreateRole
from shared.postgres.role import Role, RoleAttribute
from tests.pome_notation.examples import name

HASH = f"SCRAM-SHA-256$4096:c2FsdHNhbHRzYWx0c2E=${'A' * 43}=:{'B' * 43}="


def test_a_password_hash_is_set_and_not_logged(
    port: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    role = Role(
        name=name(short="serviceacc_pipeline"), login=True, hashed_password=HASH
    )
    password = (RoleAttribute.HASHED_PASSWORD,)
    with psycopg.connect() as connection:
        apply_changes(
            changes=(
                CreateRole(role=role),
                AlterRole(role=role, changed_attributes=password),
            ),
            connection=connection,
        )
        stored = connection.execute(
            "SELECT rolpassword FROM pg_authid WHERE rolname = %s", (role.name,)
        ).fetchone()
    assert stored == (HASH,)
    logged = [message for message in caplog.messages if message.startswith("running: ")]
    assert len(logged) == 2
    assert all("PASSWORD '***'" in message for message in logged)
    assert "SCRAM-SHA-256" not in caplog.text
