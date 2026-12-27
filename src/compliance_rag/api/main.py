"""API FastAPI.

Endpoints :
- ``GET  /health``         : état de l'API, de la base et du LLM ;
- ``GET  /v1/status``      : état détaillé (corpus public/restreint, sources, moteurs, LLM) ;
- ``POST /v1/demo-token``  : émet un JWT signé pour la démo (uniquement si DEMO_MODE=true) ;
- ``POST /v1/query``       : question -> réponse citée ou abstention (JWT Bearer obligatoire) ;
- ``GET  /v1/engines``     : moteurs disponibles et moteur par défaut ;
- ``GET  /``               : interface de démonstration ;
- ``GET  /static/*``       : assets CSS/JS de l'interface.

Le rôle utilisé pour PostgreSQL RLS provient exclusivement du JWT vérifié.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from compliance_rag import __version__
from compliance_rag.config import ENGINES, Engine, Settings, get_settings
from compliance_rag.core.models import (
    AccessLevel,
    CorpusStatus,
    DemoTokenRequest,
    DemoTokenResponse,
    LLMInfo,
    QueryRequest,
    QueryResponse,
    StatusResponse,
)
from compliance_rag.observability.tracing import flush
from compliance_rag.pipelines.base import (
    PipelineDependencies,
    build_default_dependencies,
    get_pipeline,
)
from compliance_rag.security.jwt_auth import (
    AuthError,
    Principal,
    create_access_token,
    decode_access_token,
)

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    deps = build_default_dependencies(settings)
    app.state.settings = settings
    app.state.deps = deps
    app.state.pipelines = {}
    if deps.db is not None:
        try:
            deps.db.open()
            deps.db.assert_rls_enforced_for_current_user()
            app.state.db_ready = True
        except Exception as exc:  # l'API démarre, /health signalera la base indisponible
            logger.error("Base de données non prête : %s", exc)
            app.state.db_ready = False
            if "Row-Level Security" in str(exc) or "BYPASSRLS" in str(exc):
                raise
    yield
    flush()
    if deps.db is not None:
        deps.db.close()


app = FastAPI(
    title="compliance-secure-rag",
    version=__version__,
    description=(
        "Assistant RAG de conformité avec citations vérifiées et cloisonnement PostgreSQL RLS."
    ),
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Jeton Bearer requis.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return decode_access_token(credentials.credentials, settings=_settings(request))
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _pipeline_for(request: Request, engine: str | None) -> Any:
    settings = _settings(request)
    chosen = engine or settings.pipeline_engine
    if chosen not in ENGINES:
        raise HTTPException(status_code=422, detail=f"Moteur inconnu : {chosen}")
    cache: dict[str, Any] = request.app.state.pipelines
    if chosen not in cache:
        deps: PipelineDependencies = request.app.state.deps
        cache[chosen] = get_pipeline(chosen, deps=deps, settings=settings)
    return cache[chosen]


@app.get("/health", tags=["system"])
async def health(request: Request) -> dict[str, Any]:
    deps: PipelineDependencies | None = getattr(request.app.state, "deps", None)
    db_ok = bool(deps and deps.db and deps.db.ping())
    settings = _settings(request)
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unavailable",
        "engine": settings.pipeline_engine,
        "llm_status": settings.llm_status,
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "langfuse_enabled": settings.langfuse_enabled,
        "demo_mode": settings.demo_mode,
        "version": __version__,
    }


@app.get("/v1/status", response_model=StatusResponse, tags=["system"])
async def api_status(request: Request) -> StatusResponse:
    deps: PipelineDependencies | None = getattr(request.app.state, "deps", None)
    db_ok = bool(deps and deps.db and deps.db.ping())
    settings = _settings(request)
    corpus = deps.db.corpus_status() if (db_ok and deps and deps.db) else CorpusStatus()
    return StatusResponse(
        status="ok" if db_ok else "degraded",
        database="ok" if db_ok else "unavailable",
        version=__version__,
        demo_mode=settings.demo_mode,
        default_engine=settings.pipeline_engine,
        engines=list(ENGINES),
        llm=LLMInfo(
            status=settings.llm_status,
            provider=settings.llm_provider,
            model=settings.llm_model,
        ),
        langfuse_enabled=settings.langfuse_enabled,
        corpus=corpus,
    )


@app.post("/v1/demo-token", response_model=DemoTokenResponse, tags=["auth"])
async def demo_token(payload: DemoTokenRequest, request: Request) -> DemoTokenResponse:
    settings = _settings(request)
    if not settings.demo_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Endpoint /v1/demo-token désactivé (DEMO_MODE=false).",
        )
    token = create_access_token(
        payload.role, subject=f"space-demo-{payload.role}", settings=settings
    )
    scope: list[AccessLevel] = ["public"] if payload.role == "analyst" else ["public", "restricted"]
    return DemoTokenResponse(
        token=token,
        role=payload.role,
        expires_in_minutes=settings.jwt_ttl_minutes,
        rls_scope=scope,
    )


@app.get("/v1/engines", tags=["system"])
async def engines(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    return {
        "default": settings.pipeline_engine,
        "engines": [
            {"name": "native", "description": "Orchestration Python pure"},
            {"name": "langchain", "description": "Graphe d'état LangGraph"},
        ],
    }


@app.post("/v1/query", response_model=QueryResponse, tags=["rag"])
async def query(
    payload: QueryRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
    engine: Engine | None = None,
) -> QueryResponse:
    pipeline = _pipeline_for(request, payload.engine or engine)
    try:
        result: QueryResponse = await pipeline.aquery(payload.question, principal.role)
    except Exception as exc:
        logger.exception("Erreur pipeline")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service RAG temporairement indisponible.",
        ) from exc
    return result


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
