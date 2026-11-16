import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp_types import ToolAnnotations
from pydantic import ValidationError

from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.schemas.apk import (
    ApkDownloadRequest,
)
from app.applications.linklens.schemas.feishu import (
    FeishuBitableRecordsResult,
    FeishuBitableTablesResult,
    FeishuCreateDocResult,
    FeishuDocContentResult,
    FeishuErrorCode,
    FeishuSearchResult,
    FeishuSlidesContentResult,
    FeishuWikiChildrenResult,
)
from app.applications.linklens.tools.archive_apk import obtain_apk


_FEISHU_NOT_CONFIGURED = (
    "飞书未配置：请设置 LINKLENS_FEISHU_APP_ID 与 "
    "LINKLENS_FEISHU_APP_SECRET 后重启服务"
)


@dataclass
class ServiceState:
    """当前服务共享的客户端和包名锁。"""

    feishu: FeishuClient | None
    archive_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def create_server(
    config: APKSettings | None = None,
    feishu_config: FeishuSettings | None = None,
) -> MCPServer:
    settings = config if config is not None else APKSettings()
    feishu_settings = (
        feishu_config if feishu_config is not None else FeishuSettings()
    )

    @asynccontextmanager
    async def lifespan(
        server: MCPServer,
    ) -> AsyncIterator[ServiceState]:
        feishu: FeishuClient | None = None
        if feishu_settings.is_configured:
            feishu = FeishuClient(feishu_settings)
        yield ServiceState(feishu=feishu)

    server = MCPServer(
        name="linklens",
        lifespan=lifespan,
    )

    @server.tool(
        name="download_apk",
        description="从 APK 归档仓库获取安装包；缺失时提交归档任务。",
        structured_output=True,
    )
    async def download_apk(package_name: str, ctx: Context[ServiceState]) -> dict[str, Any]:
        try:
            request = ApkDownloadRequest(package_name=package_name)
            state = ctx.request_context.lifespan_context
            async with state.archive_lock:
                return await asyncio.wait_for(
                    obtain_apk(settings, request.package_name), timeout=settings.total_timeout
                )
        except (ValidationError, asyncio.TimeoutError) as exc:
            return {"status": "error", "message": str(exc) or "获取 APK 超时"}
        except Exception as exc:
            return {"status": "error", "message": f"获取 APK 失败: {type(exc).__name__}: {exc}"}

    @server.tool(
        name="search_feishu_docs",
        description=(
            "在公司飞书云文档/知识库中按关键词搜索。"
            "适合查找文档标题或正文相关材料；"
            "若已知 Wiki 节点要浏览目录，请改用 list_feishu_wiki_children；"
            "需要正文时再调用 fetch_feishu_doc。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def search_feishu_docs(
        query: str,
        ctx: Context[ServiceState],
        page_size: int = 20,
        page_token: str | None = None,
        only_title: bool = False,
    ) -> FeishuSearchResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuSearchResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
                query=query,
            )
        return await feishu.search_docs(
            query,
            page_size=page_size,
            page_token=page_token,
            only_title=only_title,
        )

    @server.tool(
        name="list_feishu_wiki_children",
        description=(
            "列出飞书 Wiki 节点下的子文档/子目录。"
            "入参可为 wiki 链接或 node_token；"
            "用于浏览部门知识库目录树，而不是全文搜索。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def list_feishu_wiki_children(
        node_token_or_url: str,
        ctx: Context[ServiceState],
        page_size: int = 50,
        page_token: str | None = None,
    ) -> FeishuWikiChildrenResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuWikiChildrenResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        return await feishu.list_wiki_children(
            node_token_or_url,
            page_size=page_size,
            page_token=page_token,
        )

    @server.tool(
        name="fetch_feishu_doc",
        description=(
            "读取飞书 Wiki/云文档的纯文本正文。"
            "入参可为 wiki/docx 链接或 token；"
            "目前支持 docx/doc；多维表格请用 list_feishu_bitable_records；"
            "幻灯片请用 fetch_feishu_slides。"
            "长文可能截断，结果中 truncated=true 时表示已截断。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def fetch_feishu_doc(
        token_or_url: str,
        ctx: Context[ServiceState],
        max_chars: int | None = None,
    ) -> FeishuDocContentResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuDocContentResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        return await feishu.fetch_doc(
            token_or_url,
            max_chars=max_chars,
        )

    @server.tool(
        name="fetch_feishu_slides",
        description=(
            "读取飞书幻灯片（PPT）的按页纯文本。"
            "入参可为 /slides/ 链接、Wiki 中的幻灯片链接或 token。"
            "勿用 fetch_feishu_doc 读幻灯片。"
            "以图片/图形为主的页面可能无文字；"
            "过长时 truncated=true，可调整 max_chars。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def fetch_feishu_slides(
        token_or_url: str,
        ctx: Context[ServiceState],
        max_chars: int | None = None,
    ) -> FeishuSlidesContentResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuSlidesContentResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        return await feishu.fetch_slides(
            token_or_url,
            max_chars=max_chars,
        )

    @server.tool(
        name="list_feishu_bitable_tables",
        description=(
            "列出飞书多维表格（bitable）内的数据表及 table_id。"
            "入参可为 wiki/base 链接或 token。"
            "不知道 table_id 时先调用本工具，再对目标表调用 "
            "list_feishu_bitable_records 读取行记录。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def list_feishu_bitable_tables(
        token_or_url: str,
        ctx: Context[ServiceState],
    ) -> FeishuBitableTablesResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuBitableTablesResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        return await feishu.list_bitable_tables(token_or_url)

    @server.tool(
        name="list_feishu_bitable_records",
        description=(
            "读取飞书多维表格（bitable）指定数据表的行记录。"
            "入参可为 wiki/base 链接或 token，以及 table_id（tbl...）；"
            "若链接带 ?table=tbl... 可省略 table_id。"
            "未知 table_id 时先用 list_feishu_bitable_tables。"
            "勿用 fetch_feishu_doc 读多维表格。"
            "返回字段已脱敏（不含邮箱/open_id）；"
            "记录过多时 truncated=true，可提高 max_records（上限 2000）。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def list_feishu_bitable_records(
        token_or_url: str,
        ctx: Context[ServiceState],
        table_id: str | None = None,
        max_records: int | None = None,
    ) -> FeishuBitableRecordsResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuBitableRecordsResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        return await feishu.fetch_bitable_records(
            token_or_url,
            table_id=table_id,
            max_records=max_records,
        )

    @server.tool(
        name="create_feishu_cooperation_report",
        description=(
            "将已完成的合作情报 Markdown 终稿写入飞书，在配置的合作情报 Wiki 节点下新建云文档。"
            "完整合作情报交付的固定收尾步骤：报告正文写好后直接调用本工具，"
            "不要用 exec/脚本包装，也不要在局部问答或未完成终稿时调用。"
            "content 必须是 Markdown 文本（支持标题、列表、表格、代码块、引用、待办等），"
            "由服务端调用飞书官方转换接口生成对应块并写入。"
            "当前不支持在 Markdown 中插入图片、附件或其他媒体，"
            "出现 `![]()` 图片语法或文件块会直接返回 UNSUPPORTED_TYPE 错误。"
            "每次调用都会新建文档；不要对同一份报告重复调用。"
            "成功时返回新文档的 Wiki 链接。"
        ),
        structured_output=True,
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            open_world_hint=True,
        ),
    )
    async def create_feishu_cooperation_report(
        title: str,
        content: str,
        ctx: Context[ServiceState],
    ) -> FeishuCreateDocResult:
        feishu = ctx.request_context.lifespan_context.feishu
        if feishu is None:
            return FeishuCreateDocResult.failure(
                FeishuErrorCode.NOT_CONFIGURED,
                _FEISHU_NOT_CONFIGURED,
            )
        try:
            created = await feishu.create_wiki_doc_from_text(
                parent_node_token=(
                    feishu_settings.cooperation_report_parent_node_token
                ),
                title=title,
                content=content,
            )
        except FeishuClientError as exc:
            return FeishuCreateDocResult.failure(
                exc.code,
                exc.message,
                retryable=exc.retryable,
            )
        return FeishuCreateDocResult(status="success", **created)

    return server


def main() -> None:
    settings = APKSettings()
    feishu_settings = FeishuSettings()
    server = create_server(settings, feishu_settings)

    # 单进程运行，使所有调用共享客户端和包名锁。
    server.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
    )


if __name__ == "__main__":
    main()
