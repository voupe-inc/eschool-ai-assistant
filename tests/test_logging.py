import logging
from types import SimpleNamespace

import httpx
import pytest
from httpx import ASGITransport

from app.logging_config import request_id_var
from app.main import app
from app.pipeline import interpreter


@pytest.mark.asyncio
async def test_response_carries_generated_request_id():
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/health")

    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_incoming_request_id_is_echoed_and_logged(caplog):
    transport = ASGITransport(app=app)
    with caplog.at_level(logging.INFO, logger="app.main"):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/health", headers={"X-Request-ID": "trace-123"})

    assert resp.headers["X-Request-ID"] == "trace-123"
    assert any("GET /health -> 200" in r.getMessage() for r in caplog.records)
    assert request_id_var.get() == "-"  # context is reset after the request


@pytest.mark.asyncio
async def test_llm_failure_is_logged_and_falls_back_to_rules(monkeypatch, caplog):
    async def boom(**_kwargs):
        raise RuntimeError("provider down")

    fake_client = SimpleNamespace(
        beta=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=boom)))
    )
    monkeypatch.setattr(interpreter, "_get_llm_client", lambda: fake_client)

    with caplog.at_level(logging.WARNING, logger="app.pipeline.interpreter"):
        criteria = await interpreter.interpret_query("a good school")

    assert criteria.raw_query == "a good school"
    assert any("LLM extraction failed (RuntimeError)" in r.getMessage() for r in caplog.records)
