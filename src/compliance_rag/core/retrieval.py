"""HybridRetriever : recherche hybride (pgvector dense + FTS lexicale) fusionnée par RRF.

Le cloisonnement n'est PAS implémenté ici par un filtre applicatif : la requête s'exécute
dans une transaction où ``app.role`` est positionné, et PostgreSQL RLS élimine lui-même les
chunks non autorisés avant le classement. Un bug applicatif ne peut donc pas exposer un
chunk ``restricted`` à un ``analyst``.
"""

from __future__ import annotations

from typing import Any, Protocol

from compliance_rag.config import Settings, get_settings
from compliance_rag.core.db import Database
from compliance_rag.core.embeddings import EmbeddingProvider
from compliance_rag.core.models import RetrievedChunk

RRF_K = 60

HYBRID_SEARCH_SQL = """
WITH vector_hits AS (
    SELECT id,
           row_number() OVER (ORDER BY embedding <=> %(qvec)s::vector) AS rank
    FROM chunks
    WHERE embedding IS NOT NULL
    ORDER BY embedding <=> %(qvec)s::vector
    LIMIT %(candidates)s
),
lexical_hits AS (
    SELECT c.id,
           row_number() OVER (
               ORDER BY ts_rank_cd(c.tsv, plainto_tsquery('simple', %(query)s)) DESC
           ) AS rank
    FROM chunks c
    WHERE c.tsv @@ plainto_tsquery('simple', %(query)s)
    ORDER BY ts_rank_cd(c.tsv, plainto_tsquery('simple', %(query)s)) DESC
    LIMIT %(candidates)s
),
fused AS (
    SELECT id, SUM(1.0 / (%(rrf_k)s + rank)) AS score
    FROM (
        SELECT id, rank FROM vector_hits
        UNION ALL
        SELECT id, rank FROM lexical_hits
    ) AS hits
    GROUP BY id
)
SELECT c.id::text AS chunk_id,
       c.content,
       c.source,
       c.article_ou_section,
       c.page,
       c.access_level,
       f.score
FROM fused f
JOIN chunks c ON c.id = f.id
ORDER BY f.score DESC, c.source, c.chunk_index
LIMIT %(limit)s
"""


class Retriever(Protocol):
    def search(self, query: str, role: str, limit: int) -> list[RetrievedChunk]: ...


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


class HybridRetriever:
    def __init__(
        self,
        db: Database,
        embeddings: EmbeddingProvider,
        settings: Settings | None = None,
    ) -> None:
        self._db = db
        self._embeddings = embeddings
        self._settings = settings or get_settings()

    def search(self, query: str, role: str, limit: int | None = None) -> list[RetrievedChunk]:
        limit = limit or self._settings.retrieval_candidates
        qvec = vector_literal(self._embeddings.embed_query(query))
        params: dict[str, Any] = {
            "qvec": qvec,
            "query": query,
            "candidates": max(limit, self._settings.retrieval_candidates),
            "limit": limit,
            "rrf_k": RRF_K,
        }
        with self._db.role_transaction(role) as conn:
            rows = conn.execute(HYBRID_SEARCH_SQL, params).fetchall()
        return [
            RetrievedChunk(
                chunk_id=row["chunk_id"],
                content=row["content"],
                source=row["source"],
                article_ou_section=row["article_ou_section"],
                page=row["page"],
                access_level=row["access_level"],
                score=float(row["score"]),
            )
            for row in rows
        ]
