"""Fixtures communes : dépendances factices pour tester l'orchestration sans DB ni modèles."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import pytest

from compliance_rag.config import Settings
from compliance_rag.core.llm import LLMResult
from compliance_rag.core.models import RetrievedChunk, TokenUsage
from compliance_rag.pipelines.base import PipelineDependencies
from compliance_rag.security.guardrails import CitationVerifier


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        jwt_secret="unit-test-secret-0123456789abcdef0123456789abcdef",
        max_generation_attempts=2,
        langfuse_public_key=None,
        langfuse_secret_key=None,
    )


def make_chunk(
    source: str = "anssi-guide-hygiene",
    section: str | None = "Mesure 12",
    page: int | None = 7,
    access_level: str = "public",
    content: str = "Définir une politique de mise à jour des composants.",
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"{source}-{section}-{page}",
        content=content,
        source=source,
        article_ou_section=section,
        page=page,
        access_level=access_level,  # type: ignore[arg-type]
    )


@dataclass
class FakeRetriever:
    chunks: list[RetrievedChunk]
    calls: list[tuple[str, str]] = field(default_factory=list)

    def search(self, query: str, role: str, limit: int) -> list[RetrievedChunk]:
        self.calls.append((query, role))
        if role == "analyst":
            return [c for c in self.chunks if c.access_level == "public"][:limit]
        return list(self.chunks[:limit])


@dataclass
class FakeReranker:
    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        return list(chunks[:top_k])


@dataclass
class FakeLLM:
    answers: list[str]
    model: str = "fake-llm"
    calls: int = 0

    async def complete(self, system: str, user: str) -> LLMResult:
        idx = min(self.calls, len(self.answers) - 1)
        self.calls += 1
        return LLMResult(
            text=self.answers[idx],
            model=self.model,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5),
        )


@pytest.fixture
def deps_factory(settings: Settings):  # type: ignore[no-untyped-def]
    def _factory(chunks: list[RetrievedChunk], answers: list[str]) -> PipelineDependencies:
        return PipelineDependencies(
            retriever=FakeRetriever(chunks),
            reranker=FakeReranker(),
            llm=FakeLLM(answers),
            citation_verifier=CitationVerifier(),
            settings=settings,
        )

    return _factory


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.getenv("TEST_DATABASE_URL"):
        return
    skip = pytest.mark.skip(
        reason="TEST_DATABASE_URL non défini : tests RLS d'intégration ignorés."
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
