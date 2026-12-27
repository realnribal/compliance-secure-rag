"""Double moteur derrière une interface unique : CompliancePipeline (native | langchain)."""

from compliance_rag.pipelines.base import (
    CompliancePipeline,
    PipelineDependencies,
    build_default_dependencies,
    get_pipeline,
)

__all__ = [
    "CompliancePipeline",
    "PipelineDependencies",
    "build_default_dependencies",
    "get_pipeline",
]
