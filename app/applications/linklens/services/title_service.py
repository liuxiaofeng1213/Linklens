import json

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.applications.linklens.infra.config import settings


TITLE_REQUEST_TIMEOUT_SECONDS = 60.0
MAX_TITLE_INPUT_LENGTH = 2_000
MAX_GENERATED_TITLE_LENGTH = 60
MAX_TITLE_OUTPUT_TOKENS = 256


class TitleGenerationError(RuntimeError):
    """标题模型请求失败，或者没有返回可用的结构化标题。"""


class _GeneratedTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str


class ConversationTitleService:
    """通过无状态 Responses API 为首条用户消息生成简短标题。"""

    def __init__(
        self,
        *,
        model: str = settings.title_model,
        base_url: str = settings.codex_base_url,
        api_key: str = settings.codex_api_key,
        timeout_seconds: float = TITLE_REQUEST_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        normalized_model = model.strip()
        normalized_base_url = base_url.rstrip("/")
        if not normalized_model:
            raise ValueError("model 不能为空")
        if not normalized_base_url:
            raise ValueError("base_url 不能为空")
        if not api_key:
            raise ValueError("api_key 不能为空")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于 0")

        self.model = normalized_model
        self.responses_url = f"{normalized_base_url}/responses"
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.http_client = http_client

    def generate(self, message: str) -> str:
        """根据首条用户消息生成并校验会话标题。"""

        normalized_message = message.strip()
        if not normalized_message:
            raise ValueError("message 不能为空")

        payload = {
            "model": self.model,
            "input": [
                {
                    "role": "developer",
                    "content": (
                        "根据用户的首条消息生成简短的会话标题。"
                        "标题应准确概括用户意图，并使用与用户消息"
                        "相同的语言。不要添加‘标题：’等前缀，"
                        "不要输出解释。"
                    ),
                },
                {
                    "role": "user",
                    "content": normalized_message[:MAX_TITLE_INPUT_LENGTH],
                },
            ],
            "reasoning": {"effort": "low"},
            "max_output_tokens": MAX_TITLE_OUTPUT_TOKENS,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "conversation_title",
                    "strict": True,
                    "schema": _GeneratedTitle.model_json_schema(),
                }
            },
        }

        try:
            response = self._post(payload)
            response.raise_for_status()
            response_payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise TitleGenerationError("标题模型请求失败") from error

        if response_payload.get("status") != "completed":
            raise TitleGenerationError(
                _incomplete_response_message(response_payload)
            )

        output_text = _extract_output_text(response_payload)
        try:
            generated = _GeneratedTitle.model_validate_json(output_text)
        except ValidationError as error:
            raise TitleGenerationError("标题模型返回结构不合法") from error

        return _normalize_generated_title(generated.title)

    def _post(self, payload: dict[str, object]) -> httpx.Response:
        request_arguments = {
            "headers": {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            "content": json.dumps(
                payload,
                ensure_ascii=True,
            ).encode("ascii"),
            "timeout": self.timeout_seconds,
        }
        if self.http_client is not None:
            return self.http_client.post(
                self.responses_url,
                **request_arguments,
            )
        return httpx.post(
            self.responses_url,
            **request_arguments,
        )


def _incomplete_response_message(response_payload: dict[str, object]) -> str:
    status = response_payload.get("status")
    incomplete_details = response_payload.get("incomplete_details")
    reason = None
    if isinstance(incomplete_details, dict):
        reason = incomplete_details.get("reason")
    if reason:
        return f"标题模型响应未完成: status={status}, reason={reason}"
    return f"标题模型响应未完成: status={status}"


def _extract_output_text(response_payload: dict[str, object]) -> str:
    output = response_payload.get("output")
    if not isinstance(output, list):
        raise TitleGenerationError("标题模型响应缺少 output")

    texts: list[str] = []
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content_items = item.get("content")
        if not isinstance(content_items, list):
            continue
        for content in content_items:
            if not isinstance(content, dict):
                continue
            if content.get("type") != "output_text":
                continue
            text = content.get("text")
            if isinstance(text, str):
                texts.append(text)

    output_text = "".join(texts)
    if not output_text:
        raise TitleGenerationError("标题模型响应缺少 output_text")
    return output_text


def _normalize_generated_title(title: str) -> str:
    normalized_title = " ".join(title.split())
    normalized_title = normalized_title.strip("\"'“”‘’")
    if not normalized_title:
        raise TitleGenerationError("标题模型返回空标题")
    return normalized_title[:MAX_GENERATED_TITLE_LENGTH].rstrip()
