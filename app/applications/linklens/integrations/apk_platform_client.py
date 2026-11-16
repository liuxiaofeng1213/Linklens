"""公司 Artifactory 的匿名查询与 APK 下载客户端。"""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.errors import APKToolError
from app.applications.linklens.schemas.apk import (
    ApkDownloadRequest,
    ApkErrorCode,
    ArtifactMetadata,
    Coverage,
    Variant,
)


T = TypeVar("T")
VARIANTS: tuple[Variant, ...] = ("zygote64_32", "zygote32")
CHUNK_SIZE = 1024 * 1024
MAX_METADATA_BYTES = 4 * 1024 * 1024


class APKPlatformClient:
    """查询最新 APK 并下载到调用方指定的临时路径。

    缓存选择、APK 结构校验和正式文件发布由上层负责。
    客户端只控制 HTTP 请求超时和重试；整次任务的总时限由下载管理层控制。
    自建 HTTP 客户端使用 async with 或 aclose 关闭；外部传入的由外部管理。
    """

    def __init__(
        self, config: APKSettings, *, http: httpx.AsyncClient | None = None
    ) -> None:
        self.config = config
        self._base_url = config.base_url.rstrip("/")
        try:
            base = httpx.URL(self._base_url)
        except httpx.InvalidURL:
            raise ValueError("base_url 配置格式不合法") from None
        if base.userinfo:
            raise ValueError("base_url 不支持用户名或密码，当前仓库使用匿名访问")
        self._owns_http = http is None
        self._http = http if http is not None else httpx.AsyncClient()

    async def __aenter__(self) -> "APKPlatformClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def find_latest_apk(self, package_name: str) -> ArtifactMetadata:
        """查询两个候选目录，返回唯一选定的 APK 元数据。"""

        try:
            request = ApkDownloadRequest(package_name=package_name)
        except ValidationError:
            raise APKToolError(ApkErrorCode.INVALID_ARGUMENT, "APK 包名格式不合法") from None
        return await self._find_latest_apk(request.package_name)

    async def _find_latest_apk(self, package_name: str) -> ArtifactMetadata:
        for variant in VARIANTS:
            folder_path = f"{self.config.repository}/{package_name}/{variant}/latest"
            folder_url = f"{self._base_url}/api/storage/{folder_path}"
            folder = await self._get_json(folder_url)
            if folder is None:
                continue
            selection = self._select_apk(folder)
            if selection is None:
                continue
            filename, coverage = selection
            data = await self._get_json(f"{folder_url}/{quote(filename, safe='')}")
            if data is None:
                continue
            checksums = data.get("checksums")
            if checksums is None:
                checksums = {}
            if not isinstance(checksums, dict):
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库摘要字段格式不合法")
            sha = checksums.get("sha256")
            if sha is not None and not isinstance(sha, str):
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库 SHA256 格式不合法")
            size = data.get("size")
            if size is not None:
                if isinstance(size, str) and size.isascii() and size.isdigit():
                    size = int(size)
                if type(size) is not int or size <= 0:
                    raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库文件大小不合法")
            download_uri = data.get("downloadUri")
            if not isinstance(download_uri, str) or not download_uri.strip():
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库未提供 APK 下载链接")
            try:
                return ArtifactMetadata(
                    package_name=package_name,
                    repository_path=f"{folder_path}/{filename}",
                    variant=variant,
                    download_uri=download_uri,
                    sha256=sha.lower() if sha is not None else None,
                    size_bytes=size,
                    coverage=coverage,
                    resolved_at=datetime.now(timezone.utc),
                )
            except ValidationError:
                raise APKToolError(
                    ApkErrorCode.INVALID_METADATA, "仓库 APK 元数据格式不合法"
                ) from None
        raise APKToolError(ApkErrorCode.ARTIFACT_NOT_FOUND, "仓库中未找到该包名的 APK")

    # 选择 APK 文件名和覆盖率
    @staticmethod
    def _select_apk(folder: dict[str, Any]) -> tuple[str, Coverage] | None:
        children = folder.get("children")
        if not isinstance(children, list):
            raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库目录内容格式不合法")
        files: list[str] = []
        for child in children:
            if not isinstance(child, dict) or not isinstance(child.get("uri"), str):
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库目录条目格式不合法")
            if child.get("folder") is True:
                continue
            if child.get("folder", False) is not False:
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库目录类型不合法")
            name = child["uri"].removeprefix("/")
            if not name.lower().endswith(".apk"):
                continue
            if "/" in name or "\\" in name:
                raise APKToolError(ApkErrorCode.INVALID_METADATA, "APK 文件名包含路径分隔符")
            files.append(name)
        if not files:
            return None
        if len(files) == 1:
            return files[0], "single_apk"
        bases = [name for name in files if name.lower() == "base.apk"]
        if len(bases) == 1:
            return bases[0], "base_only"
        raise APKToolError(
            ApkErrorCode.AMBIGUOUS_ARTIFACT, "目录包含多个 APK，无法选定唯一的 base.apk"
        )

    @asynccontextmanager
    async def _response(
        self, url: str, *, description: str
    ) -> AsyncIterator[httpx.Response]:
        for _ in range(4):
            try:
                request = self._http.build_request(
                    "GET", url, timeout=httpx.Timeout(60.0, connect=10.0)
                )
                # 外部传入客户端时，也不继承它的账号认证和登录 Cookie。
                for header in ("authorization", "x-jfrog-art-api", "cookie"):
                    request.headers.pop(header, None)
                response = await self._http.send(
                    request, stream=True, auth=None, follow_redirects=False
                )
            except (httpx.InvalidURL, httpx.UnsupportedProtocol):
                raise APKToolError(
                    ApkErrorCode.INVALID_METADATA, f"{description}格式不合法或协议不受支持"
                ) from None
            try:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise APKToolError(
                            ApkErrorCode.INVALID_METADATA, f"{description}重定向缺少地址"
                        )
                    try:
                        url = str(response.url.join(location))
                    except httpx.InvalidURL:
                        raise APKToolError(
                            ApkErrorCode.INVALID_METADATA, f"{description}重定向地址格式不合法"
                        ) from None
                    continue
                yield response
                return
            finally:
                await response.aclose()
        raise APKToolError(ApkErrorCode.DOWNLOAD_FAILED, "仓库重定向次数过多")

    @staticmethod
    def _check_status(response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        if status in (401, 403):
            raise APKToolError(ApkErrorCode.AUTH_FAILED, "仓库拒绝匿名访问")
        if status == 404:
            raise APKToolError(ApkErrorCode.ARTIFACT_NOT_FOUND, "仓库文件不存在")
        raise APKToolError(
            ApkErrorCode.DOWNLOAD_FAILED,
            f"仓库请求失败（HTTP {status}）",
            retryable=status in (408, 429, 500, 502, 503, 504),
        )

    async def _retry(self, operation: Callable[[], Awaitable[T]]) -> T:
        for attempt in range(self.config.retries + 1):
            try:
                return await operation()
            except APKToolError as exc:
                error = exc
            except httpx.TimeoutException:
                error = APKToolError(ApkErrorCode.TIMEOUT, "仓库请求超时", retryable=True)
            except httpx.HTTPError:
                error = APKToolError(ApkErrorCode.NETWORK_ERROR, "仓库网络请求失败", retryable=True)
            except OSError:
                error = APKToolError(ApkErrorCode.LOCAL_IO_ERROR, "无法写入或清理 APK 临时文件")
            if not error.retryable or attempt == self.config.retries:
                raise error from None
            await asyncio.sleep(self.config.retry_delay * (2**attempt))
        raise AssertionError("重试次数配置不合法")

    async def _get_json(self, url: str) -> dict[str, Any] | None:
        async def fetch() -> dict[str, Any] | None:
            async with self._response(url, description="仓库接口地址") as response:
                if response.status_code == 404:
                    return None
                self._check_status(response)
                # Content-Length 仅用于提前拒绝；无响应头或声明偏小时仍按实际读取量限制。
                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        declared_size = int(content_length)
                        if declared_size < 0:
                            raise ValueError
                    except ValueError:
                        raise APKToolError(
                            ApkErrorCode.INVALID_METADATA, "仓库元数据响应长度不合法"
                        ) from None
                    if declared_size > MAX_METADATA_BYTES:
                        raise APKToolError(
                            ApkErrorCode.INVALID_METADATA, "仓库元数据响应超过 4 MiB 上限"
                        )
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    if len(body) + len(chunk) > MAX_METADATA_BYTES:
                        raise APKToolError(
                            ApkErrorCode.INVALID_METADATA, "仓库元数据响应超过 4 MiB 上限"
                        )
                    body.extend(chunk)
                    await asyncio.sleep(0)
                try:
                    data = json.loads(body)
                except (ValueError, RecursionError):
                    raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库返回的内容不是 JSON") from None
                if not isinstance(data, dict):
                    raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库元数据必须是 JSON 对象")
                return data
        return await self._retry(fetch)

    async def download_to(self, metadata: ArtifactMetadata, target_path: Path) -> tuple[str, int]:
        """写入尚不存在的临时文件，返回实际 SHA256 和字节数。

        不覆盖已有文件；失败、取消及重试前清理本次创建的临时文件。
        """

        if metadata.size_bytes is not None and metadata.size_bytes > self.config.max_size_bytes:
            raise APKToolError(ApkErrorCode.FILE_TOO_LARGE, "APK 超出配置的文件大小上限")
        if not metadata.download_uri.strip():
            raise APKToolError(ApkErrorCode.INVALID_METADATA, "仓库未提供 APK 下载链接")
        return await self._retry(lambda: self._download_once(metadata, target_path))

    async def _download_once(self, metadata: ArtifactMetadata, target_path: Path) -> tuple[str, int]:
        created = False
        completed = False
        try:
            async with self._response(metadata.download_uri, description="APK 下载链接") as response:
                self._check_status(response)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                size = 0
                with target_path.open("xb") as output:
                    created = True
                    async for chunk in response.aiter_bytes(CHUNK_SIZE):
                        size += len(chunk)
                        if size > self.config.max_size_bytes:
                            raise APKToolError(ApkErrorCode.FILE_TOO_LARGE, "APK 超出配置的文件大小上限")
                        output.write(chunk)
                        digest.update(chunk)
                        # 允许缓存于内存的响应在分块之间处理取消和其他下载任务。
                        await asyncio.sleep(0)
                sha256 = digest.hexdigest()
                if size == 0:
                    raise APKToolError(ApkErrorCode.INVALID_APK, "下载的 APK 文件为空")
                if metadata.size_bytes is not None and size != metadata.size_bytes:
                    raise APKToolError(ApkErrorCode.SIZE_MISMATCH, "APK 实际大小与仓库记录不一致")
                if metadata.sha256 is not None and sha256 != metadata.sha256:
                    raise APKToolError(ApkErrorCode.CHECKSUM_MISMATCH, "APK SHA256 与仓库记录不一致")
            completed = True
            return sha256, size
        finally:
            if created and not completed:
                target_path.unlink(missing_ok=True)
