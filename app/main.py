import logging
import time
from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI, Request

from app.adapters.eschool_client import EschoolClient
from app.config import settings
from app.logging_config import configure_logging, request_id_var
from app.pipeline.orchestrator import SearchPipelineOrchestrator
from app.schemas import ChatRequest, ChatResponse, SearchCriteria

configure_logging(settings.log_level)
logger = logging.getLogger(__name__)

_SESSION_STATE: dict[str, SearchCriteria] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = EschoolClient()
    app.state.orchestrator = SearchPipelineOrchestrator(client)
    try:
        yield
    finally:
        await client.close()


app = FastAPI(title=settings.app_name, lifespan=lifespan)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid4().hex[:12]
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info("%s %s -> %s in %.0f ms", request.method, request.url.path, response.status_code, elapsed_ms)
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception:
        logger.exception("%s %s failed with an unhandled error", request.method, request.url.path)
        raise
    finally:
        request_id_var.reset(token)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": settings.app_name}


@app.post("/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest) -> ChatResponse:
    orchestrator: SearchPipelineOrchestrator = app.state.orchestrator
    session_id = payload.session_id or str(uuid4())
    pending = payload.pending_criteria or _SESSION_STATE.get(session_id)

    response = await orchestrator.run(
        raw_message=payload.message,
        pending_criteria=pending,
        search_now=payload.search_now,
        session_id=session_id,
    )

    if response.pending_criteria is not None:
        _SESSION_STATE[session_id] = response.pending_criteria
    else:
        _SESSION_STATE.pop(session_id, None)

    return response
