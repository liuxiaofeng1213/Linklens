"""工具和外部服务集成共用的业务异常。"""

from app.applications.linklens.schemas.apk import ApkErrorCode


class ToolError(RuntimeError):
    """工具业务异常基类，供上层统一捕获。"""


class APKToolError(ToolError):
    """APK 业务异常，携带错误码、说明和可重试标记。

    message 应由业务代码明确构造，
    不直接包含原始响应、凭据或带签名的下载链接。
    """

    def __init__(
        self,
        code: ApkErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
