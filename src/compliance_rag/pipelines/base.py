"""Contrat unique ``CompliancePipeline`` et fabrique selon PIPELINE_ENGINE.

Le socle partagé n'expose que des briques atomiques :
``HybridRetriever``, ``RerankerProvider``, ``CitationVerifier``, ``LLMClient``.
Chaque moteur orchestre lui-même la boucle complète :
recherche -> rerank -> génération -> vérification des citations -> retry ou abstention.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from compliance_rag.config import ENGINES, Engine, Role, Settings, get_settings
from compliance_rag.core.db import Database
from compliance_rag.core.embeddings import RerankerProvider, build_embeddings, build_reranker
from compliance_rag.core.llm import LLM, LLMClient
from compliance_rag.core.models import Citation, QueryResponse, RetrievedChunk
from compliance_rag.core.retrieval import HybridRetriever, Retriever
from compliance_rag.security.guardrails import ABSTENTION_MESSAGE, CitationVerifier

RETRIEVAL_ONLY_NOTICE = (
    "Mode Recherche & Reranking (sans LLM) : renseignez HF_TOKEN dans les Secrets du Space "
    "(ou configurez LLM_BASE_URL vers Ollama/vLLM) pour activer la génération complète "
    "avec vérification stricte des citations."
)


@dataclass
class PipelineDependencies:
    retriever: Retriever
    reranker: RerankerProvider
    llm: LLM
    citation_verifier: CitationVerifier
    settings: Settings
    db: Database | None = None


def build_default_dependencies(settings: Settings | None = None) -> PipelineDependencies:
    settings = settings or get_settings()
    db = Database(settings)
    return PipelineDependencies(
        retriever=HybridRetriever(db, build_embeddings(settings), settings),
        reranker=build_reranker(settings),
        llm=LLMClient(settings),
        citation_verifier=CitationVerifier(),
        settings=settings,
        db=db,
    )


class CompliancePipeline(ABC):
    """Interface commune aux moteurs ``native`` et ``langchain``."""

    engine: Engine

    def __init__(self, deps: PipelineDependencies) -> None:
        self.deps = deps

    @abstractmethod
    async def aquery(self, question: str, role: Role) -> QueryResponse:
        """Répond à ``question`` avec les seuls documents visibles par ``role``."""

    # -- helpers partagés (briques, pas orchestration) -----------------------

    def should_use_retrieval_only(self) -> bool:
        """True si LLMClient pointe sur HF Router sans HF_TOKEN / LLM_API_KEY."""
        return isinstance(self.deps.llm, LLMClient) and not self.deps.settings.llm_configured

    def abstention(
        self,
        question: str,
        role: Role,
        reason: str,
        *,
        chunks: list[RetrievedChunk] | None = None,
        attempts: int = 0,
        started: float | None = None,
    ) -> QueryResponse:
        return QueryResponse(
            question=question,
            answer=ABSTENTION_MESSAGE,
            engine=self.engine,
            role=role,
            abstained=True,
            abstention_reason=reason,
            retrieved_chunks=chunks or [],
            attempts=attempts,
            model=self.deps.llm.model,
            latency_ms=_elapsed_ms(started),
        )

    def retrieval_only_response(
        self,
        question: str,
        role: Role,
        chunks: list[RetrievedChunk],
        *,
        notice: str | None = None,
        started: float | None = None,
    ) -> QueryResponse:
        """Mode dégradé élégant : renvoie les meilleurs extraits filtrés par RLS + rerankés."""
        lines = [
            f"### Extraits les plus pertinents (rôle `{role}`, filtrage PostgreSQL RLS actif)",
            "",
        ]
        citations: list[Citation] = []
        for idx, c in enumerate(chunks[:4], start=1):
            sec = c.article_ou_section or "n/a"
            page = str(c.page) if c.page is not None else "n/a"
            excerpt = c.content.strip().replace("\n", " ")
            if len(excerpt) > 320:
                excerpt = excerpt[:317].rstrip() + "…"
            lines.append(
                f"{idx}. **{c.source}** (`{c.access_level}`, score `{c.score:.2f}`) — "
                f"[source: {c.source} | section: {sec} | page: {page}]\n   {excerpt}"
            )
            citations.append(
                Citation(
                    source=c.source,
                    article_ou_section=c.article_ou_section,
                    page=c.page,
                    verified=True,
                )
            )
        return QueryResponse(
            question=question,
            answer="\n".join(lines),
            engine=self.engine,
            role=role,
            abstained=False,
            retrieval_only=True,
            notice=notice or RETRIEVAL_ONLY_NOTICE,
            citations=citations,
            cited_doc_ids=sorted({c.source for c in citations}),
            retrieved_chunks=chunks,
            attempts=0,
            model="retrieval-only (bge-m3 + bge-reranker-v2-m3)",
            latency_ms=_elapsed_ms(started),
        )


def _elapsed_ms(started: float | None) -> float:
    return round((time.perf_counter() - started) * 1000, 2) if started is not None else 0.0


def get_pipeline(
    engine: str | None = None,
    deps: PipelineDependencies | None = None,
    settings: Settings | None = None,
) -> CompliancePipeline:
    """Fabrique : ``engine`` sinon ``PIPELINE_ENGINE`` (native | langchain)."""
    settings = settings or get_settings()
    chosen = engine or settings.pipeline_engine
    if chosen not in ENGINES:
        raise ValueError(f"Moteur inconnu : {chosen!r}. Attendus : {', '.join(ENGINES)}")
    deps = deps or build_default_dependencies(settings)
    if chosen == "native":
        from compliance_rag.pipelines.native import NativePipeline

        return NativePipeline(deps)
    from compliance_rag.pipelines.langchain_graph import LangChainGraphPipeline

    return LangChainGraphPipeline(deps)
