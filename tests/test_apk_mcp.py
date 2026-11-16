import asyncio
import socket

import httpx
import pytest
import uvicorn
from mcp import Client

from app.applications.linklens.integrations.apk_platform_client import APKPlatformClient
from app.applications.linklens.schemas.apk import ApkDownloadResult
from app.applications.linklens.tools import mcp_server

pytestmark = pytest.mark.anyio
PACKAGE = "com.example.app"


@pytest.fixture
def service(config, repository, monkeypatch):
    instances = []

    class TestPlatformClient(APKPlatformClient):
        def __init__(self, settings):
            http = httpx.AsyncClient(transport=httpx.MockTransport(repository.handle))
            super().__init__(settings, http=http)
            # 测试客户端接管 mock HTTP 连接，验证服务生命周期会关闭它。
            self._owns_http = True
            instances.append(self)

    monkeypatch.setattr(mcp_server, "APKPlatformClient", TestPlatformClient)
    return mcp_server.create_server(config), instances


async def call_apk(client, package_name=PACKAGE, *, force_download=False):
    result = await client.call_tool("download_apk", {
        "package_name": package_name,
        "force_download": force_download,
    })
    return ApkDownloadResult.model_validate(result.structured_content)


async def test_schema_cache_force_and_client_lifecycle(service, repository):
    server, instances = service
    async with Client(server, raise_exceptions=True) as client:
        listing = await client.list_tools()
        tool = next(t for t in listing.tools if t.name == "download_apk")
        assert set(tool.input_schema["properties"]) == {"package_name", "force_download"}
        assert tool.description
        assert tool.output_schema is not None
        results = await asyncio.gather(*(call_apk(client) for _ in range(3)))
        assert all(result.status == "success" for result in results)
        assert sum(result.artifact.cache_hit for result in results) == 2
        assert repository.downloads == 1
        forced = await call_apk(client, force_download=True)
        assert forced.status == "success"
        assert not forced.artifact.cache_hit
        assert repository.downloads == 2
        request_count = len(repository.requests)
        failed = await call_apk(client, "../../escape")
        assert failed.error.code == "INVALID_ARGUMENT"
        assert len(repository.requests) == request_count
        assert len(instances) == 1
        assert not instances[0]._http.is_closed
    assert instances[0]._http.is_closed


async def test_five_packages_run_in_parallel_and_fail_independently(service, repository):
    server, _ = service
    entered = set()
    full = asyncio.Event()
    release = asyncio.Event()

    async def hook(request):
        if request.url.path.endswith("/latest"):
            package = request.url.path.split("/")[-3]
            entered.add(package)
            if len(entered) == 5:
                full.set()
            await release.wait()
            if package == "com.example.bad":
                return httpx.Response(403)

    repository.hook = hook
    async with Client(server, raise_exceptions=True) as client:
        tasks = [asyncio.create_task(call_apk(client, f"com.example.{name}"))
                 for name in ["bad", "a", "b", "c", "d"]]
        try:
            await asyncio.wait_for(full.wait(), 3)
        finally:
            release.set()
            results = await asyncio.gather(*tasks)
        assert results[0].error.code == "AUTH_FAILED"
        assert all(result.status == "success" for result in results[1:])
        assert repository.downloads == 4


async def test_forced_request_waits_for_same_package_only(service, monkeypatch):
    server, _ = service
    entered = asyncio.Event()
    forced_arrived = asyncio.Event()
    release = asyncio.Event()
    calls = []
    fetch = mcp_server.fetch_apk

    async def tracked_fetch(package_name, **kwargs):
        calls.append((package_name, kwargs["force_download"]))
        if package_name == PACKAGE and not kwargs["force_download"]:
            entered.set()
            await release.wait()
        return await fetch(package_name, **kwargs)

    class ObservedLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                forced_arrived.set()
            return await super().acquire()

    monkeypatch.setattr(mcp_server, "fetch_apk", tracked_fetch)
    original_state = mcp_server.ServiceState
    def state_factory(**kwargs):
        return original_state(**kwargs, package_locks={PACKAGE: ObservedLock()})
    monkeypatch.setattr(mcp_server, "ServiceState", state_factory)
    async with Client(server, raise_exceptions=True) as client:
        tasks = [asyncio.create_task(call_apk(client))]
        try:
            await asyncio.wait_for(entered.wait(), 3)
            tasks.append(asyncio.create_task(call_apk(client, force_download=True)))
            await asyncio.wait_for(forced_arrived.wait(), 3)
            other = await asyncio.wait_for(call_apk(client, "com.example.other"), 3)
            assert other.status == "success"
            assert (PACKAGE, True) not in calls
        finally:
            release.set()
            results = await asyncio.gather(*tasks)
        assert all(result.status == "success" for result in results)
        assert not results[1].artifact.cache_hit
        assert calls == [(PACKAGE, False), ("com.example.other", False), (PACKAGE, True)]


async def test_download_timeout_cleans_files_and_releases_lock(service, config, repository):
    server, _ = service
    config.total_timeout = 0.2
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    class WaitingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"part" * (1024**2)
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    async def hook(request):
        if request.url.path == "/download":
            return httpx.Response(200, stream=WaitingStream())

    repository.hook = hook
    async with Client(server, raise_exceptions=True) as client:
        result = await call_apk(client)
        assert entered.is_set()
        assert cancelled.is_set()
        assert result.error.code == "TIMEOUT"
        assert result.error.retryable
        assert not list(config.workspace_root.rglob("*.part"))
        assert not list(config.workspace_root.rglob(".download-*"))
        assert not list(config.workspace_root.rglob("app.apk"))
        repository.hook = None
        config.total_timeout = 5
        assert (await call_apk(client)).status == "success"


async def test_lock_wait_uses_total_timeout_without_cancelling_owner(service, config, repository):
    server, _ = service
    config.total_timeout = 5
    entered = asyncio.Event()
    release = asyncio.Event()

    async def hook(request):
        if request.url.path == "/download":
            entered.set()
            await release.wait()

    repository.hook = hook
    async with Client(server, raise_exceptions=True) as client:
        owner = asyncio.create_task(call_apk(client))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            config.total_timeout = 0.1
            waiter = await call_apk(client)
            assert waiter.error.code == "TIMEOUT"
            assert not owner.done()
        finally:
            release.set()
            result = await owner
        assert result.status == "success"
        assert repository.downloads == 1


async def test_two_http_clients_share_one_lifespan_and_cache(service, repository):
    server, instances = service
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    runtime = uvicorn.Server(uvicorn.Config(
        server.streamable_http_app(), log_level="critical", lifespan="on",
    ))
    serving = asyncio.create_task(runtime.serve(sockets=[sock]))
    try:
        async def ready():
            while not runtime.started:
                if serving.done():
                    await serving
                    raise AssertionError("MCP server exited before startup")
                await asyncio.sleep(0.01)
        await asyncio.wait_for(ready(), 5)
        async with Client(f"http://127.0.0.1:{port}/mcp", mode="legacy") as first:
            async with Client(f"http://127.0.0.1:{port}/mcp", mode="legacy") as second:
                results = await asyncio.gather(call_apk(first), call_apk(second))
                assert all(result.status == "success" for result in results)
                assert sum(result.artifact.cache_hit for result in results) == 1
                assert len(instances) == 1
                assert repository.downloads == 1
    finally:
        runtime.should_exit = True
        try:
            await asyncio.wait_for(serving, 5)
        finally:
            sock.close()
    assert instances[0]._http.is_closed
