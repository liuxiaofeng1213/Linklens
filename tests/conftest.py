import hashlib
import io
import os
import zipfile

import httpx
import pytest

from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.integrations.apk_platform_client import APKPlatformClient


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_apk_environment(monkeypatch):
    for name in os.environ:
        if name.startswith("LINKLENS_APK_"):
            monkeypatch.delenv(name)
    # API TestClient 会走 FastAPI lifespan，避免测试里自动拉起真实 MCP。
    monkeypatch.setenv("LINKLENS_APK_MCP_AUTOSTART", "false")


@pytest.fixture
def config(tmp_path):
    return APKSettings(
        _env_file=None, base_url="https://artifact.test/artifactory",
        workspace_root=tmp_path, retries=0, retry_delay=0,
    )


def apk_bytes(marker="sample"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("AndroidManifest.xml", f'<manifest package="com.example.app">{marker}</manifest>')
    return output.getvalue()


class Repository:
    def __init__(self):
        self.body = apk_bytes()
        self.files64 = ["base.apk"]
        self.files32 = None
        self.metadata_updates = {}
        self.status = None
        self.downloads = 0
        self.requests = []
        self.hook = None

    @property
    def sha(self):
        return hashlib.sha256(self.body).hexdigest()

    async def handle(self, request):
        self.requests.append(request)
        if self.hook:
            override = await self.hook(request)
            if override is not None:
                return override
        if self.status:
            return httpx.Response(self.status)
        path = request.url.path
        if path == "/download":
            self.downloads += 1
            return httpx.Response(200, content=self.body)
        if path.endswith("/latest"):
            files = self.files64 if "zygote64_32" in path else self.files32
            if files is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"children": [
                {"uri": "/" + name, "folder": False} for name in files
            ]})
        if "/latest/" in path:
            data = {
                "downloadUri": "https://artifact.test/download?signature=private-link",
                "checksums": {"sha256": self.sha}, "size": str(len(self.body)),
                "lastModified": "2026-09-07T00:00:00Z",
            }
            data.update(self.metadata_updates)
            return httpx.Response(200, json=data)
        return httpx.Response(404)


@pytest.fixture
def repository():
    return Repository()


@pytest.fixture
async def platform(config, repository):
    async with httpx.AsyncClient(transport=httpx.MockTransport(repository.handle)) as http:
        yield APKPlatformClient(config, http=http)
