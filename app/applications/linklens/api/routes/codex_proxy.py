"""仅供本机 Codex 使用的 Responses 转发和一次加密推理降级。"""

import hmac
import json
import logging
from collections.abc import AsyncIterator

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from app.applications.linklens.infra.config import settings

router = APIRouter(prefix="/internal/codex/v1", include_in_schema=False)
_LOGGER = logging.getLogger(__name__)
_PRELUDE_LIMIT = 65536
_HOP_HEADERS = {"host", "content-length", "transfer-encoding", "connection",
                "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
                "trailer", "upgrade", "content-encoding", "accept-encoding"}


def forwarded_headers(headers) -> dict:
    excluded = _HOP_HEADERS | set(headers.get("connection", "").lower().split(","))
    return {k.lower(): v for k, v in headers.items() if k.lower() not in excluded}


def without_encrypted_reasoning(payload: dict) -> dict | None:
    """删除完整的加密 reasoning 条目，保留其他上下文和工具对应关系。"""
    items = payload.get("input")
    if not isinstance(items, list):
        return None
    cleaned = [item for item in items if not (
        isinstance(item, dict) and item.get("type") == "reasoning"
        and item.get("encrypted_content")
    )]
    if len(cleaned) == len(items):
        return None
    return {**payload, "input": cleaned}


def encrypted_error(value: object) -> bool:
    if isinstance(value, dict):
        return any(encrypted_error(item) for item in value.values())
    if isinstance(value, list):
        return any(encrypted_error(item) for item in value)
    return isinstance(value, str) and "invalid_encrypted_content" in value


async def frames(response: httpx.Response) -> AsyncIterator[bytes]:
    lines: list[str] = []
    async for line in response.aiter_lines():
        if line:
            lines.append(line)
        elif lines:
            yield ("\n".join(lines) + "\n\n").encode()
            lines = []
    if lines:
        yield ("\n".join(lines) + "\n\n").encode()


def frame_data(frame: bytes) -> dict | None:
    data = "\n".join(line[5:].lstrip() for line in frame.decode().splitlines()
                     if line.startswith("data:"))
    try:
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except (ValueError, TypeError):
        return None


async def proxy_response(payload: dict, path: str, *, transport=None, request_headers=None) -> Response:
    """HTTP 400 或尚未输出有效事件的 SSE 失败才可重试；不重跑 Agent。"""
    upstream = settings.codex_base_url.rstrip("/") + "/" + path
    if settings.codex_proxy_base_url and upstream.startswith(
        settings.codex_proxy_base_url.rstrip("/") + "/"
    ):
        raise HTTPException(503, "模型上游地址不能指向兼容入口自身")
    client = httpx.AsyncClient(
        transport=transport, timeout=httpx.Timeout(600, connect=15),
        follow_redirects=False,
    )
    response = None
    headers = forwarded_headers(request_headers or {})
    headers.update({
        "authorization": "Bearer " + settings.codex_api_key,
        "content-type": "application/json",
        "user-agent": settings.codex_user_agent,
    })
    async def send(body):
        return await client.send(client.build_request(
            "POST", upstream, json=body, headers=headers,
        ), stream=True)

    try:
        response = await send(payload)
        retried = False
        if response.status_code == 400:
            body = await response.aread()
            cleaned = without_encrypted_reasoning(payload)
            try:
                failed = encrypted_error(json.loads(body))
            except ValueError:
                failed = False
            if failed and cleaned is not None:
                await response.aclose()
                _LOGGER.warning("Codex 加密推理降级: transport=http retry=1")
                response = await send(cleaned)
                retried = True

        if response.status_code != 200 or "text/event-stream" not in response.headers.get("content-type", ""):
            body = await response.aread()
            result = Response(body, status_code=response.status_code,
                              headers=forwarded_headers(response.headers))
            await response.aclose()
            await client.aclose()
            return result

        iterator = frames(response).__aiter__()
        prelude: list[bytes] = []
        size = 0
        async for frame in iterator:
            data = frame_data(frame)
            event_type = data.get("type") if data else None
            cleaned = without_encrypted_reasoning(payload)
            if (not retried and cleaned is not None
                and event_type in {"error", "response.failed"}
                and encrypted_error(data)):
                await response.aclose()
                _LOGGER.warning("Codex 加密推理降级: transport=sse retry=1")
                response = await send(cleaned)
                retried = True
                prelude = []
                if response.status_code != 200 or "text/event-stream" not in response.headers.get("content-type", ""):
                    body = await response.aread()
                    result = Response(body, status_code=response.status_code,
                                      headers=forwarded_headers(response.headers))
                    await response.aclose()
                    await client.aclose()
                    return result
                iterator = frames(response).__aiter__()
                break
            prelude.append(frame)
            size += len(frame)
            # 仅 created/in_progress 和注释心跳可暂存；任何输出事件均提交。
            heartbeat = data is None and frame.lstrip().startswith(b":")
            if (not heartbeat and event_type not in {"response.created", "response.in_progress"}) or size >= _PRELUDE_LIMIT:
                break

        async def stream():
            try:
                for frame in prelude:
                    yield frame
                async for frame in iterator:
                    yield frame
            finally:
                await response.aclose()
                await client.aclose()

        output_headers = forwarded_headers(response.headers)
        output_headers.update({"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        return StreamingResponse(stream(), media_type="text/event-stream", headers=output_headers)
    except BaseException:
        if response is not None:
            await response.aclose()
        await client.aclose()
        raise


@router.post("/responses")
@router.post("/responses/compact")
async def responses(request: Request):
    if not settings.codex_proxy_base_url:
        raise HTTPException(404)
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403)
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                               ("Bearer " + settings.codex_api_key).encode()):
        raise HTTPException(401)
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "请求必须是 JSON 对象") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求必须是 JSON 对象")
    try:
        return await proxy_response(payload, request.url.path.rsplit("/v1/", 1)[1],
                                    request_headers=request.headers)
    except httpx.HTTPError:
        raise HTTPException(502, "模型上游连接失败") from None
