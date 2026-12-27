"""LLMClient : client OpenAI-compatible unique pour HF Router, Ollama ou vLLM.

Le fournisseur se change uniquement par configuration :
- défaut : ``LLM_BASE_URL=https://router.huggingface.co/v1`` + ``HF_TOKEN`` ;
- souverain / on-prem : ``LLM_BASE_URL=http://ollama:11434/v1`` ou ``http://vllm:8000/v1``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import httpx

from compliance_rag.config import Settings, get_settings
from compliance_rag.core.models import TokenUsage


class LLMError(RuntimeError):
    """Erreur d'appel au fournisseur LLM."""


@dataclass
class LLMResult:
    text: str
    model: str
    usage: TokenUsage = field(default_factory=TokenUsage)


class LLM(Protocol):
    model: str

    async def complete(self, system: str, user: str) -> LLMResult: ...


class LLMClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self.model = self._settings.llm_model
        self.base_url = self._settings.llm_base_url.rstrip("/")

    async def complete(self, system: str, user: str) -> LLMResult:
        payload = {
            "model": self.model,
            "temperature": self._settings.llm_temperature,
            "max_tokens": self._settings.llm_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self._settings.effective_llm_api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self._settings.llm_timeout_seconds) as client:
                resp = await client.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=headers
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise LLMError(f"Appel LLM échoué ({self.base_url}) : {exc}") from exc

        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(
                "Réponse LLM inattendue : champ choices[0].message.content absent"
            ) from exc
        usage = data.get("usage") or {}
        return LLMResult(
            text=text.strip(),
            model=str(data.get("model") or self.model),
            usage=TokenUsage(
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
            ),
        )
