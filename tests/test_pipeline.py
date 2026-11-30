from pathlib import Path
import httpx
import pytest

from app.adapters.eschool_client import EschoolClient
from app.pipeline.orchestrator import SearchPipelineOrchestrator

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SEARCH_EBENEZER_HTML = (FIXTURES_DIR / "search_ebenezer.html").read_text(encoding="utf-8")
DETAIL_EBENEZER_HTML = (FIXTURES_DIR / "detail_ebenezer.html").read_text(encoding="utf-8")
SEARCH_MBOGO_HTML = (FIXTURES_DIR / "search_mbogo.html").read_text(encoding="utf-8")
DETAIL_FAHAD_HTML = (FIXTURES_DIR / "detail_fahad.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_orchestrator_end_to_end_with_mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/find-schools/search":
            return httpx.Response(200, text=SEARCH_MBOGO_HTML, request=request)
        if request.url.path == "/schools/king-fahad-islamic-ss":
            return httpx.Response(200, text=DETAIL_FAHAD_HTML, request=request)
        return httpx.Response(200, text="<html><body><h1>School</h1></body></html>", request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://eschool.ug") as http_client:
        adapter = EschoolClient(client=http_client)
        orchestrator = SearchPipelineOrchestrator(adapter)
        response = await orchestrator.run("secondary schools under 1.2m")

    assert len(response.schools) == 2
    assert any(note.code == "STRICT_FEE_FILTER_EXCLUDED_UNPRICED" for note in response.notes)
    assert any(note.code == "FEES_UNPUBLISHED" for note in response.notes)
    assert "King Fahad Islamic Secondary School" in response.reply


@pytest.mark.asyncio
async def test_fee_boundaries_985k_vs_990k_and_1199999_vs_1200000():
    seen_max_fees: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/find-schools/search":
            max_fees_param = request.url.params.get("max_fees")
            seen_max_fees.append(max_fees_param)
            q = (request.url.params.get("q") or "").lower()

            if "ebenezer" in q:
                if max_fees_param == "985000":
                    return httpx.Response(200, text="<html><body><p>Showing 0 of 0 schools</p></body></html>", request=request)
                return httpx.Response(200, text=SEARCH_EBENEZER_HTML, request=request)

            if "fahad" in q:
                if max_fees_param == "1199999":
                    return httpx.Response(200, text="<html><body><p>Showing 0 of 0 schools</p></body></html>", request=request)
                return httpx.Response(200, text=SEARCH_MBOGO_HTML, request=request)

        if request.url.path == "/schools/ebenezer-secondary-school-kisugu":
            return httpx.Response(200, text=DETAIL_EBENEZER_HTML, request=request)
        if request.url.path == "/schools/king-fahad-islamic-ss":
            return httpx.Response(200, text=DETAIL_FAHAD_HTML, request=request)
        return httpx.Response(200, text="<html><body><p>Showing 0 of 0 schools</p></body></html>", request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://eschool.ug") as http_client:
        orchestrator = SearchPipelineOrchestrator(EschoolClient(client=http_client))

        res_985k = await orchestrator.run("ebenezer max 985000")
        res_990k = await orchestrator.run("ebenezer max 990000")
        res_1199999 = await orchestrator.run("fahad max 1199999")
        res_1200000 = await orchestrator.run("fahad max 1200000")

    assert "985000" in seen_max_fees
    assert "990000" in seen_max_fees
    assert "1199999" in seen_max_fees
    assert "1200000" in seen_max_fees

    assert len(res_985k.schools) == 0
    assert any(note.code == "ZERO_RESULTS" for note in res_985k.notes)
    assert len(res_990k.schools) == 1
    assert res_990k.schools[0].name == "Ebenezer Secondary School, Kisugu"

    assert len(res_1199999.schools) == 0
    assert any(note.code == "ZERO_RESULTS" for note in res_1199999.notes)
    assert len(res_1200000.schools) == 2
