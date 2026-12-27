"""Embeddings denses BAAI/bge-m3 (1024 dimensions) et reranker cross-encoder.

Runtime CPU : les deux modèles tournent en ONNX via FastEmbed (onnxruntime), sans PyTorch.
``BAAI/bge-m3`` n'est pas enregistré par défaut dans FastEmbed : on l'ajoute comme modèle
personnalisé pointant vers l'export ONNX officiel du dépôt BAAI/bge-m3 (pooling CLS,
normalisation L2, cf. ``1_Pooling/config.json``).

Les modèles sont chargés paresseusement (premier appel), jamais à l'import.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

import httpx

from compliance_rag.config import Settings, get_settings
from compliance_rag.core.models import RetrievedChunk

EMBEDDING_DIM = 1024
BGE_M3 = "BAAI/bge-m3"


class EmbeddingProvider(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class RerankerProvider(Protocol):
    def rerank(
        self, query: str, chunks: list[RetrievedChunk], top_k: int
    ) -> list[RetrievedChunk]: ...


_registered = False
_register_lock = threading.Lock()


def _register_bge_m3() -> None:
    global _registered
    with _register_lock:
        if _registered:
            return
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType

        supported = {m["model"].lower() for m in TextEmbedding.list_supported_models()}
        if BGE_M3.lower() not in supported:
            TextEmbedding.add_custom_model(
                model=BGE_M3,
                pooling=PoolingType.CLS,
                normalization=True,
                sources=ModelSource(hf=BGE_M3),
                dim=EMBEDDING_DIM,
                model_file="onnx/model.onnx",
                additional_files=["onnx/model.onnx_data"],
                description="BAAI bge-m3 dense (export ONNX officiel)",
                license="mit",
            )
        _registered = True


class FastEmbedEmbeddings:
    """bge-m3 en ONNX sur CPU via FastEmbed."""

    dim = EMBEDDING_DIM

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    if self._settings.embedding_model == BGE_M3:
                        _register_bge_m3()
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(
                        model_name=self._settings.embedding_model,
                        cache_dir=self._settings.model_cache_dir,
                        threads=self._settings.onnx_threads,
                    )
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [[float(x) for x in vec] for vec in self._load().embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class HFInferenceEmbeddings:
    """Fallback : feature-extraction bge-m3 via l'API d'inférence Hugging Face (HF_TOKEN)."""

    dim = EMBEDDING_DIM
    endpoint = (
        "https://router.huggingface.co/hf-inference/models/{model}/pipeline/feature-extraction"
    )

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        token = self._settings.hf_token.get_secret_value() if self._settings.hf_token else ""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        url = self.endpoint.format(model=self._settings.embedding_model)
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, json={"inputs": texts}, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        vectors: list[list[float]] = []
        for item in data:
            # Selon le modèle : vecteur déjà poolé, ou séquence de tokens (on prend le CLS).
            if item and isinstance(item[0], list):
                item = item[0]
            vectors.append(_l2_normalize([float(x) for x in item]))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec] if norm else vec


class FastEmbedReranker:
    """Cross-encoder BAAI/bge-reranker-v2-m3 (ou variante -int8) via FastEmbed."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder

                    self._model = TextCrossEncoder(
                        model_name=self._settings.reranker_model,
                        cache_dir=self._settings.model_cache_dir,
                        threads=self._settings.onnx_threads,
                    )
        return self._model

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        if not chunks:
            return []
        scores = list(self._load().rerank(query, [c.content for c in chunks]))
        rescored = [
            chunk.model_copy(update={"score": float(score)})
            for chunk, score in zip(chunks, scores, strict=True)
        ]
        rescored.sort(key=lambda c: c.score, reverse=True)
        return rescored[:top_k]


class IdentityReranker:
    """Pas de reranking (RERANKER_BACKEND=none) : conserve l'ordre de la fusion hybride."""

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        return list(chunks[:top_k])


def build_embeddings(settings: Settings | None = None) -> EmbeddingProvider:
    settings = settings or get_settings()
    if settings.embedding_backend == "hf-inference":
        return HFInferenceEmbeddings(settings)
    return FastEmbedEmbeddings(settings)


def build_reranker(settings: Settings | None = None) -> RerankerProvider:
    settings = settings or get_settings()
    if settings.reranker_backend == "none":
        return IdentityReranker()
    return FastEmbedReranker(settings)
