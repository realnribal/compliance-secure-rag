"""Serveur MCP officiel avec outils scopés par JWT / rôle.

Outils :
- ``search_compliance_docs(query, token, limit)`` : extraits visibles par le rôle du jeton ;
- ``ask_compliance(question, token, engine)`` : réponse citée ou abstention.

Le jeton JWT est passé en argument de l'outil (transport stdio) ; le rôle est vérifié
cryptographiquement puis appliqué par PostgreSQL RLS, exactement comme pour l'API.

Lancement : ``python -m compliance_rag.mcp.server`` (stdio).
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from compliance_rag.config import ENGINES, get_settings
from compliance_rag.pipelines.base import (
    PipelineDependencies,
    build_default_dependencies,
    get_pipeline,
)
from compliance_rag.security.jwt_auth import AuthError, Principal, decode_access_token

mcp = MCPServer(
    "compliance-secure-rag",
    instructions=(
        "Outils de conformité (ANSSI, AI Act, NIST, CIS). Chaque appel exige un JWT ; "
        "les documents retournés sont limités au rôle du jeton par PostgreSQL RLS."
    ),
)

_deps: PipelineDependencies | None = None
_pipelines: dict[str, Any] = {}


def _get_deps() -> PipelineDependencies:
    global _deps
    if _deps is None:
        _deps = build_default_dependencies()
    return _deps


def _principal(token: str) -> Principal:
    try:
        return decode_access_token(token)
    except AuthError as exc:
        raise ValueError(f"Authentification refusée : {exc}") from exc


@mcp.tool()
async def search_compliance_docs(query: str, token: str, limit: int = 6) -> str:
    """Recherche des extraits de référentiels visibles par le rôle du jeton JWT."""
    principal = _principal(token)
    deps = _get_deps()
    limit = max(1, min(limit, 20))
    import asyncio

    candidates = await asyncio.to_thread(
        deps.retriever.search, query, principal.role, deps.settings.retrieval_candidates
    )
    chunks = await asyncio.to_thread(deps.reranker.rerank, query, candidates, limit)
    return json.dumps(
        {
            "role": principal.role,
            "results": [
                {
                    "source": c.source,
                    "article_ou_section": c.article_ou_section,
                    "page": c.page,
                    "access_level": c.access_level,
                    "score": c.score,
                    "content": c.content,
                }
                for c in chunks
            ],
        },
        ensure_ascii=False,
    )


@mcp.tool()
async def ask_compliance(question: str, token: str, engine: str | None = None) -> str:
    """Pose une question de conformité ; réponse avec citations vérifiées ou abstention."""
    principal = _principal(token)
    settings = get_settings()
    chosen = engine or settings.pipeline_engine
    if chosen not in ENGINES:
        raise ValueError(f"Moteur inconnu : {chosen}")
    if chosen not in _pipelines:
        _pipelines[chosen] = get_pipeline(chosen, deps=_get_deps(), settings=settings)
    response = await _pipelines[chosen].aquery(question, principal.role)
    return str(response.model_dump_json())


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
