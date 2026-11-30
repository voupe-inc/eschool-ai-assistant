from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI

from app.adapters.eschool_client import EschoolClient
from app.config import settings
from app.pipeline.orchestrator import SearchPipelineOrchestrator
from app.schemas import ChatRequest, ChatResponse, SearchCriteria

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
