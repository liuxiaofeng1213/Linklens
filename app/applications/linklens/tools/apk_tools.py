"""APK 下载流程：检查缓存、获取文件、校验结构并保存。"""

import asyncio
import hashlib
import os
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.errors import APKToolError
from app.applications.linklens.integrations.apk_platform_client import APKPlatformClient
from app.applications.linklens.schemas.apk import (
    ApkArtifact,
    ApkDownloadRequest,
    ApkDownloadResult,
    ApkErrorCode,
    ArtifactMetadata,
)


CHUNK_SIZE = 1024 * 1024
MAX_CACHE_RECORD_BYTES = 64 * 1024


async def download_apk(
    package_name: str,
    *,
    config: APKSettings,
    client: APKPlatformClient,
    force_download: bool = False,
) -> ApkDownloadResult:
    """获取当前 APK，优先复用摘要匹配的本地缓存。

    调用方负责管理 client 的生命周期、并发和总超时。
    同一包名的并行调用应由下载管理层串行处理。

    APK 结构检查仅确认 ZIP 可打开且包含 AndroidManifest.xml，
    不解析实际包名、版本或国家适用性。
    """

    try:
        request = ApkDownloadRequest(
            package_name=package_name,
            force_download=force_download,
        )
    except ValidationError:
        return ApkDownloadResult.failure(
            ApkErrorCode.INVALID_ARGUMENT,
            "包名或 force_download 参数不合法",
        )

    try:
        # 每次都查询仓库，不能仅凭本地文件存在就认为它是最新版。
        metadata = await client.find_latest_apk(request.package_name)

        try:
            artifact = await _obtain_apk(
                metadata,
                config=config,
                client=client,
                force_download=request.force_download,
            )
        except APKToolError as error:
            if error.code not in (
                ApkErrorCode.CHECKSUM_MISMATCH,
                ApkErrorCode.SIZE_MISMATCH,
            ):
                raise

            # latest 可能在查询与下载之间被更新。
            # 只有仓库记录确实变化时，才按新记录再尝试一次。
            refreshed = await client.find_latest_apk(request.package_name)
            if (
                refreshed.repository_path,
                refreshed.sha256,
                refreshed.size_bytes,
            ) == (
                metadata.repository_path,
                metadata.sha256,
                metadata.size_bytes,
            ):
                raise

            metadata = refreshed
            artifact = await _obtain_apk(
                metadata,
                config=config,
                client=client,
                force_download=request.force_download,
            )

        warnings: list[str] = []
        if metadata.sha256 is None:
            warnings.append(
                "仓库未提供 SHA256，已计算本地摘要，"
                "但无法与仓库比对；本次未复用缓存。"
            )
        if metadata.coverage == "base_only":
            warnings.append(
                "仓库包含多个 APK，本次只获取 base.apk，"
                "后续分析不覆盖其他拆分 APK。"
            )

        return ApkDownloadResult(
            status="success",
            artifact=artifact,
            warnings=warnings,
        )

    except APKToolError as error:
        return ApkDownloadResult.failure(
            error.code,
            error.message,
            retryable=error.retryable,
        )
    except OSError:
        return ApkDownloadResult.failure(
            ApkErrorCode.LOCAL_IO_ERROR,
            "无法读取或保存本地 APK 缓存",
        )


async def _obtain_apk(
    metadata: ArtifactMetadata,
    *,
    config: APKSettings,
    client: APKPlatformClient,
    force_download: bool,
) -> ApkArtifact:
    root = config.workspace_root.resolve()

    if not force_download and metadata.sha256 is not None:
        cached = await _read_cache(
            root,
            metadata,
            max_size_bytes=config.max_size_bytes,
        )
        if cached is not None:
            return cached

    variant_dir = _cache_path(
        root,
        metadata.package_name,
        metadata.variant,
    )
    variant_dir.mkdir(parents=True, exist_ok=True)

    # 临时文件与正式缓存放在同一个文件系统，便于原子替换。
    # 退出上下文时，无论成功、失败或取消，都会清理临时目录。
    with tempfile.TemporaryDirectory(
        prefix=".download-",
        dir=variant_dir,
    ) as temporary:
        staging = Path(temporary)
        temporary_apk = staging / "download.part"

        # 客户端已经处理实际大小、SHA256 比对和下载失败清理。
        sha256, size_bytes = await client.download_to(
            metadata,
            temporary_apk,
        )
        _validate_apk(temporary_apk)

        final_apk = _cache_path(
            root,
            metadata.package_name,
            metadata.variant,
            sha256,
            "app.apk",
        )
        record_path = _cache_path(
            root,
            metadata.package_name,
            metadata.variant,
            sha256,
            "artifact.json",
        )

        artifact = ApkArtifact(
            package_name=metadata.package_name,
            repository_path=metadata.repository_path,
            variant=metadata.variant,
            local_path=str(final_apk),
            sha256=sha256,
            size_bytes=size_bytes,
            checksum_verified=metadata.sha256 is not None,
            cache_hit=False,
            resolved_at=metadata.resolved_at,
            downloaded_at=datetime.now(timezone.utc),
            coverage=metadata.coverage,
        )

        # 先在临时目录生成完整记录，不把下载地址写入缓存记录。
        temporary_record = staging / "artifact.json"
        temporary_record.write_text(
            artifact.model_dump_json(indent=2),
            encoding="utf-8",
        )

        final_apk.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temporary_apk, final_apk)
        os.replace(temporary_record, record_path)

        return artifact


async def _read_cache(
    root: Path,
    metadata: ArtifactMetadata,
    *,
    max_size_bytes: int,
) -> ApkArtifact | None:
    """缓存记录与实际文件均有效时，才返回缓存结果。"""

    if metadata.sha256 is None:
        return None

    apk_path = _cache_path(
        root,
        metadata.package_name,
        metadata.variant,
        metadata.sha256,
        "app.apk",
    )
    record_path = _cache_path(
        root,
        metadata.package_name,
        metadata.variant,
        metadata.sha256,
        "artifact.json",
    )

    try:
        with record_path.open("rb") as stream:
            record = stream.read(MAX_CACHE_RECORD_BYTES + 1)
        if len(record) > MAX_CACHE_RECORD_BYTES:
            return None

        previous = ApkArtifact.model_validate_json(record)

        if (
            previous.package_name != metadata.package_name
            or previous.variant != metadata.variant
            or previous.sha256 != metadata.sha256
        ):
            return None

        digest = hashlib.sha256()
        size_bytes = 0

        with apk_path.open("rb") as stream:
            while chunk := stream.read(CHUNK_SIZE):
                size_bytes += len(chunk)
                if size_bytes > max_size_bytes:
                    return None
                digest.update(chunk)

                # 大文件校验过程中允许其他任务运行，并响应取消。
                await asyncio.sleep(0)

        if size_bytes == 0 or size_bytes != previous.size_bytes:
            return None
        if (
            metadata.size_bytes is not None
            and size_bytes != metadata.size_bytes
        ):
            return None
        if digest.hexdigest() != metadata.sha256:
            return None

        _validate_apk(apk_path)

    except (FileNotFoundError, ValidationError):
        # 文件或记录缺失、记录损坏，都作为缓存未命中。
        return None
    except APKToolError as error:
        if error.code == ApkErrorCode.INVALID_APK:
            return None
        raise

    # 路径和当前仓库信息重新构造，只沿用原下载时间。
    return ApkArtifact(
        package_name=metadata.package_name,
        repository_path=metadata.repository_path,
        variant=metadata.variant,
        local_path=str(apk_path),
        sha256=metadata.sha256,
        size_bytes=size_bytes,
        checksum_verified=True,
        cache_hit=True,
        resolved_at=metadata.resolved_at,
        downloaded_at=previous.downloaded_at,
        coverage=metadata.coverage,
    )


def _validate_apk(path: Path) -> None:
    """确认文件可作为 ZIP 打开，且根目录存在非空 Manifest。"""

    try:
        with zipfile.ZipFile(path) as archive:
            manifest = archive.getinfo("AndroidManifest.xml")
            if manifest.is_dir() or manifest.file_size == 0:
                raise APKToolError(
                    ApkErrorCode.INVALID_APK,
                    "APK 中的 AndroidManifest.xml 无效",
                )
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError):
        raise APKToolError(
            ApkErrorCode.INVALID_APK,
            "文件不是可读取的 APK，或缺少 AndroidManifest.xml",
        ) from None


def _cache_path(root: Path, *parts: str) -> Path:
    """生成绝对缓存路径，确保读写位置位于工作目录内。"""

    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise APKToolError(
            ApkErrorCode.LOCAL_IO_ERROR,
            "APK 缓存路径超出工作目录",
        )
    return path
