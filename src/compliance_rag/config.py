"""Configuration centralisée (variables d'environnement / .env)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Engine = Literal["native", "langchain"]
Role = Literal["analyst", "auditor", "admin"]
LLMStatus = Literal["configured", "retrieval_only_mode"]

ROLES: tuple[Role, ...] = ("analyst", "auditor", "admin")
ENGINES: tuple[Engine, ...] = ("native", "langchain")

HF_ROUTER_BASE_URL = "https://router.huggingface.co/v1"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # Base de données (rôle applicatif app_user, soumis à la RLS)
    database_url: str = "postgresql://app_user:app_user_dev_password@localhost:5432/compliance"
    db_pool_min_size: int = 1
    db_pool_max_size: int = 8

    # Authentification JWT & mode démo (Space)
    jwt_secret: SecretStr = SecretStr("change-me-with-openssl-rand-hex-32")
    jwt_issuer: str = "compliance-secure-rag"
    jwt_ttl_minutes: int = 60
    demo_mode: bool = False
    keycloak_jwks_url: str | None = None
    keycloak_issuer: str | None = None
    keycloak_role_claim: str = "realm_access.roles"

    # Pipeline
    pipeline_engine: Engine = "native"
    max_generation_attempts: int = Field(default=2, ge=1, le=4)
    retrieval_candidates: int = Field(default=30, ge=1, le=200)
    rerank_top_k: int = Field(default=6, ge=1, le=50)

    # LLM OpenAI-compatible
    llm_base_url: str = HF_ROUTER_BASE_URL
    llm_model: str = "Qwen/Qwen2.5-72B-Instruct"
    llm_api_key: SecretStr | None = None
    hf_token: SecretStr | None = None
    llm_timeout_seconds: float = 60.0
    llm_temperature: float = 0.0
    llm_max_tokens: int = 900

    # Embeddings / reranker
    embedding_backend: Literal["fastembed", "hf-inference"] = "fastembed"
    embedding_model: str = "BAAI/bge-m3"
    reranker_backend: Literal["fastembed", "none"] = "fastembed"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    model_cache_dir: str = "./data/models"
    onnx_threads: int | None = None

    # Guardrails
    presidio_enabled: bool = False
    pii_action: Literal["redact", "block"] = "redact"

    # Langfuse
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None

    @property
    def effective_llm_api_key(self) -> str:
        """LLM_API_KEY si défini, sinon HF_TOKEN, sinon 'none' (Ollama accepte une clé factice)."""
        if self.llm_api_key and self.llm_api_key.get_secret_value().strip():
            return self.llm_api_key.get_secret_value().strip()
        if self.hf_token and self.hf_token.get_secret_value().strip():
            return self.hf_token.get_secret_value().strip()
        return "none"

    @property
    def llm_provider(self) -> str:
        if "router.huggingface.co" in self.llm_base_url:
            return "huggingface-router"
        return "self-hosted"

    @property
    def llm_configured(self) -> bool:
        """True si un serveur local (Ollama/vLLM) est ciblé ou si une clé API / HF_TOKEN existe."""
        if self.llm_provider == "self-hosted":
            return True
        return self.effective_llm_api_key != "none"

    @property
    def llm_status(self) -> LLMStatus:
        return "configured" if self.llm_configured else "retrieval_only_mode"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
