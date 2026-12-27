from __future__ import annotations

from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from compliance_rag.api.main import app
from compliance_rag.config import Settings
from compliance_rag.core.llm import LLMClient, LLMError, LLMResult
from compliance_rag.core.models import CorpusStatus, LevelCounts, SourceSummary
from compliance_rag.pipelines.base import PipelineDependencies, get_pipeline
from compliance_rag.security.guardrails import CitationVerifier
from compliance_rag.security.jwt_auth import create_access_token, decode_access_token
from tests.conftest import FakeReranker, FakeRetriever, make_chunk


class _FakeDB:
    def ping(self) -> bool:
        return True

    def corpus_status(self) -> CorpusStatus:
        return CorpusStatus(
            total_documents=2,
            total_chunks=15,
            by_access_level={
                "public": LevelCounts(documents=1, chunks=10),
                "restricted": LevelCounts(documents=1, chunks=5),
            },
            sources=[
                SourceSummary(
                    source="eu-ai-act-fr",
                    title="EU AI Act",
                    access_level="public",
                    chunks=10,
                ),
                SourceSummary(
                    source="adr-0001-architecture",
                    title="ADR 0001",
                    access_level="restricted",
                    chunks=5,
                ),
            ],
        )


@dataclass
class _FailingLLM:
    model: str = "failing-llm"

    async def complete(self, system: str, user: str) -> LLMResult:
        raise LLMError("upstream 503")


def _configure_app(demo_mode: bool = True, hf_token: str | None = None) -> Settings:
    settings = Settings(
        _env_file=None,
        jwt_secret="api-test-secret-0123456789abcdef0123456789abcdef",
        demo_mode=demo_mode,
        hf_token=hf_token,
        langfuse_public_key=None,
        langfuse_secret_key=None,
    )
    chunks = [
        make_chunk(source="eu-ai-act-fr", section="Article 5", page=12, access_level="public"),
        make_chunk(
            source="adr-0001-architecture",
            section="4. Pourquoi pas LlamaIndex",
            page=1,
            access_level="restricted",
            content="LlamaIndex abstrait la couche SQL/RLS.",
        ),
    ]
    app.state.settings = settings
    app.state.deps = PipelineDependencies(
        retriever=FakeRetriever(chunks),
        reranker=FakeReranker(),
        llm=LLMClient(settings),
        citation_verifier=CitationVerifier(),
        settings=settings,
        db=_FakeDB(),  # type: ignore[arg-type]
    )
    app.state.pipelines = {}
    return settings


def test_static_ui_assets_served() -> None:
    _configure_app()
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert "compliance-secure-rag" in client.get("/").text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_status_endpoint_reports_corpus_and_llm_mode() -> None:
    _configure_app(demo_mode=True, hf_token=None)
    client = TestClient(app)
    resp = client.get("/v1/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["demo_mode"] is True
    assert data["llm"]["status"] == "retrieval_only_mode"
    assert data["engines"] == ["native", "langchain"]
    assert data["corpus"]["by_access_level"]["public"] == {"documents": 1, "chunks": 10}
    assert data["corpus"]["by_access_level"]["restricted"] == {"documents": 1, "chunks": 5}
    assert len(data["corpus"]["sources"]) == 2


def test_demo_token_forbidden_when_demo_mode_disabled() -> None:
    _configure_app(demo_mode=False)
    client = TestClient(app)
    resp = client.post("/v1/demo-token", json={"role": "analyst"})
    assert resp.status_code == 403


def test_demo_token_issues_valid_jwt_when_enabled() -> None:
    settings = _configure_app(demo_mode=True)
    client = TestClient(app)
    resp = client.post("/v1/demo-token", json={"role": "auditor"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == "auditor"
    assert body["rls_scope"] == ["public", "restricted"]
    principal = decode_access_token(body["token"], settings=settings)
    assert principal.role == "auditor"


@pytest.mark.parametrize("engine", ["native", "langchain"])
def test_query_without_hf_token_uses_retrieval_only_gracefully(engine: str) -> None:
    settings = _configure_app(demo_mode=True, hf_token=None)
    client = TestClient(app)
    token = create_access_token("analyst", settings=settings)
    resp = client.post(
        "/v1/query",
        json={"question": "Quelles sont les pratiques interdites ?", "engine": engine},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] == engine
    assert body["role"] == "analyst"
    assert body["retrieval_only"] is True
    assert body["abstained"] is False
    assert body["notice"] is not None
    assert all(c["access_level"] == "public" for c in body["retrieved_chunks"])
    assert len(body["citations"]) >= 1


@pytest.mark.parametrize("engine", ["native", "langchain"])
async def test_llm_error_falls_back_to_retrieval_only(settings: Settings, engine: str) -> None:
    deps = PipelineDependencies(
        retriever=FakeRetriever([make_chunk()]),
        reranker=FakeReranker(),
        llm=_FailingLLM(),
        citation_verifier=CitationVerifier(),
        settings=settings,
    )
    res = await get_pipeline(engine, deps=deps, settings=settings).aquery("Mesure 12 ?", "auditor")
    assert res.retrieval_only is True
    assert res.abstained is False
    assert res.notice is not None and "indisponible" in res.notice
    assert len(res.retrieved_chunks) == 1
