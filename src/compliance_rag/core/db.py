"""Accès PostgreSQL avec contexte de rôle RLS.

Garanties :
- connexion uniquement via ``DATABASE_URL`` (rôle ``app_user``, non superuser) ;
- chaque lecture s'exécute dans une transaction explicite qui commence par
  ``SELECT set_config('app.role', %s, true)`` : le 3e argument ``true`` rend le
  paramètre local à la transaction (équivalent paramétré et sûr de ``SET LOCAL``) ;
- à la fin de la transaction, le rôle disparaît : aucun rôle ne fuit d'une requête
  à l'autre via le pool de connexions ;
- rôle absent ou inconnu => chaîne vide => les policies renvoient 0 ligne.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from compliance_rag.config import ROLES, Settings, get_settings
from compliance_rag.core.models import CorpusStatus, LevelCounts, SourceSummary

SET_ROLE_SQL = "SELECT set_config('app.role', %s, true)"

CORPUS_STATUS_SQL = """
SELECT d.source,
       d.title,
       d.access_level,
       COUNT(c.id)::int AS chunks
FROM documents d
LEFT JOIN chunks c ON c.document_id = d.id
GROUP BY d.id, d.source, d.title, d.access_level
ORDER BY d.access_level ASC, d.source ASC
"""


class Database:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._pool: ConnectionPool[Any] | None = None

    def open(self) -> None:
        if self._pool is None:
            self._pool = ConnectionPool(
                conninfo=self._settings.database_url,
                min_size=self._settings.db_pool_min_size,
                max_size=self._settings.db_pool_max_size,
                kwargs={"row_factory": dict_row, "autocommit": False},
                open=True,
            )

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    @contextmanager
    def role_transaction(self, role: str | None) -> Iterator[psycopg.Connection[Any]]:
        """Ouvre une transaction où ``app.role`` vaut ``role`` (ou '' si invalide : fail-closed)."""
        if self._pool is None:
            self.open()
        assert self._pool is not None
        effective_role = role if role in ROLES else ""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(SET_ROLE_SQL, (effective_role,))
            yield conn

    def ping(self) -> bool:
        try:
            if self._pool is None:
                self.open()
            assert self._pool is not None
            with self._pool.connection() as conn:
                conn.execute("SELECT 1")
            return True
        except psycopg.Error:
            return False

    def corpus_status(self) -> CorpusStatus:
        """Retourne uniquement des compteurs agrégés et la liste des sources indexées."""
        status = CorpusStatus()
        try:
            with self.role_transaction("auditor") as conn:
                rows = conn.execute(CORPUS_STATUS_SQL).fetchall()
        except psycopg.Error:
            return status

        by_level: dict[str, LevelCounts] = {
            "public": LevelCounts(),
            "restricted": LevelCounts(),
        }
        sources: list[SourceSummary] = []
        for row in rows:
            level = row["access_level"]
            chunks = int(row["chunks"])
            if level in by_level:
                by_level[level].documents += 1
                by_level[level].chunks += chunks
            sources.append(
                SourceSummary(
                    source=row["source"],
                    title=row["title"],
                    access_level=level,
                    chunks=chunks,
                )
            )
        status.sources = sources
        status.by_access_level = {
            "public": by_level["public"],
            "restricted": by_level["restricted"],
        }
        status.total_documents = len(sources)
        status.total_chunks = sum(s.chunks for s in sources)
        return status

    def assert_rls_enforced_for_current_user(self) -> None:
        """Refuse de démarrer si l'API est connectée avec un rôle qui contourne la RLS."""
        if self._pool is None:
            self.open()
        assert self._pool is not None
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
        if row is None:
            raise RuntimeError("Impossible de déterminer le rôle de connexion courant.")
        if row["rolsuper"] or row["rolbypassrls"]:
            raise RuntimeError(
                "La connexion applicative utilise un rôle superuser ou BYPASSRLS : "
                "la Row-Level Security serait contournée. Utilisez app_user."
            )
