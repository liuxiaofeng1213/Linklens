"""研究任务的数据契约；不访问飞书、数据库或 Agent。"""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.applications.linklens.schemas.competitor_intel import CompetitorIntelEntry
from app.applications.linklens.schemas.deeplink import DeeplinkEntry, PackageName


AnalysisScope = Literal["Deeplink分析", "友商接入情况"]
ResearchRunStatus = Literal[
    "queued", "running", "writing", "completed", "partial", "failed", "interrupted"
]
AnalysisStatus = Literal["completed", "no_findings", "failed"]
EntryT = TypeVar("EntryT")


class ResearchTaskStartRequest(BaseModel):
    """按钮只提交行标识，业务内容由接口重新从飞书读取。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    record_id: str = Field(pattern=r"^rec[A-Za-z0-9]+$", max_length=128)


class ResearchTaskStartResponse(BaseModel):
    """返回本轮执行标识；重复提交可返回已有执行状态。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=128)
    status: ResearchRunStatus


class ResearchTaskSnapshot(BaseModel):
    """本轮输入快照；分析范围保留飞书现有选项名称。"""

    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, frozen=True
    )

    record_id: str = Field(pattern=r"^rec[A-Za-z0-9]+$", max_length=128)
    app_name: str = Field(min_length=1, max_length=255)
    package_name: PackageName
    analysis_scopes: tuple[AnalysisScope, ...] = Field(min_length=1, max_length=2)
    requirements: str = Field(default="", max_length=20_000)

    @model_validator(mode="after")
    def validate_scopes(self) -> "ResearchTaskSnapshot":
        if len(set(self.analysis_scopes)) != len(self.analysis_scopes):
            raise ValueError("分析范围不能重复")
        return self


class ResearchScopeResult(BaseModel, Generic[EntryT]):
    """每个范围独立报告结果；失败时允许保留已取得的条目。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: AnalysisStatus
    summary: str = Field(min_length=1, max_length=4096)
    entries: list[EntryT]
    limitations: list[str]
    error: str | None = Field(max_length=4096)

    @model_validator(mode="after")
    def validate_outcome(self) -> "ResearchScopeResult[EntryT]":
        if self.status == "completed" and not self.entries:
            raise ValueError("完成但没有条目时应明确使用 no_findings")
        if self.status == "no_findings" and self.entries:
            raise ValueError("未发现结果时不能包含条目")
        if self.status == "failed":
            if not self.error:
                raise ValueError("失败结果必须说明错误原因")
        elif self.error is not None:
            raise ValueError("非失败结果的 error 必须为 null")
        return self


class ResearchTaskResult(BaseModel):
    """Agent 的结构化输出，使用已有业务条目模型。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    package_name: PackageName
    summary: str = Field(min_length=1, max_length=4096)
    # 未选择的范围返回 null；选择的范围必须给出明确结论。
    deeplinks: ResearchScopeResult[DeeplinkEntry] | None
    competitor_intel: ResearchScopeResult[CompetitorIntelEntry] | None

    @model_validator(mode="after")
    def validate_has_result(self) -> "ResearchTaskResult":
        if self.deeplinks is None and self.competitor_intel is None:
            raise ValueError("至少需要一个分析范围的结果")
        return self

    def validate_for_task(self, task: ResearchTaskSnapshot) -> "ResearchTaskResult":
        """程序写回前调用，防止遗漏范围或写入其他 App 的结果。"""

        if self.package_name != task.package_name:
            raise ValueError("结果包名与任务输入不一致")
        expected = set(task.analysis_scopes)
        actual: set[str] = set()
        if self.deeplinks is not None:
            actual.add("Deeplink分析")
        if self.competitor_intel is not None:
            actual.add("友商接入情况")
        if actual != expected:
            raise ValueError("结果范围必须与任务选择的分析范围一致")
        return self
