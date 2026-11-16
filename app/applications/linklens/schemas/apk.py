"""APK 下载工具的数据定义。

本模块不发起网络请求、不读写文件、不加载配置。
"""

from datetime import datetime
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# 包名用于仓库查询和本地目录构造，因此限制格式，拒绝路径字符。
PackageName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$",
        max_length=255,
    ),
]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Variant = Literal["zygote64_32", "zygote32"]
# single_apk 只表示本次目录中选出了单个 APK，不证明安装包完整性。
Coverage = Literal["single_apk", "base_only"]


class ApkDownloadRequest(BaseModel):
    """下载输入，由工具入口校验。"""
    # 是行为开关，相当于一个强制参数，如果为 True，则下载工具会强制下载 APK，即使本地已经存在。
    model_config = ConfigDict(extra="forbid", strict=True)

    package_name: PackageName
    force_download: bool = False


class ApkErrorCode(str, Enum):
    """稳定错误码，调用方据此区分失败原因。"""

    INVALID_ARGUMENT = "INVALID_ARGUMENT"       # 入参不合法
    ARTIFACT_NOT_FOUND = "ARTIFACT_NOT_FOUND"   # 文件不存在
    AMBIGUOUS_ARTIFACT = "AMBIGUOUS_ARTIFACT"   # 找到多个候选
    INVALID_METADATA = "INVALID_METADATA"       # 元数据不合法
    AUTH_FAILED = "AUTH_FAILED"                 # 认证失败
    NETWORK_ERROR = "NETWORK_ERROR"             # 网络错误
    TIMEOUT = "TIMEOUT"                         # 超时
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"         # 下载失败
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"     # 文件校验不对
    SIZE_MISMATCH = "SIZE_MISMATCH"             # 大小不匹配
    FILE_TOO_LARGE = "FILE_TOO_LARGE"           # 文件太大
    INVALID_APK = "INVALID_APK"                 # APK 不合法
    LOCAL_IO_ERROR = "LOCAL_IO_ERROR"           # 本地 IO 错误
    BUSY = "BUSY"                               # 资源挤占
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE" # 服务不可用
    INTERNAL_ERROR = "INTERNAL_ERROR"           # 内部错误


class ApkDownloadError(BaseModel):
    """面向调用方的错误，不携带凭据和原始 HTTP 响应。"""

    code: ApkErrorCode
    message: str
    retryable: bool = False


class ArtifactMetadata(BaseModel):
    """仓库查询结果，供下载代码内部使用。

    这里的摘要和大小来自仓库，不代表本地文件已经校验。
    """

    model_config = ConfigDict(frozen=True)

    package_name: PackageName
    repository_path: str
    variant: Variant
    # 下载链接可能包含签名参数，默认序列化和 repr 都不输出。
    download_uri: str = Field(exclude=True, repr=False)
    # 仓库可能不提供这些字段，缺失时明确使用 None。
    sha256: Sha256 | None = None
    size_bytes: int | None = Field(default=None, gt=0)
    coverage: Coverage
    resolved_at: datetime


class ApkArtifact(BaseModel):
    """下载完成或缓存校验通过后，返回的本地文件信息。"""

    model_config = ConfigDict(frozen=True)

    package_name: PackageName
    repository_path: str
    variant: Variant
    # 由下载层生成绝对路径，并检查它位于配置的工作目录内。
    local_path: str
    # 这两个字段来自实际文件，成功结果必须包含。
    sha256: Sha256
    size_bytes: int = Field(gt=0)
    # True 表示本地摘要已与仓库提供的摘要比对通过。
    checksum_verified: bool
    cache_hit: bool
    # 本次查询仓库的时间，与文件最初下载的时间分别记录。
    resolved_at: datetime
    downloaded_at: datetime
    coverage: Coverage


class ApkDownloadResult(BaseModel):
    """下载工具统一返回结构。"""

    status: Literal["success", "error"]
    artifact: ApkArtifact | None = None
    warnings: list[str] = Field(default_factory=list)
    error: ApkDownloadError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "ApkDownloadResult":
        """禁止出现成功无文件、失败无原因等矛盾结果。"""

        if self.status == "success":
            if self.artifact is None or self.error is not None:
                raise ValueError("成功结果必须包含 artifact，且不能包含 error")
        else:
            if self.error is None or self.artifact is not None:
                raise ValueError("失败结果必须包含 error，且不能包含 artifact")
        return self

    @classmethod
    def failure(
        cls,
        code: ApkErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "ApkDownloadResult":
        """统一构造失败结果，供后续各类错误处理复用。"""

        return cls(
            status="error",
            error=ApkDownloadError(
                code=code,
                message=message,
                retryable=retryable,
            ),
        )
