import json

import httpx
import pytest

from app.applications.linklens.services.title_service import (
    MAX_GENERATED_TITLE_LENGTH,
    MAX_TITLE_INPUT_LENGTH,
    MAX_TITLE_OUTPUT_TOKENS,
    ConversationTitleService,
    TitleGenerationError,
)


def _response_payload(output_text: str) -> dict[str, object]:
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": output_text,
                    }
                ],
            }
        ],
    }


def test_generate_uses_structured_output_and_returns_title() -> None:
    received_payload: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        received_payload.update(json.loads(request.content))
        return httpx.Response(
            200,
            json=_response_payload(
                json.dumps(
                    {"title": "Android APK Deeplink 能力分析"},
                    ensure_ascii=False,
                )
            ),
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = ConversationTitleService(
            model="openai/gpt-5.6-luna",
            base_url="https://gateway.test/v1/",
            api_key="test-key",
            http_client=http_client,
        )
        title = service.generate("帮我分析 APK 的 Deeplink 能力")

    assert title == "Android APK Deeplink 能力分析"
    assert received_payload["model"] == "openai/gpt-5.6-luna"
    assert received_payload["reasoning"] == {"effort": "low"}
    assert received_payload["max_output_tokens"] == MAX_TITLE_OUTPUT_TOKENS
    assert received_payload["store"] is False

    text_config = received_payload["text"]
    assert isinstance(text_config, dict)
    output_format = text_config["format"]
    assert output_format["type"] == "json_schema"
    assert output_format["strict"] is True
    assert output_format["schema"]["required"] == ["title"]
    assert output_format["schema"]["additionalProperties"] is False


def test_generate_truncates_input_and_normalizes_title() -> None:
    received_user_message = ""

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal received_user_message
        payload = json.loads(request.content)
        received_user_message = payload["input"][1]["content"]
        long_title = f"  “{'标题 ' * 40}”  "
        return httpx.Response(
            200,
            json=_response_payload(json.dumps({"title": long_title})),
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = ConversationTitleService(
            model="test-model",
            base_url="https://gateway.test/v1",
            api_key="test-key",
            http_client=http_client,
        )
        title = service.generate("消息" * (MAX_TITLE_INPUT_LENGTH + 10))

    assert len(received_user_message) == MAX_TITLE_INPUT_LENGTH
    assert len(title) <= MAX_GENERATED_TITLE_LENGTH
    assert not title.startswith("“")
    assert not title.endswith("”")
    assert "  " not in title


def test_generate_rejects_http_error() -> None:
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"code": "unavailable"}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = ConversationTitleService(
            model="test-model",
            base_url="https://gateway.test/v1",
            api_key="test-key",
            http_client=http_client,
        )
        with pytest.raises(TitleGenerationError, match="请求失败"):
            service.generate("测试消息")


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "incomplete", "output": []},
        {"status": "completed", "output": []},
        _response_payload(json.dumps({"title": "   "})),
        _response_payload(json.dumps({"wrong_field": "标题"})),
    ],
)
def test_generate_rejects_invalid_response(
    payload: dict[str, object],
) -> None:
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = ConversationTitleService(
            model="test-model",
            base_url="https://gateway.test/v1",
            api_key="test-key",
            http_client=http_client,
        )
        with pytest.raises(TitleGenerationError):
            service.generate("测试消息")
