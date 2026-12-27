"""Intégration Langfuse v3/v5, désactivée proprement si les clés ne sont pas configurées.

- moteur natif : SDK Langfuse (``start_as_current_observation`` + ``propagate_attributes``) ;
- moteur LangChain/LangGraph : ``langfuse.langchain.CallbackHandler`` passé au graphe.
Les deux taguent la trace avec ``engine:<nom>`` pour comparer les moteurs dans Langfuse.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from compliance_rag.config import Settings, get_settings

logger = logging.getLogger(__name__)


def tracing_enabled(settings: Settings | None = None) -> bool:
    return (settings or get_settings()).langfuse_enabled


class _NoopSpan:
    def update(self, **_: Any) -> None:
        return None


@contextmanager
def trace_span(
    name: str,
    *,
    engine: str,
    as_type: str = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    user_id: str | None = None,
) -> Iterator[Any]:
    """Span Langfuse tagué ``engine:<engine>`` ; no-op si Langfuse n'est pas configuré."""
    if not tracing_enabled():
        yield _NoopSpan()
        return
    try:
        from langfuse import get_client, propagate_attributes

        client = get_client()
    except Exception as exc:  # pragma: no cover - dépend de l'environnement
        logger.warning("Langfuse indisponible : %s", exc)
        yield _NoopSpan()
        return
    with (
        propagate_attributes(tags=[f"engine:{engine}"], user_id=user_id, trace_name=name),
        client.start_as_current_observation(
            name=name,
            as_type=as_type,  # type: ignore[call-overload]
            input=input,
            metadata={**(metadata or {}), "engine": engine},
        ) as span,
    ):
        yield span


def langchain_callbacks(engine: str = "langchain") -> tuple[list[Any], dict[str, Any]]:
    """Retourne (callbacks, config) à passer à ``graph.ainvoke``."""
    config: dict[str, Any] = {
        "tags": [f"engine:{engine}"],
        "metadata": {"engine": engine},
        "run_name": f"compliance-query-{engine}",
    }
    if not tracing_enabled():
        return [], config
    try:
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()], config
    except Exception as exc:  # pragma: no cover
        logger.warning("CallbackHandler Langfuse indisponible : %s", exc)
        return [], config


def current_trace_id() -> str | None:
    if not tracing_enabled():
        return None
    try:
        from langfuse import get_client

        return get_client().get_current_trace_id()
    except Exception:  # pragma: no cover
        return None


def flush() -> None:
    if not tracing_enabled():
        return
    try:
        from langfuse import get_client

        get_client().flush()
    except Exception:  # pragma: no cover
        return
