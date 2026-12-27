"""Moteur LangChain / LangGraph : graphe d'état explicite.

    retrieve -> rerank -> (retrieval_only | generate -> verify_citations -> retry|abstain|end)

Le graphe orchestre lui-même la boucle et appelle les mêmes briques atomiques que le moteur
natif (``HybridRetriever``, ``RerankerProvider``, ``CitationVerifier``, ``LLMClient``).
Les traces sont envoyées à Langfuse via ``CallbackHandler`` avec le tag ``engine:langchain``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from compliance_rag.config import Engine, Role
from compliance_rag.core.llm import LLMError
from compliance_rag.core.models import Citation, QueryResponse, RetrievedChunk, TokenUsage
from compliance_rag.observability.tracing import langchain_callbacks
from compliance_rag.pipelines.base import CompliancePipeline, PipelineDependencies
from compliance_rag.pipelines.prompts import SYSTEM_PROMPT, build_user_prompt
from compliance_rag.security.guardrails import check_input, check_output


class GraphState(TypedDict, total=False):
    question: str
    role: Role
    candidates: list[RetrievedChunk]
    context: list[RetrievedChunk]
    draft: str
    feedback: str | None
    attempts: int
    citations: list[Citation]
    verdict: Literal["valid", "retry", "abstain", "retrieval_only"]
    abstention_reason: str | None
    notice: str | None
    usage: TokenUsage
    model: str


class LangChainGraphPipeline(CompliancePipeline):
    engine: Engine = "langchain"

    def __init__(self, deps: PipelineDependencies) -> None:
        super().__init__(deps)
        self.graph = self._build_graph()

    # -- noeuds ---------------------------------------------------------------

    async def _retrieve(self, state: GraphState) -> GraphState:
        candidates = await asyncio.to_thread(
            self.deps.retriever.search,
            state["question"],
            state["role"],
            self.deps.settings.retrieval_candidates,
        )
        update: GraphState = {"candidates": candidates}
        if not candidates:
            update["verdict"] = "abstain"
            update["abstention_reason"] = "Aucun extrait autorisé ne correspond à la question."
        return update

    async def _rerank(self, state: GraphState) -> GraphState:
        context = await asyncio.to_thread(
            self.deps.reranker.rerank,
            state["question"],
            state.get("candidates", []),
            self.deps.settings.rerank_top_k,
        )
        if self.should_use_retrieval_only():
            return {"context": context, "verdict": "retrieval_only"}
        return {"context": context}

    async def _generate(self, state: GraphState) -> GraphState:
        attempts = state.get("attempts", 0) + 1
        try:
            result = await self.deps.llm.complete(
                SYSTEM_PROMPT,
                build_user_prompt(
                    state["question"], state.get("context", []), state.get("feedback")
                ),
            )
        except LLMError as exc:
            return {
                "attempts": attempts,
                "verdict": "retrieval_only",
                "notice": (
                    f"Génération LLM indisponible ({exc}). "
                    "Affichage des extraits filtrés par RLS et classés par le reranker."
                ),
                "draft": "",
            }
        usage = state.get("usage") or TokenUsage()
        usage = TokenUsage(
            prompt_tokens=usage.prompt_tokens + result.usage.prompt_tokens,
            completion_tokens=usage.completion_tokens + result.usage.completion_tokens,
        )
        return {"draft": result.text, "attempts": attempts, "usage": usage, "model": result.model}

    async def _verify_citations(self, state: GraphState) -> GraphState:
        if state.get("verdict") in {"abstain", "retrieval_only"}:
            return {}
        check = self.deps.citation_verifier.verify(state.get("draft", ""), state.get("context", []))
        if check.abstained:
            return {
                "verdict": "abstain",
                "abstention_reason": "Le modèle s'est abstenu faute de preuve.",
            }
        if check.valid:
            return {"verdict": "valid", "citations": check.citations}
        if state.get("attempts", 0) < self.deps.settings.max_generation_attempts:
            return {"verdict": "retry", "feedback": " ; ".join(check.errors)}
        return {
            "verdict": "abstain",
            "abstention_reason": (
                f"Citations non vérifiables après {state.get('attempts', 0)} tentative(s) : "
                + " ; ".join(check.errors)
            ),
        }

    async def _abstain(self, state: GraphState) -> GraphState:
        return {"verdict": "abstain"}

    # -- routage --------------------------------------------------------------

    @staticmethod
    def _after_retrieve(state: GraphState) -> str:
        return "abstain" if state.get("verdict") == "abstain" else "rerank"

    @staticmethod
    def _after_rerank(state: GraphState) -> str:
        return "end" if state.get("verdict") == "retrieval_only" else "generate"

    @staticmethod
    def _after_verify(state: GraphState) -> str:
        verdict = state.get("verdict")
        if verdict in {"valid", "retrieval_only"}:
            return "end"
        if verdict == "retry":
            return "generate"
        return "abstain"

    def _build_graph(self) -> Any:
        graph = StateGraph(GraphState)
        graph.add_node("retrieve", self._retrieve)
        graph.add_node("rerank", self._rerank)
        graph.add_node("generate", self._generate)
        graph.add_node("verify_citations", self._verify_citations)
        graph.add_node("abstain", self._abstain)

        graph.add_edge(START, "retrieve")
        graph.add_conditional_edges(
            "retrieve", self._after_retrieve, {"rerank": "rerank", "abstain": "abstain"}
        )
        graph.add_conditional_edges(
            "rerank", self._after_rerank, {"generate": "generate", "end": END}
        )
        graph.add_edge("generate", "verify_citations")
        graph.add_conditional_edges(
            "verify_citations",
            self._after_verify,
            {"generate": "generate", "abstain": "abstain", "end": END},
        )
        graph.add_edge("abstain", END)
        return graph.compile()

    # -- interface ------------------------------------------------------------

    async def aquery(self, question: str, role: Role) -> QueryResponse:
        started = time.perf_counter()
        guard = check_input(question)
        if not guard.allowed:
            return self.abstention(
                question, role, guard.reason or "Entrée refusée.", started=started
            )
        question = guard.text

        callbacks, config = langchain_callbacks(self.engine)
        config = {
            **config,
            "callbacks": callbacks,
            "metadata": {"engine": self.engine, "role": role},
        }
        final: GraphState = await self.graph.ainvoke(
            {"question": question, "role": role, "attempts": 0, "feedback": None}, config=config
        )

        context = final.get("context", [])
        attempts = final.get("attempts", 0)
        verdict = final.get("verdict")
        if verdict == "retrieval_only":
            response = self.retrieval_only_response(
                question, role, context, notice=final.get("notice"), started=started
            )
        elif verdict != "valid":
            response = self.abstention(
                question,
                role,
                final.get("abstention_reason") or "Abstention.",
                chunks=context,
                attempts=attempts,
                started=started,
            )
        else:
            out = check_output(final.get("draft", ""), self.deps.settings)
            if not out.allowed:
                response = self.abstention(
                    question,
                    role,
                    out.reason or "Sortie bloquée.",
                    chunks=context,
                    attempts=attempts,
                    started=started,
                )
            else:
                citations = final.get("citations", [])
                response = QueryResponse(
                    question=question,
                    answer=out.text,
                    engine=self.engine,
                    role=role,
                    citations=citations,
                    cited_doc_ids=sorted({c.source for c in citations}),
                    retrieved_chunks=context,
                    attempts=attempts,
                    pii_redacted=out.findings,
                    model=final.get("model") or self.deps.llm.model,
                    usage=final.get("usage") or TokenUsage(),
                )
        response.latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return response
