"""
    模型描述:用哪个大模型、怎么连上它(纯数据,不含密钥)
"""

from dataclasses import dataclass
from typing import Any, Literal, Callable


@dataclass(kw_only=True)
class Model:
    # 模型名字,例如 "gpt-4o"
    id: str
    # 请求地址
    base_url: str
    # 模型提供商/协议类型,决定使用哪种 provider
    api: Literal["openai", "anthropic"]
    # 是否支持推理;不支持时不要发送 reasoning_effort
    reasoning: bool = False


# 单次调用模型的参数(区别于 Model:这里是"这一次怎么调",不是"模型是什么")
@dataclass(kw_only=True)
class CallOptions:
    # 密钥不放进 Model,调用时传入
    get_api_key: Callable[[], str]
    thinking_level: Literal["none", "low", "medium", "high"] = "medium"
    # 要求回答是符合这个 JSON Schema 的 JSON;None 表示普通文本
    output_schema: dict[str, Any] | None = None
