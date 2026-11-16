import httpx
import pytest

from app.applications.linklens.integrations.apk_platform_client import APKPlatformClient
from app.applications.linklens.schemas.apk import ApkErrorCode
from app.applications.linklens.errors import APKToolError

pytestmark = pytest.mark.anyio
PACKAGE = "com.example.app"


@pytest.mark.parametrize("first_files", [None, [], ["readme.txt"]])
async def test_fallback_for_missing_or_empty_primary(platform, repository, first_files):
    repository.files64 = first_files
    repository.files32 = ["only.apk"]
    result = await platform.find_latest_apk(PACKAGE)
    assert result.variant == "zygote32"
    assert result.repository_path.endswith("/only.apk")


async def test_base_is_preferred_and_coverage_is_partial(platform, repository):
    repository.files64 = ["feature.apk", "base.apk", "notes.txt"]
    result = await platform.find_latest_apk(PACKAGE)
    assert result.repository_path.endswith("/base.apk")
    assert result.coverage == "base_only"
    assert "private-link" not in result.model_dump_json()


@pytest.mark.parametrize("files", [["a.apk", "b.apk"], ["base.apk", "BASE.apk"]])
async def test_ambiguous_files_do_not_fall_back(platform, repository, files):
    repository.files64 = files
    repository.files32 = ["base.apk"]
    with pytest.raises(APKToolError) as caught:
        await platform.find_latest_apk(PACKAGE)
    assert caught.value.code == ApkErrorCode.AMBIGUOUS_ARTIFACT
    assert len(repository.requests) == 1


async def test_no_artifact(platform, repository):
    repository.files64 = None
    with pytest.raises(APKToolError) as caught:
        await platform.find_latest_apk(PACKAGE)
    assert caught.value.code == ApkErrorCode.ARTIFACT_NOT_FOUND


@pytest.mark.parametrize("status,code", [(401, "AUTH_FAILED"), (403, "AUTH_FAILED"), (503, "DOWNLOAD_FAILED")])
async def test_http_errors_not_disguised_as_missing(platform, repository, status, code):
    repository.status = status
    with pytest.raises(APKToolError) as caught:
        await platform.find_latest_apk(PACKAGE)
    assert caught.value.code == code
    assert len(repository.requests) == 1


@pytest.mark.parametrize("updates", [
    {"downloadUri": ""}, {"downloadUri": "https://untrusted.test/app.apk"},
    {"checksums": {"sha256": "bad"}}, {"checksums": []},
    {"size": -1}, {"size": True}, {"lastModified": []},
])
async def test_invalid_metadata(platform, repository, updates):
    repository.metadata_updates = updates
    with pytest.raises(APKToolError) as caught:
        await platform.find_latest_apk(PACKAGE)
    assert caught.value.code == ApkErrorCode.INVALID_METADATA


async def test_metadata_retry_is_bounded(config, repository):
    config.retries = 2
    repository.status = 503
    async with httpx.AsyncClient(transport=httpx.MockTransport(repository.handle)) as http:
        client = APKPlatformClient(config, http=http)
        with pytest.raises(APKToolError):
            await client.find_latest_apk(PACKAGE)
    assert len(repository.requests) == 3


async def test_download_redirect_does_not_forward_credentials(config, repository, tmp_path):
    from pydantic import SecretStr
    config.token = SecretStr("test-secret")
    config.download_origins = ["https://cdn.test"]

    async def hook(request):
        if request.url.host == "cdn.test":
            assert "authorization" not in request.headers
            assert "x-jfrog-art-api" not in request.headers
            return httpx.Response(200, content=repository.body)
        assert request.headers["authorization"] == "Bearer test-secret"
        if request.url.path == "/download":
            return httpx.Response(302, headers={"location": "https://cdn.test/file.apk"})
    repository.hook = hook
    async with httpx.AsyncClient(transport=httpx.MockTransport(repository.handle)) as http:
        client = APKPlatformClient(config, http=http)
        metadata = await client.find_latest_apk(PACKAGE)
        sha, size = await client.download_to(metadata, tmp_path / "file.part")
    assert sha == repository.sha
    assert size == len(repository.body)


async def test_redirect_to_untrusted_origin_is_rejected(platform, repository, tmp_path):
    async def hook(request):
        if request.url.path == "/download":
            return httpx.Response(302, headers={"location": "https://untrusted.test/file.apk"})
    repository.hook = hook
    metadata = await platform.find_latest_apk(PACKAGE)
    with pytest.raises(APKToolError) as caught:
        await platform.download_to(metadata, tmp_path / "file.part")
    assert caught.value.code == ApkErrorCode.INVALID_METADATA
    assert not any(r.url.host == "untrusted.test" for r in repository.requests)
