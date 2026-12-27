"""Modèles de domaine partagés par les deux moteurs, l'API et le serveur MCP."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from compliance_rag.config import Engine, LLMStatus, Role

AccessLevel = Literal["public", "restricted"]


class RetrievedChunk(BaseModel):
    chunk_id: str
    content: str
    source: str
    article_ou_section: str | None = None
    page: int | None = None
    access_level: AccessLevel
    score: float = 0.0

    @property
    def doc_id(self) -> str:
        """Identifiant de document stable, compatible avec eval-quality-gate."""
        return self.source


class Citation(BaseModel):
    source: str
    article_ou_section: str | None = None
    page: int | None = None
    verified: bool = False


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    engine: Engine | None = Field(
        default=None, description="Surcharge ponctuelle de PIPELINE_ENGINE (native | langchain)."
    )


class QueryResponse(BaseModel):
    question: str
    answer: str
    engine: Engine
    role: Role
    abstained: bool = False
    abstention_reason: str | None = None
    retrieval_only: bool = False
    notice: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    cited_doc_ids: list[str] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    attempts: int = 1
    pii_redacted: list[str] = Field(default_factory=list)
    model: str = ""
    latency_ms: float = 0.0
    usage: TokenUsage = Field(default_factory=TokenUsage)
    trace_id: str | None = None


class DemoTokenRequest(BaseModel):
    role: Role


class DemoTokenResponse(BaseModel):
    token: str
    role: Role
    expires_in_minutes: int
    rls_scope: list[AccessLevel]


class SourceSummary(BaseModel):
    source: str
    title: str
    access_level: AccessLevel
    chunks: int


class LevelCounts(BaseModel):
    documents: int = 0
    chunks: int = 0


def _empty_level_counts() -> dict[AccessLevel, LevelCounts]:
    return {"public": LevelCounts(), "restricted": LevelCounts()}


class CorpusStatus(BaseModel):
    total_documents: int = 0
    total_chunks: int = 0
    by_access_level: dict[AccessLevel, LevelCounts] = Field(default_factory=_empty_level_counts)
    sources: list[SourceSummary] = Field(default_factory=list)


class LLMInfo(BaseModel):
    status: LLMStatus
    provider: str
    model: str


class StatusResponse(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]
    version: str
    demo_mode: bool
    default_engine: Engine
    engines: list[Engine]
    llm: LLMInfo
    langfuse_enabled: bool
    corpus: CorpusStatus
