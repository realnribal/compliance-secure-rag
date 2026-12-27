"""Moteur natif : orchestration en Python pur, sans framework.

Boucle : garde d'entrée -> retrieval (RLS) -> rerank -> génération -> vérification des
citations -> retry (avec retour du vérificateur) ou abstention -> garde de sortie (PII).
Chaque étape est tracée dans Langfuse avec le tag ``engine:native``.
"""

from __future__ import annotations

import asyncio
import time

from compliance_rag.config import Engine, Role
from compliance_rag.core.llm import LLMError
from compliance_rag.core.models import Citation, QueryResponse, RetrievedChunk, TokenUsage
from compliance_rag.observability.tracing import current_trace_id, trace_span
from compliance_rag.pipelines.base import CompliancePipeline
from compliance_rag.pipelines.prompts import SYSTEM_PROMPT, build_user_prompt
from compliance_rag.security.guardrails import check_input, check_output


class NativePipeline(CompliancePipeline):
    engine: Engine = "native"

    async def aquery(self, question: str, role: Role) -> QueryResponse:
        started = time.perf_counter()
        with trace_span(
            "compliance-query",
            engine=self.engine,
            as_type="chain",
            input={"question": question},
            metadata={"role": role},
            user_id=role,
        ) as root:
            response = await self._run(question, role, started)
            root.update(
                output={
                    "abstained": response.abstained,
                    "retrieval_only": response.retrieval_only,
                    "citations": [c.model_dump() for c in response.citations],
                    "attempts": response.attempts,
                }
            )
        response.trace_id = current_trace_id()
        response.latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return response

    async def _run(self, question: str, role: Role, started: float) -> QueryResponse:
        settings = self.deps.settings

        guard = check_input(question)
        if not guard.allowed:
            return self.abstention(
                question, role, guard.reason or "Entrée refusée.", started=started
            )
        question = guard.text

        with trace_span(
            "retrieve", engine=self.engine, as_type="retriever", input={"query": question}
        ):
            candidates = await asyncio.to_thread(
                self.deps.retriever.search, question, role, settings.retrieval_candidates
            )
        if not candidates:
            return self.abstention(
                question,
                role,
                "Aucun extrait autorisé ne correspond à la question.",
                started=started,
            )

        with trace_span("rerank", engine=self.engine, metadata={"candidates": len(candidates)}):
            context: list[RetrievedChunk] = await asyncio.to_thread(
                self.deps.reranker.rerank, question, candidates, settings.rerank_top_k
            )

        if self.should_use_retrieval_only():
            return self.retrieval_only_response(question, role, context, started=started)

        feedback: str | None = None
        usage = TokenUsage()
        model = self.deps.llm.model
        for attempt in range(1, settings.max_generation_attempts + 1):
            try:
                with trace_span(
                    "generate",
                    engine=self.engine,
                    as_type="generation",
                    metadata={"attempt": attempt},
                ) as gen:
                    result = await self.deps.llm.complete(
                        SYSTEM_PROMPT, build_user_prompt(question, context, feedback)
                    )
                    gen.update(output=result.text)
            except LLMError as exc:
                return self.retrieval_only_response(
                    question,
                    role,
                    context,
                    notice=(
                        f"Génération LLM indisponible ({exc}). "
                        "Affichage des extraits filtrés par RLS et classés par le reranker."
                    ),
                    started=started,
                )
            usage.prompt_tokens += result.usage.prompt_tokens
            usage.completion_tokens += result.usage.completion_tokens
            model = result.model

            with trace_span("verify_citations", engine=self.engine, as_type="guardrail"):
                check = self.deps.citation_verifier.verify(result.text, context)

            if check.abstained:
                return self.abstention(
                    question,
                    role,
                    "Le modèle s'est abstenu faute de preuve.",
                    chunks=context,
                    attempts=attempt,
                    started=started,
                )
            if check.valid:
                out = check_output(result.text, settings)
                if not out.allowed:
                    return self.abstention(
                        question,
                        role,
                        out.reason or "Sortie bloquée.",
                        chunks=context,
                        attempts=attempt,
                        started=started,
                    )
                citations: list[Citation] = check.citations
                return QueryResponse(
                    question=question,
                    answer=out.text,
                    engine=self.engine,
                    role=role,
                    citations=citations,
                    cited_doc_ids=sorted({c.source for c in citations}),
                    retrieved_chunks=context,
                    attempts=attempt,
                    pii_redacted=out.findings,
                    model=model,
                    usage=usage,
                )
            feedback = " ; ".join(check.errors)

        return self.abstention(
            question,
            role,
            f"Citations non vérifiables après {settings.max_generation_attempts} "
            f"tentative(s) : {feedback}",
            chunks=context,
            attempts=settings.max_generation_attempts,
            started=started,
        )
