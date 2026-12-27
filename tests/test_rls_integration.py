"""Tests d'intégration PostgreSQL RLS réels (fail-closed).

Exécutés uniquement si TEST_DATABASE_URL (rôle app_user) est défini ; en CI, un service
``pgvector/pgvector:pg16`` est démarré et les migrations appliquées au préalable.
TEST_ADMIN_DATABASE_URL (propriétaire) sert uniquement à insérer les données de test.
"""

from __future__ import annotations

import os

import psycopg
import pytest

from compliance_rag.config import Settings
from compliance_rag.core.db import SET_ROLE_SQL, Database

pytestmark = pytest.mark.integration

APP_URL = os.getenv("TEST_DATABASE_URL", "")
ADMIN_URL = os.getenv("TEST_ADMIN_DATABASE_URL", "")

PUBLIC_SOURCE = "test-public-anssi"
RESTRICTED_SOURCE = "test-restricted-adr"


@pytest.fixture(scope="module")
def seeded() -> None:
    if not ADMIN_URL:
        pytest.skip("TEST_ADMIN_DATABASE_URL non défini.")
    vec = "[" + ",".join(["0.01"] * 1024) + "]"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction():
        conn.execute("DELETE FROM documents WHERE source LIKE 'test-%'")
        for source, level in ((PUBLIC_SOURCE, "public"), (RESTRICTED_SOURCE, "restricted")):
            doc_id = conn.execute(
                (
                    "INSERT INTO documents (source, title, access_level) "
                    "VALUES (%s, %s, %s) RETURNING id"
                ),
                (source, source, level),
            ).fetchone()[0]  # type: ignore[index]
            conn.execute(
                """INSERT INTO chunks (document_id, chunk_index, content, embedding, source,
                                       article_ou_section, page, access_level)
                   VALUES (%s, 0, %s, %s::vector, %s, 'Section 1', 1, %s)""",
                (doc_id, f"contenu {level} conformité", vec, source, level),
            )


@pytest.fixture
def db() -> Database:
    database = Database(Settings(_env_file=None, database_url=APP_URL))
    database.open()
    yield database
    database.close()


def _levels(conn: psycopg.Connection) -> set[str]:
    return {
        r["access_level"]
        for r in conn.execute("SELECT access_level FROM chunks WHERE source LIKE 'test-%'")
    }


def test_app_user_is_not_privileged() -> None:
    with psycopg.connect(APP_URL) as conn:
        row = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert row == (False, False)


def test_rls_enabled_and_forced() -> None:
    with psycopg.connect(APP_URL) as conn:
        rows = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('chunks', 'documents')"
        ).fetchall()
    assert len(rows) == 2
    assert all(r[1] and r[2] for r in rows)


def test_without_role_returns_zero_rows(seeded: None, db: Database) -> None:
    with db.role_transaction(None) as conn:
        assert conn.execute("SELECT count(*) FROM chunks").fetchone()["count"] == 0  # type: ignore[index]


def test_unknown_role_returns_zero_rows(seeded: None, db: Database) -> None:
    with db.role_transaction("superadmin") as conn:
        assert conn.execute("SELECT count(*) FROM chunks").fetchone()["count"] == 0  # type: ignore[index]


def test_analyst_sees_only_public(seeded: None, db: Database) -> None:
    with db.role_transaction("analyst") as conn:
        assert _levels(conn) == {"public"}
        docs = {
            r["access_level"] for r in conn.execute("SELECT access_level FROM documents").fetchall()
        }
    assert docs == {"public"}


@pytest.mark.parametrize("role", ["auditor", "admin"])
def test_auditor_and_admin_see_restricted(seeded: None, db: Database, role: str) -> None:
    with db.role_transaction(role) as conn:
        assert _levels(conn) == {"public", "restricted"}


def test_role_does_not_leak_between_transactions(seeded: None, db: Database) -> None:
    with db.role_transaction("admin") as conn:
        assert "restricted" in _levels(conn)
    # Même pool, transaction suivante sans rôle : doit être vide.
    with db.role_transaction(None) as conn:
        assert conn.execute("SELECT count(*) FROM chunks").fetchone()["count"] == 0  # type: ignore[index]
    # Et hors transaction, sur une connexion du pool, app.role ne doit pas subsister.
    assert db._pool is not None
    with db._pool.connection() as conn:
        value = conn.execute("SELECT current_setting('app.role', true) AS r").fetchone()["r"]  # type: ignore[index]
    assert value in (None, "")


def test_plain_set_would_be_session_scoped_but_set_config_local_is_used() -> None:
    assert SET_ROLE_SQL == "SELECT set_config('app.role', %s, true)"


def test_app_user_cannot_write(seeded: None) -> None:
    with psycopg.connect(APP_URL) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("UPDATE chunks SET access_level = 'public'")
