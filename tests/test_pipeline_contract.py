from __future__ import annotations

import sys

import pytest

from compliance_rag.pipelines.base import CompliancePipeline, get_pipeline
from compliance_rag.pipelines.langchain_graph import LangChainGraphPipeline
from compliance_rag.pipelines.native import NativePipeline
from tests.conftest import make_chunk

GOOD = (
    "Il faut définir une politique de mise à jour "
    "[source: anssi-guide-hygiene | section: Mesure 12 | page: 7]."
)
BAD = (
    "Il faut définir une politique de mise à jour "
    "[source: document-inexistant | section: X | page: 1]."
)
UNCITED = "Il faut définir une politique de mise à jour."

ENGINES = [("native", NativePipeline), ("langchain", LangChainGraphPipeline)]


@pytest.mark.parametrize(("engine", "cls"), ENGINES)
def test_factory_returns_contract(deps_factory, settings, engine: str, cls: type) -> None:  # type: ignore[no-untyped-def]
    pipeline = get_pipeline(engine, deps=deps_factory([make_chunk()], [GOOD]), settings=settings)
    assert isinstance(pipeline, CompliancePipeline)
    assert isinstance(pipeline, cls)
    assert pipeline.engine == engine


def test_factory_rejects_unknown_engine(deps_factory, settings) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError):
        get_pipeline("llamaindex", deps=deps_factory([], []), settings=settings)


@pytest.mark.parametrize(("engine", "_cls"), ENGINES)
async def test_verified_answer(deps_factory, settings, engine: str, _cls: type) -> None:  # type: ignore[no-untyped-def]
    pipeline = get_pipeline(engine, deps=deps_factory([make_chunk()], [GOOD]), settings=settings)
    res = await pipeline.aquery("Que dit la mesure 12 ?", "analyst")
    assert not res.abstained
    assert res.engine == engine
    assert res.cited_doc_ids == ["anssi-guide-hygiene"]
    assert res.attempts == 1


@pytest.mark.parametrize(("engine", "_cls"), ENGINES)
async def test_retry_then_success(deps_factory, settings, engine: str, _cls: type) -> None:  # type: ignore[no-untyped-def]
    deps = deps_factory([make_chunk()], [UNCITED, GOOD])
    res = await get_pipeline(engine, deps=deps, settings=settings).aquery("Mesure 12 ?", "auditor")
    assert not res.abstained
    assert res.attempts == 2


@pytest.mark.parametrize(("engine", "_cls"), ENGINES)
async def test_unverifiable_citations_lead_to_abstention(
    deps_factory, settings, engine: str, _cls: type
) -> None:  # type: ignore[no-untyped-def]
    deps = deps_factory([make_chunk()], [BAD, BAD])
    res = await get_pipeline(engine, deps=deps, settings=settings).aquery("Mesure 12 ?", "auditor")
    assert res.abstained
    assert res.citations == []
    assert res.attempts == 2


@pytest.mark.parametrize(("engine", "_cls"), ENGINES)
async def test_no_context_abstains_without_calling_llm(
    deps_factory, settings, engine: str, _cls: type
) -> None:  # type: ignore[no-untyped-def]
    deps = deps_factory([], [GOOD])
    res = await get_pipeline(engine, deps=deps, settings=settings).aquery(
        "Question hors corpus ?", "analyst"
    )
    assert res.abstained
    assert deps.llm.calls == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize(("engine", "_cls"), ENGINES)
async def test_role_is_forwarded_to_retriever(
    deps_factory, settings, engine: str, _cls: type
) -> None:  # type: ignore[no-untyped-def]
    deps = deps_factory([make_chunk()], [GOOD])
    await get_pipeline(engine, deps=deps, settings=settings).aquery("Mesure 12 ?", "analyst")
    assert deps.retriever.calls[0][1] == "analyst"  # type: ignore[attr-defined]


def test_api_runtime_does_not_import_docling_or_ingestion() -> None:
    for mod in list(sys.modules):
        if mod.startswith(("docling", "pymupdf")):
            del sys.modules[mod]
    import compliance_rag.api.main  # noqa: F401

    assert "compliance_rag.ingestion.parse_and_load" not in sys.modules
    assert not any(m.startswith("docling") for m in sys.modules)
