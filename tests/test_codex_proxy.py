import json

import httpx
import pytest
from fastapi import FastAPI

from app.applications.linklens.api.routes import codex_proxy as proxy


@pytest.fixture(autouse=True)
def proxy_settings(monkeypatch):
    monkeypatch.setattr(proxy.settings, "codex_base_url", "https://model.test/v1")
    monkeypatch.setattr(proxy.settings, "codex_proxy_base_url", "http://127.0.0.1:8000/internal/codex/v1")
    monkeypatch.setattr(proxy.settings, "codex_api_key", "test-key")


def payload():
    return {"model": "test", "stream": True, "input": [
        {"role": "user", "content": "question"},
        {"type": "reasoning", "id": "rs_old", "encrypted_content": "cipher"},
        {"type": "function_call", "call_id": "call_1", "name": "read", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call_1", "output": "evidence"},
    ]}


def event(kind, **extra):
    return "data: " + json.dumps({"type": kind, **extra}) + "\n\n"


def sse(text):
    return httpx.Response(200, headers={"content-type": "text/event-stream",
                                      "x-codex-turn-state": "state"}, content=text)


async def consume(response):
    if hasattr(response, "body_iterator"):
        return b"".join([chunk async for chunk in response.body_iterator]).decode()
    return response.body.decode()


@pytest.mark.anyio
async def test_http_failure_retries_once_preserving_tools_and_headers():
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-key"
        assert request.headers["x-client-request-id"] == "trace"
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {"code": "invalid_encrypted_content"}})
        return sse(event("response.completed"))
    original = payload()
    response = await proxy.proxy_response(original, "responses", transport=httpx.MockTransport(handler),
                                          request_headers={"x-client-request-id": "trace"})
    assert "response.completed" in await consume(response)
    assert len(requests) == 2
    assert requests[0] == original
    assert requests[1]["input"] == [original["input"][i] for i in (0, 2, 3)]
    assert response.headers["x-codex-turn-state"] == "state"
    assert original["input"][1]["encrypted_content"] == "cipher"


@pytest.mark.anyio
async def test_sse_failure_discards_old_prelude_and_retries():
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return sse(event("response.created", response={"id": "old"}) +
                       event("response.failed", response={"error": {"message": "invalid_encrypted_content"}}))
        return sse(event("response.created", response={"id": "new"}) + event("response.completed"))
    response = await proxy.proxy_response(payload(), "responses", transport=httpx.MockTransport(handler))
    text = await consume(response)
    assert '"old"' not in text
    assert '"new"' in text
    assert len(requests) == 2


@pytest.mark.anyio
async def test_no_retry_after_tool_output():
    requests = []
    content = event("response.created") + event("response.output_item.added", item={"type": "function_call"}) + event("error", code="invalid_encrypted_content")
    def handler(request):
        requests.append(request)
        return sse(content)
    response = await proxy.proxy_response(payload(), "responses", transport=httpx.MockTransport(handler))
    assert await consume(response) == content
    assert len(requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("code,encrypted", [("rate_limit_exceeded", True), ("invalid_encrypted_content", False)])
async def test_other_errors_or_no_encrypted_context_are_not_retried(code, encrypted):
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(400, json={"error": {"code": code}})
    body = payload()
    if not encrypted:
        body["input"].pop(1)
    response = await proxy.proxy_response(body, "responses", transport=httpx.MockTransport(handler))
    assert response.status_code == 400
    assert len(requests) == 1


@pytest.mark.anyio
async def test_second_error_is_returned_without_third_attempt():
    requests = []
    def handler(request):
        requests.append(request)
        return sse(event("error", code="invalid_encrypted_content"))
    response = await proxy.proxy_response(payload(), "responses", transport=httpx.MockTransport(handler))
    assert "invalid_encrypted_content" in await consume(response)
    assert len(requests) == 2


@pytest.mark.anyio
async def test_normal_json_and_compact_are_forwarded():
    def handler(request):
        assert request.url.path == "/v1/responses/compact"
        return httpx.Response(200, json={"output": []})
    response = await proxy.proxy_response(payload(), "responses/compact", transport=httpx.MockTransport(handler))
    assert json.loads(await consume(response)) == {"output": []}


@pytest.mark.anyio
@pytest.mark.parametrize("host,key,status", [("172.18.0.3", "test-key", 403), ("127.0.0.1", "wrong", 401)])
async def test_endpoint_rejects_external_clients_and_wrong_keys(host, key, status):
    app = FastAPI()
    app.include_router(proxy.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 1)), base_url="http://test") as client:
        response = await client.post("/internal/codex/v1/responses", json=payload(),
                                     headers={"authorization": "Bearer " + key})
    assert response.status_code == status


@pytest.mark.anyio
async def test_chunked_stream_preserves_text_and_closes_upstream():
    closed = []
    content = event("response.created") + event("response.output_text.delta", delta="中文答案") + event("response.completed")
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            raw = content.encode()
            for start in range(0, len(raw), 7):
                yield raw[start:start + 7]
        async def aclose(self):
            closed.append(True)
    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks())
    response = await proxy.proxy_response(payload(), "responses", transport=httpx.MockTransport(handler))
    assert await consume(response) == content
    assert closed
