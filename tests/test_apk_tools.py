import asyncio
from pathlib import Path

import httpx
import pytest

from app.applications.linklens.tools.apk_tools import download_apk
from tests.conftest import apk_bytes

pytestmark = pytest.mark.anyio
PACKAGE = "com.example.app"


async def test_download_cache_force_and_fresh_latest(config, platform, repository):
    first = await download_apk(PACKAGE, config=config, client=platform)
    cached = await download_apk(PACKAGE, config=config, client=platform)
    assert first.status == cached.status == "success"
    assert not first.artifact.cache_hit
    assert cached.artifact.cache_hit
    assert repository.downloads == 1
    assert cached.artifact.checksum_verified
    assert cached.artifact.downloaded_at == first.artifact.downloaded_at
    assert cached.artifact.resolved_at >= first.artifact.resolved_at
    await download_apk(PACKAGE, config=config, client=platform, force_download=True)
    assert repository.downloads == 2
    repository.body = apk_bytes("new version")
    updated = await download_apk(PACKAGE, config=config, client=platform)
    assert updated.artifact.sha256 != first.artifact.sha256
    assert Path(first.artifact.local_path).is_file()
    assert Path(updated.artifact.local_path).is_absolute()
    assert repository.downloads == 3
    record = Path(updated.artifact.local_path).with_name("artifact.json").read_text()
    assert "signature" not in record
    assert "private-link" not in updated.model_dump_json()


async def test_corrupt_cache_is_redownloaded(config, platform, repository):
    result = await download_apk(PACKAGE, config=config, client=platform)
    Path(result.artifact.local_path).write_bytes(b"broken")
    repaired = await download_apk(PACKAGE, config=config, client=platform)
    assert repaired.status == "success"
    assert not repaired.artifact.cache_hit
    assert Path(repaired.artifact.local_path).read_bytes() == repository.body
    assert repository.downloads == 2


async def test_missing_sha_is_explicit_and_never_assumes_cache_fresh(config, platform, repository):
    repository.metadata_updates = {"checksums": {}}
    first = await download_apk(PACKAGE, config=config, client=platform)
    second = await download_apk(PACKAGE, config=config, client=platform)
    assert first.status == second.status == "success"
    assert not first.artifact.checksum_verified
    assert first.artifact.sha256 == repository.sha
    assert repository.downloads == 2
    assert any("未提供 SHA256" in item for item in first.warnings)


@pytest.mark.parametrize("kind,code", [
    ("checksum", "CHECKSUM_MISMATCH"), ("size", "SIZE_MISMATCH"),
    ("html", "INVALID_APK"), ("empty", "INVALID_APK"),
    ("large", "FILE_TOO_LARGE"),
])
async def test_invalid_download_never_publishes_apk(config, platform, repository, kind, code):
    if kind == "checksum":
        repository.metadata_updates = {"checksums": {"sha256": "0" * 64}}
    elif kind == "size":
        repository.metadata_updates = {"size": len(repository.body) + 1}
    elif kind == "html":
        repository.body = b"<html>login</html>"
    elif kind == "empty":
        repository.body = b""
        repository.metadata_updates = {"size": None}
    elif kind == "large":
        config.max_size_bytes = 10
        repository.metadata_updates = {"size": None}
    result = await download_apk(PACKAGE, config=config, client=platform)
    assert result.error.code == code
    assert not list(config.workspace_root.rglob("app.apk"))
    assert not list(config.workspace_root.rglob("*.part"))


async def test_latest_changes_between_lookup_and_download(config, platform, repository):
    changed = False
    async def hook(request):
        nonlocal changed
        if request.url.path == "/download" and not changed:
            changed = True
            repository.body = apk_bytes("replaced latest")
    repository.hook = hook
    result = await download_apk(PACKAGE, config=config, client=platform)
    assert result.status == "success"
    assert result.artifact.sha256 == repository.sha
    assert repository.downloads == 2


async def test_interrupted_download_cleans_partial_file(config, platform, repository):
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"part" * (1024**2)
            raise httpx.ReadError("network interrupted")
    async def hook(request):
        if request.url.path == "/download":
            return httpx.Response(200, stream=BrokenStream())
    repository.hook = hook
    result = await download_apk(PACKAGE, config=config, client=platform)
    assert result.error.code == "NETWORK_ERROR"
    assert not list(config.workspace_root.rglob("*.part"))
    assert not list(config.workspace_root.rglob("app.apk"))


async def test_cancellation_removes_partial_file(config, platform, repository):
    started = asyncio.Event()
    class WaitingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"part" * (1024**2)
            started.set()
            await asyncio.Event().wait()
    async def hook(request):
        if request.url.path == "/download":
            return httpx.Response(200, stream=WaitingStream())
    repository.hook = hook
    call = asyncio.create_task(download_apk(PACKAGE, config=config, client=platform))
    await asyncio.wait_for(started.wait(), 2)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert not list(config.workspace_root.rglob("*.part"))
    assert not list(config.workspace_root.rglob("app.apk"))
