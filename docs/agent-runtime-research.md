# Linklens Agent Runtime 现状调研

调研日期：2026-10-22。范围：当前工作区静态源码、现有测试源码、本地已安装 SDK 源码和依赖元数据；未运行 Agent、测试或业务工具调用，未进行飞书写回，未验证生产运行状态。

仓库根目录：`E:\Linklens\linklens`。Git HEAD：`ff42fdb7cdc2c2d2fc707c764369cea1ec785f69`。工作区存在未提交修改，包括 Agent、Worker、MCP、代理和部署配置；本文描述**当前文件内容**，不等同于 HEAD 或已部署版本。本文是唯一新增文件。

文内项目路径均相对仓库根目录；本地 SDK 的 `openai_codex/` 路径均位于 `.venv/Lib/site-packages/` 下。函数名、类型名是查证入口。标为“建议”的内容尚未实现；标为“待确认”的内容不能由本次静态阅读证明。

## 1. 结论与责任边界

当前 Linklens 是“业务编排层 + Codex Agent 执行层 + 独立 MCP 服务”。它还没有自己的“模型响应 → 工具分发 → 工具结果回填 → 再次请求模型”循环。普通聊天和研究任务共用 `execute_codex()`，但使用不同提示词、运行目录、状态与交付方式。[源码：`app/applications/linklens/agents/codex_agent.py::execute_codex`；`app/applications/linklens/services/chat_service.py::ChatService.send_message`；`app/applications/linklens/workers/research_tasks.py::ResearchWorker.process_once`]

| 责任 | 当前承担者 | 源码依据 |
| --- | --- | --- |
| 用户鉴权、会话所有权、标题和业务会话 ID | Linklens API、数据库和 Service | `app/applications/linklens/api/dependencies.py::get_current_user`；`app/applications/linklens/services/conversation_service.py::ConversationService` |
| Thread/Turn 创建、恢复、上下文历史、模型与工具循环 | Codex 本地运行时，通过 Python SDK 操作 | `app/applications/linklens/agents/codex_agent.py::execute_codex/read_codex_thread`；本地 SDK `openai_codex/api.py::Thread.turn/Thread.read` |
| 模型推理 | 配置的模型上游；Codex 负责发起 Agent 推理请求 | `app/applications/linklens/agents/codex_agent.py::build_codex` 的 Responses provider 配置 |
| MCP 发现、选择后的调用及结果回填 | Codex 侧 MCP 客户端/Agent 执行层；Linklens 未实现这段客户端调度循环 | `app/applications/linklens/agents/tool_profile.py::build_linklens_tool_profile`；`app/applications/linklens/agents/codex_agent.py::_mcp_config_overrides/execute_codex` |
| APK、飞书等业务工具的实际执行 | 独立 Linklens MCP 服务及底层业务客户端 | `app/applications/linklens/tools/mcp_server.py::create_server`；`app/applications/linklens/tools/apk_tools.py::download_apk`；`app/applications/linklens/integrations/feishu_client.py::FeishuClient` |
| shell、文件操作、公开搜索等运行时能力 | 由 Codex 提供执行入口；本项目没有对应的完整本地工具注册器 | `app/applications/linklens/services/chat_service.py::_ACTIVITY_KINDS/_build_item_activity_event`；项目 `.agents/skills/apk-static-analysis/SKILL.md` |
| 用户可见 SSE、消息分类、活动文案 | Linklens 负责把 SDK 事件转换为前端契约 | `app/applications/linklens/services/chat_service.py::ChatService.send_message.handle_codex_event`；`app/applications/linklens/api/routes/conversations.py::_encode_sse` |
| 研究任务排队、领取、心跳、校验、去重、写回和恢复 | Linklens Worker、任务 Service、结果 Service | `app/applications/linklens/workers/research_tasks.py::ResearchWorker`；`app/applications/linklens/services/research_tasks/task_service.py::ResearchTaskService`；`app/applications/linklens/services/research_tasks/result_service.py::ResearchResultService` |

替换可行，但“替换模型 HTTP 请求”不足以替换 Runtime。至少还要承接工具循环、会话历史、事件、取消和运行权限。业务工具与确定性写回可以保留；聊天历史和 SDK 原始事件是最明显的跨层依赖。[依据：上述调用点，以及 `app/applications/linklens/services/chat_service.py::_build_visible_messages`、`app/applications/linklens/agents/codex_agent.py::TurnControl`]

## 2. 当前架构图

```mermaid
flowchart TD
    UI["AssistantPage / 前端会话状态"] -->|"POST messages/stream"| API["FastAPI conversations.stream_message"]
    API -->|"守护线程 + Queue"| CHAT["ChatService.send_message"]
    CHAT --> CONV["ConversationService / SQLite 会话映射"]
    CHAT --> EXEC["execute_codex / build_codex"]
    CHAT --> TITLE["ConversationTitleService / 独立 Responses 请求"]

    FEISHU["飞书记录变更；按钮行为待外部确认"] --> EVENTS["FeishuTaskEvents.on_event"]
    EVENTS --> INTAKE["ResearchTaskIntake / 通知持久化与补查"]
    INTAKE --> TASKS["ResearchTaskService / SQLite 任务队列"]
    TASKS --> WORKER["ResearchWorker.process_once"]
    WORKER -->|"asyncio.to_thread"| EXEC

    EXEC --> SDK["openai_codex Python SDK"]
    SDK -->|"stdio JSON-RPC"| CODEX["本地 codex app-server / Thread / Turn / Agent Loop"]
    CODEX -->|"可选"| PROXY["本机 Responses 兼容代理"]
    PROXY --> LLM["配置的模型上游 / Responses API"]
    CODEX -->|"未配置代理时直连"| LLM
    TITLE --> LLM
    CODEX --> MCP["Linklens MCP / streamable-http"]
    MCP --> APK["APKPlatformClient / APK 缓存与校验"]
    MCP --> FC["FeishuClient / 飞书读取与报告创建"]
    CODEX --> LOCAL["Codex 本地执行能力 / shell / 文件；具体清单待确认"]
    LOCAL --> SKILL["项目 Skill 文档与 decompile_apk.py / JADX"]

    CODEX -->|"TurnHandle.stream 通知"| CHAT
    CHAT -->|"ChatStreamEvent"| API
    API -->|"SSE"| UI
    CODEX -->|"最终响应，经 SDK 收集"| EXEC
    EXEC -->|"结构化输出字符串"| WORKER
    WORKER --> VALIDATE["parse_agent_result / Pydantic 业务校验"]
    VALIDATE --> RESULTS["ResearchResultService.publish"]
    RESULTS --> BITABLE["飞书结果表及任务状态"]
    RESULTS --> TASKS

    UI -->|"POST cancel"| CANCEL["ChatService.stop_active_turn / TurnControl"]
    CANCEL -->|"TurnHandle.interrupt"| CODEX
```

图中 API、Worker、MCP 为独立服务进程；Codex 由每次执行启动。部署配置让 Worker、MCP 共享 API 网络命名空间以访问回环 MCP 和模型代理，并挂载相同数据目录。图不代表本次已经验证服务连通。[源码：`app/applications/linklens/main.py::lifespan`；`app/applications/linklens/tools/mcp_server.py::main`；`app/applications/linklens/workers/research_tasks.py::_main`；`deploy/compose.yaml::services/x-runtime`]

## 3. 核心执行调用链

### 3.1 普通聊天

1. `frontend/src/pages/AssistantPage.tsx::sendPrompt` 检查输入；无会话时调用 `createConversation()`，先写入前端乐观消息，再调用 `streamMessage()`。实际发送的是文字 `next`。前端虽有图片预览状态，后端 `SendMessageRequest` 仅含 `message`；不能据此认定图片已接入 Agent。
2. `frontend/src/api/conversations.ts::streamMessage` 使用 Fetch 流式读取 `POST /api/conversations/{id}/messages/stream`，经 `parseSseChunk()` 解析事件。请求鉴权由 `frontend/src/api/client.ts` 和后端 `app/applications/linklens/api/dependencies.py::get_current_user` 配合。
3. `app/applications/linklens/api/routes/conversations.py::stream_message` 检查会话归属，创建 `Queue` 和守护 `Thread`；线程内 `run_chat()` 调用共享 `ChatService.send_message()`，生成器 `event_stream()` 消费队列并输出 SSE。API 路径的 `/api` 前缀来自 `app/applications/linklens/api/router.py::api_router`。
4. `app/applications/linklens/services/chat_service.py::ChatService.send_message` 获取同会话锁、注册活动 `TurnControl`、更新最近使用时间，并由 `_build_context()` 生成目录。首次消息先写临时标题，再经 `_start_title_generation()` 异步生成正式标题。
5. `ChatService.send_message` 调用可注入 `executor`，默认 `app/applications/linklens/agents/codex_agent.py::execute_codex`；传入文本、运行上下文、普通聊天提示词、已有 `codex_thread_id`、工具配置、事件回调和取消控制。聊天 `output_schema=None`。
6. `execute_codex()` 通过 `build_codex()` 创建客户端；无 Thread ID 时 `codex.thread_start()`，有 ID 时 `codex.thread_resume()`。随后执行 `thread.turn(prompt, output_schema=...)`、`handle.stream()`，将流经 `_tap()` 同时交给业务回调和 SDK `_collect_turn_result()`。
7. `ChatService.send_message.handle_codex_event` 在 `turn/started` 时将 Thread ID 绑定业务会话，转换文本、推理摘要和工具活动事件。正文来自流中的消息事件；SSE `completed` 只标识完成，不携带最终正文。内部同步返回值 `ChatResponse.content` 使用 `result.final_response`，但路由 `run_chat()` 不把这个返回对象再发送一遍。
8. `execute_codex()` 在上下文退出时关闭 Codex；成功返回 `CodexExecutionResult(final_response, thread_id, turn_id)`。`ChatService` 输出 `completed`；中断输出 `cancelled`；异常输出 `error` 后重新抛出，路由按终态标志避免重复报错。

以上调用细节的主入口：`app/applications/linklens/api/routes/conversations.py::stream_message`、`app/applications/linklens/services/chat_service.py::ChatService.send_message`、`app/applications/linklens/agents/codex_agent.py::execute_codex`。

### 3.2 飞书研究任务

1. `app/applications/linklens/workers/research_tasks.py::_main` 根据 `ResearchTaskSettings.event_intake_enabled` 选择是否启用飞书长连接和接收循环；该开关源码默认 `False`。实际环境是否开启、按钮如何把记录置为“待提交”，均**待确认**。
2. `app/applications/linklens/integrations/feishu_task_events.py::FeishuTaskEvents.on_event` 过滤 Base/表标识，只接收新增或编辑行，调用 `ResearchTaskIntake.notify()` 持久化行通知，不直接运行 Agent。
3. `app/applications/linklens/services/research_tasks/intake_service.py::ResearchTaskIntake.run/reconcile/_check` 定期补查“待提交”行；重新读记录、校验提交状态并调用 `ResearchTaskService.submit()`，随后更新“已受理”或“提交失败”并读回确认。
4. `app/applications/linklens/services/research_tasks/task_service.py::ResearchTaskService.submit/_enqueue` 读取飞书输入、生成不可变快照及哈希，入本地 SQLite 队列。事务和活动记录唯一索引防止同一行产生多个活动执行。当前 `app/applications/linklens/api/router.py` 没有研究任务提交 HTTP 路由，不能把接收链路画成前端直接调用任务 API。
5. `ResearchWorker.run()` 先由 `check_mcp()` 使用标准 MCP `ClientSession.initialize()` 检查依赖，再 `process_once()` 回收过期租约、领取任务并启动心跳。单个 Worker 实例一次处理一个任务；不是项目自己的并行 Agent 调度器。
6. 分析阶段 `ResearchWorker.process_once()` 组装任务 JSON、Skill 路径和公共 APK 产物目录；加载 `research_task_prompt.md`，附加 `agent_output_schema()`；通过 `asyncio.to_thread(self.executor, ...)` 调用同步执行器。未传入旧 `thread_id`，新分析创建新 Codex Thread。`on_event()` 读取 `turn/started` 并保存 Agent Thread/Turn ID。
7. `parse_agent_result()` 先 `json.loads()`，再检查新结果的 confidence 枚举，最后调用 `ResearchTaskResult.model_validate(...).validate_for_task(task)`。只在校验通过后保存结果并转到 `writeback`。
8. `ResearchResultService.publish()` 做确定性字段映射、去重、写回和读回核验；`process_once()` 再推进 `finalize → finished` 并同步任务状态。写回由程序完成，不由 Agent 自由操作结果表。

主链：`FeishuTaskEvents.on_event → ResearchTaskIntake._check → ResearchTaskService.submit/_enqueue → ResearchWorker.run/process_once → execute_codex → parse_agent_result → ResearchResultService.publish`。

### 3.3 SDK 初始化与模型请求

`app/applications/linklens/agents/codex_agent.py::build_codex` 设置 `CodexConfig.cwd/env/config_overrides`：

- 环境：模型 Token 对应变量、`CODEX_HOME`、`LINKLENS_JADX_EXECUTABLE`。没有把 Token 拼进 TOML override。
- Provider：`settings.codex_model_provider`，`wire_api="responses"`，`requires_openai_auth=false`，自定义 User-Agent。
- 模型地址：优先 `codex_proxy_base_url`，否则 `codex_base_url`。
- 工具：逐个 `MCPServerConfig` 转为 `mcp_servers.<name>.url/tool_timeout_sec/required`。

`execute_codex()` 新建 Thread 时设置模型、reasoning effort/summary、`ephemeral=False`、`Sandbox.full_access` 和 `ApprovalMode.deny_all`；恢复 Thread 时只显式设置批准模式、cwd、sandbox 和可选 developer instructions，没有同样传入模型/推理参数。旧 Thread 在模型配置变更后的行为应单独核对，不能假设新配置全部覆盖旧 Thread。[源码：`app/applications/linklens/agents/codex_agent.py::execute_codex`]

本地已安装 SDK `openai_codex/api.py::Codex.__init__` 会启动并初始化 `CodexClient`；`openai_codex/client.py::CodexClient.start` 启动 `codex app-server --listen stdio://` 子进程，用 stdin/stdout 传输 JSON-RPC。Python 包是控制接口，Agent Loop 在 Codex 运行时，不能称为“Linklens Python 内部已经实现循环”。本次未审阅 Codex 原生运行时内部源码，其具体重试、压缩和工具调度算法**待确认**。

### 3.4 独立标题请求与模型代理

- 标题已脱离 Codex SDK：`app/applications/linklens/services/title_service.py::ConversationTitleService.generate/_post` 使用 `httpx` 直接请求上游 `/responses`，无状态、`store=False`、JSON Schema 输出并本地验证；失败保留临时标题。它仍复用 `settings.codex_*` 的连接配置，不能直接当作完整 Agent Provider。[调用方：`ChatService._start_title_generation`]
- 当前工作区有可选模型代理：`app/applications/linklens/api/routes/codex_proxy.py::responses/proxy_response` 支持 `/internal/codex/v1/responses` 与 `/responses/compact`，入口检查回环来源和 Bearer Token。匹配 `invalid_encrypted_content` 时，可在 HTTP 400 或尚未提交有效输出的 SSE 失败阶段，删除带加密内容的 reasoning 条目后重试一次；不是重跑整段 Agent。[辅助函数：`without_encrypted_reasoning/encrypted_error`]
- `deploy/compose.yaml::x-runtime.environment` 显式配置回环代理地址；本地实际配置、部署是否使用该工作区版本**待确认**。标题请求直接使用上游 `codex_base_url`，不经此代理。[源码：`build_codex`；`ConversationTitleService.__init__`]

## 4. 核心模块与源码对应关系

| 模块 | 文件与主要符号 | 当前职责 | 与替换的关系 |
| --- | --- | --- | --- |
| 服务装配 | `app/applications/linklens/main.py::lifespan`；`app/applications/linklens/api/dependencies.py::get_chat_service` | 创建进程共享 ChatService、业务服务与数据库 | 后续 Adapter 注入位置；目前没有 Runtime 选择器 |
| HTTP 聊天入口 | `app/applications/linklens/api/routes/conversations.py::stream_message/cancel_conversation_turn/list_conversation_messages` | 鉴权、队列、SSE、取消入口和历史读取 | HTTP 契约可保持；类型与错误文案仍含 Codex 语义 |
| 聊天编排与投影 | `app/applications/linklens/services/chat_service.py::ChatService`、`_build_visible_messages` | 提示词、会话绑定、事件转换、历史过滤、锁与活动执行 | 已有 executor/thread_reader 注入；原始 SDK 事件和历史仍强耦合 |
| Codex 桥接 | `app/applications/linklens/agents/codex_agent.py::build_codex/execute_codex/read_codex_thread/TurnControl` | Provider、进程、Thread/Turn、流收集、取消 | 最核心替换边界 |
| 执行数据契约 | `app/applications/linklens/schemas/agent_runtime.py::ExecutionContext/MCPServerConfig/ToolProfile/CodexExecutionResult` | 冻结的 Pydantic 输入输出类型 | 多数结构可复用；名称和 `codex_home` 仍特定于 Codex |
| 会话与用户归属 | `app/applications/linklens/models/conversation.py::Conversation`；`app/applications/linklens/services/conversation_service.py::ConversationService` | 业务会话、Thread 映射、标题与时间 | 逻辑可保留；多 Runtime 并存需要扩展绑定语义 |
| 用户登录 | `app/applications/linklens/services/auth_service.py::AuthService`；`app/applications/linklens/models/user_session.py::UserSession` | 用户登录 Session 和 Token 校验 | 不依赖 Agent SDK |
| 工具连接配置 | `app/applications/linklens/agents/tool_profile.py::build_linklens_tool_profile` | 组装一个必需的回环 MCP endpoint | 可保留配置来源；Codex TOML 转换移入 Adapter |
| MCP 工具服务 | `app/applications/linklens/tools/mcp_server.py::create_server/main/ServiceState` | 注册业务工具，共享客户端与包名锁 | 协议独立，可整体保留 |
| APK 业务实现 | `app/applications/linklens/tools/apk_tools.py::download_apk`；`app/applications/linklens/integrations/apk_platform_client.py::APKPlatformClient` | APK 查询、下载、缓存与校验 | 可独立复用，保留调用方超时与并发责任 |
| 飞书业务实现 | `app/applications/linklens/integrations/feishu_client.py::FeishuClient` | 文档、Wiki、Slides、Bitable 读写及转换 | 可独立复用，仍依赖飞书凭据和权限 |
| Skill 与本地脚本 | `.agents/skills/apk-static-analysis/`；`.agents/skills/cooperation-research/` | 证据规则、参考文档、JADX 脚本 | 内容可保留；发现、加载和命令执行需要 Runtime 承接 |
| 任务接收 | `app/applications/linklens/integrations/feishu_task_events.py::FeishuTaskEvents`；`app/applications/linklens/services/research_tasks/intake_service.py::ResearchTaskIntake` | 长连接事件、通知持久化、补查与入队 | 不直接依赖 Codex SDK |
| 任务状态机 | `app/applications/linklens/services/research_tasks/task_service.py::ResearchTaskService`；`app/applications/linklens/models/research_task_run.py::ResearchTaskRun` | 队列、租约、输入快照、状态和恢复 | 可保留 |
| 任务执行宿主 | `app/applications/linklens/workers/research_tasks.py::ResearchWorker/agent_output_schema/parse_agent_result` | 调用 Agent、心跳、中断、结果校验与阶段推进 | executor 可替换；控制器、异常、启动事件需要适配 |
| 结果交付 | `app/applications/linklens/services/research_tasks/result_service.py::ResearchResultService` | 确定性映射、幂等写入与读回 | 可保留，无需让模型重新实现 |
| 结果与能力读取 | `app/applications/linklens/services/bitable_result_service.py::BitableResultService`；`app/applications/linklens/services/capability_service.py::CapabilityService` | 从飞书读取页面数据、缓存、筛选 | 不依赖 Codex SDK；部分旧 Service 文件存在不等于已被装配 |
| 前端交互 | `frontend/src/pages/AssistantPage.tsx::sendPrompt/stopGenerating`；`frontend/src/components/chat/messageParts.ts::splitMessageParts/updateMessageParts` | 流式消息、活动、推理展示和停止 | 保持事件与历史 API 契约时可继续使用 |

## 5. 会话、历史与运行状态

### 5.1 持久化数据与进程状态

| 状态 | 存放位置 | 生命周期与边界 | 源码依据 |
| --- | --- | --- | --- |
| 登录 Session | Linklens SQLite 用户/Session 表 | 与 Agent Thread 分离 | `AuthService.authenticate`；`app/applications/linklens/models/user_session.py::UserSession` |
| 业务会话归属、标题、Thread ID | SQLite `conversations` | `codex_thread_id` 唯一；首次绑定后拒绝改绑其他 Thread | `Conversation`；`ConversationService.bind_thread` |
| 聊天消息与上下文历史 | Codex 自己的持久化状态 | 业务层通过 `thread_resume().read(include_turns=True)` 读取，不在 ORM 建消息副本 | `read_codex_thread`；`ChatService.read_messages` |
| 聊天运行控制 | ChatService 内存字典 `_active_turns` | Turn 执行期间注册，退出清理；没有持久化聊天运行状态表 | `ChatService._active_turn/stop_active_turn` |
| 同会话互斥 | ChatService 内存 `_lock_entries` | 同一 Python 进程内发送和历史读取串行；无法协调其他 API 进程 | `ChatService._conversation_lock/read_messages` |
| SSE 传输状态 | 请求级 `Queue`、`Event` 和后台线程 | 没有 SSE 重放日志、事件序号或 Last-Event-ID 恢复机制 | `conversations.stream_message/_encode_sse` |
| 前端消息缓存 | React `messagesById` 等状态 | 无本地缓存时经历史 API 加载；工具活动不会由现有历史响应重建 | `AssistantPage` 的历史加载 effect、`sendPrompt`；`ConversationMessageResponse` |
| 研究输入、结果、阶段、租约和写回进度 | SQLite `research_task_runs` | 与 Codex 历史分离，支持程序级恢复 | `ResearchTaskRun`；`ResearchTaskService` |
| 飞书变更通知 | SQLite `research_task_notices` | generation 防止确认旧通知时删掉新通知 | `ResearchTaskIntake.notify/_finish`；`app/applications/linklens/models/research_task_notice.py::ResearchTaskNotice` |

聊天目录由 `ChatService._build_context()` 构造：`CODEX_HOME=<root>/users/<user_id>`，工作目录 `<workspace_root>/<user_id>/<conversation_id>`；研究目录由 `ResearchWorker.process_once()` 构造：`CODEX_HOME=<root>/research-tasks/<run_id>`，工作目录 `<research workspace>/<run_id>`。这是状态划分，不是安全沙箱。[类型注释：`app/applications/linklens/schemas/agent_runtime.py::ExecutionContext`；实际策略：`execute_codex` 的 `Sandbox.full_access`]

`ConversationService.delete_owned()` 只删除本地归属记录，未调用 SDK Thread 删除/归档，也不清理目录。会话列表与标题目前主要来自本地表；不能沿用旧注释推断“标题、删除全由 SDK 管理”。[源码：`app/applications/linklens/api/routes/conversations.py::list_conversations/delete_conversation`；`ConversationService.list_owned/delete_owned/set_initial_title/replace_title_if_current`]

### 5.2 历史投影

`app/applications/linklens/services/chat_service.py::_build_visible_messages` 遍历 `history.thread.turns[].items[]`，读取 `item.root`：

- `userMessage`：仅提取文本内容；其他输入类型不在当前展示逻辑内。
- `reasoning`：提取可展示的 summary/content 字符串。
- `agentMessage`：保留 `message_parts` 和 `phase`；正文优先所有 `final_answer`，否则最后一条 phase 未知的消息；commentary 不自动升级为最终回答。
- 工具、命令等内部 Item 不进入当前历史消息列表；完整工具历史并未通过该 API 提供。

前端 `messageParts.ts::splitMessageParts()` 使用相同正文选择规则。迁移时需要同时保持流式和历史投影的一致性，而不是只转换 final_response。[源码：`_build_user_message/_build_assistant_message/_extract_reasoning_text/_message_phase`；`frontend/src/components/chat/messageParts.ts`]

### 5.3 研究任务状态与恢复

正常阶段为 `queued → analysis → writeback → finalize → finished`；状态使用 `queued/running/writing/completed/partial/failed/interrupted`，状态与阶段是两个字段。[源码：`ResearchTaskRun.__table_args__`；`ResearchTaskService.claim_next`；`ResearchWorker.process_once`]

- `claim_next()` 使用 SQLite `BEGIN IMMEDIATE`，领取时生成新 worker 标识和租约。`heartbeat()/assert_owner()/update_owned()` 校验当前 worker、活动状态与未过期租约。
- `recover_expired()` 对写回/收尾阶段重新排队；分析阶段不恢复模型上下文执行，而转为 `finalize` 同步中断状态，要求重新提交分析。
- `_enqueue()` 对相同输入已完成任务返回已有结果；写回或收尾失败且存在有效结果时复用原 run 和写回进度。其他分析重试可产生新 run。
- `ResearchResultService._ensure_record()` 先查业务标识，创建前持久化 UUIDv4 `client_token`，超时后查远端标识再决定重试；`publish()` 保存远端记录 ID，读回核验字段。

这些是业务任务恢复和写回恢复，不是模型中途 checkpoint/resume。证据分别为 `ResearchTaskService.recover_expired/_enqueue` 和 `ResearchWorker.process_once` 没有传旧 Thread ID。

## 6. Streaming、事件、异常和中断

### 6.1 事件转换

| SDK 通知/业务触发 | Linklens 事件 | 处理位置与语义 |
| --- | --- | --- |
| `turn/started` | `started` | `ChatService.send_message.handle_codex_event`；绑定 Thread 并记住 Turn ID |
| `item/agentMessage/delta` | `text_delta` | 同上；携带 message_id 和当前已知 phase |
| `item/started`、`item/completed` 的 agentMessage | `message_updated` | 同上；完成事件用权威文本/phase 修正增量展示 |
| 两种 reasoning 文本 delta | `reasoning_delta` | 同上；summaryPartAdded 为后续摘要段落插入分隔 |
| Item 开始/完成 | `activity` | `_build_item_activity_event`；识别 MCP、命令、搜索、文件变化、动态工具、子 Agent 类型 |
| `item/mcpToolCall/progress` | `activity` | 仅匹配已有活动；detail 清理不可打印字符并截断 |
| 标题生成或临时标题写入 | `conversation_updated` | `_start_title_generation` 和 `send_message` |
| executor 成功、中断、异常 | `completed/cancelled/error` | `send_message` 的终态处理；路由记录终态防止重复报错 |

事件契约：`app/applications/linklens/schemas/conversation.py::ChatStreamEvent`；前端映射：`AssistantPage.tsx::sendPrompt`。存在 `subagent`/`skill` 事件字段不等于本项目实现了子 Agent 调度器或 Skill 执行器；`_ACTIVITY_KINDS` 没有 Skill 专用映射，具体可用能力仍取决于运行时。

路由使用无界 `Queue()`，生成器中 `queue.get()` 等待事件；未实现应用层心跳、背压或流断线续传。浏览器断开时 `event_stream()` 的 finally 只清理 `stream_active`，不会调用 `TurnControl.request_stop()`。因此连接断开与 Agent 取消是不同动作。[源码：`app/applications/linklens/api/routes/conversations.py::stream_message`]

### 6.2 取消链路

```text
AssistantPage.stopGenerating
  → cancelConversationTurn → POST /api/conversations/{id}/cancel
  → ChatService.stop_active_turn（检查归属，独立读取 _active_turns）
  → TurnControl.request_stop
  → TurnHandle.interrupt → SDK turn_interrupt
  → SDK 流 turn/completed，status=interrupted
  → execute_codex 抛 CodexTurnInterrupted
  → ChatService 输出 cancelled 并清理活动控制
```

`TurnControl` 使用线程锁维护 stop_requested、interrupt_sent、finished 和 SDK handle；请求早于 handle 创建时由 `attach()` 补发，`finish()` 清理句柄。停止接口不等待同会话执行锁，返回 202 表示已请求，204 表示没有活动执行；不等于所有工具已经停止。[源码：`app/applications/linklens/agents/codex_agent.py::TurnControl`；`app/applications/linklens/api/routes/conversations.py::cancel_conversation_turn`]

前端 `stopGenerating()` 发取消请求后还会 `AbortController.abort()`，因此不保证收到服务端最终 `cancelled`；`sendPrompt()` 收尾时将没有终态的活动标为 cancelled 或 unknown。真实模型、MCP 下载和 JADX 子进程是否全部随取消结束，需要端到端确认。[源码：`frontend/src/pages/AssistantPage.tsx::stopGenerating/sendPrompt`]

Worker 收到 SIGINT/SIGTERM 时调用 `request_stop()`；心跳失败时 `_heartbeat()` 标记租约丢失并请求中断。停止写回通过所有权校验控制，不是撤销已经提交到飞书的写入。[源码：`ResearchWorker.request_stop/_heartbeat/_main`；`ResearchResultService.publish/_ensure_record`]

### 6.3 异常分层

| 层 | 当前行为 | 源码 |
| --- | --- | --- |
| SDK/执行桥 | interrupted 转 `CodexTurnInterrupted`；非成功/无最终响应转 `CodexAgentError`；collector 也可能直接抛 RuntimeError | `execute_codex`；本地 SDK `openai_codex/_run.py::_collect_turn_result/_raise_for_failed_turn` |
| 聊天 | 输出通用 `error`，路由记录日志；历史读取异常包装后返回 HTTP 502 | `ChatService.send_message/read_messages`；`conversations.stream_message/list_conversation_messages` |
| 研究 | 校验失败不进入结果写回；`_fail()` 记录失败或中断；失去租约则停止继续写回 | `parse_agent_result`；`ResearchWorker._fail/process_once` |
| APK/飞书工具 | 以业务结果模型返回错误码、message、retryable 等；协议层异常另计 | `apk_tools.download_apk`；`mcp_server.create_server`；`schemas/apk.py`、`schemas/feishu.py` 的结果类型 |
| 模型兼容代理 | 特定加密上下文错误一次降级；其他错误原样返回或映射 502 | `codex_proxy.proxy_response/responses` |

应用没有统一的跨 Runtime 错误枚举或持久化聊天 Run 表；SDK usage、完整 Items 等也没有进入 `CodexExecutionResult`。未来需要的计费、轮次上限和完整运行审计不能从当前返回模型直接获得。[源码：`app/applications/linklens/schemas/agent_runtime.py::CodexExecutionResult`；`execute_codex` 返回处]

## 7. 工具体系与复用

### 7.1 业务 MCP 工具清单

以下是 `app/applications/linklens/tools/mcp_server.py::create_server` 明确注册的 **8 个工具**，不是运行时所有可见工具的穷尽清单。聊天和研究共用同一 endpoint 配置。[源码：`app/applications/linklens/agents/tool_profile.py::build_linklens_tool_profile`]

| 工具名 / 注册函数 | 实际实现 | 输出与副作用 |
| --- | --- | --- |
| `download_apk` | `app/applications/linklens/tools/apk_tools.py::download_apk`；`APKPlatformClient.find_latest_apk/download_to` | `ApkDownloadResult`；下载缓存写磁盘，SHA/大小/ZIP 结构检查 |
| `search_feishu_docs` | `FeishuClient.search_docs` | `FeishuSearchResult`；搜索、分页，只读 |
| `list_feishu_wiki_children` | `FeishuClient.list_wiki_children` | `FeishuWikiChildrenResult`；Wiki 目录，只读 |
| `fetch_feishu_doc` | `FeishuClient.fetch_doc` | `FeishuDocContentResult`；正文与截断信息，只读 |
| `fetch_feishu_slides` | `FeishuClient.fetch_slides` | `FeishuSlidesContentResult`；按页文本，只读 |
| `list_feishu_bitable_tables` | `FeishuClient.list_bitable_tables` | `FeishuBitableTablesResult`；表清单，只读 |
| `list_feishu_bitable_records` | `FeishuClient.fetch_bitable_records` | `FeishuBitableRecordsResult`；记录读取和脱敏，只读 |
| `create_feishu_cooperation_report` | `FeishuClient.create_wiki_doc_from_text` | `FeishuCreateDocResult`；新建 Wiki 报告，有外部写入，每次调用新建文档 |

这些函数使用 `@server.tool(name=..., structured_output=True, annotations=...)` 注册，类型标注和返回模型交给 MCP 框架形成工具 schema。Context 从 `ServiceState` 取客户端；飞书未配置时仍有工具注册，但返回 `NOT_CONFIGURED`，不代表调用成功。测试源码通过 `mcp.Client.list_tools()/call_tool()` 和 `structured_content` 验证这一契约，本次未执行测试。[源码：`mcp_server.create_server`；`tests/test_feishu_mcp.py::test_feishu_tools_registered_and_callable`；`tests/test_apk_mcp.py::test_schema_cache_force_and_client_lifecycle`]

下载 wrapper 使用每包名 `asyncio.Lock`，总超时包括等待锁和实际执行；底层 `apk_tools.download_apk()` 明确要求调用方管理客户端、并发和总超时。`APKSettings.max_concurrent/max_pending` 虽有配置定义，在当前 `app/` 消费代码中未见对应全局限流实现，不能把这些数值当成已生效上限。[源码：`mcp_server.create_server.download_apk`；`app/applications/linklens/infra/apk_config.py::APKSettings`]

业务 MCP 服务由 `app/applications/linklens/tools/mcp_server.py::main` 使用 `streamable-http` 独立启动。`app/applications/linklens/main.py::lifespan` 不再拉起 MCP；`app/applications/linklens/tools/mcp_process.py::start_managed_mcp` 是保留的辅助函数，当前 API/Worker 主链没有调用它。开发脚本 `scripts/dev_all.ps1` 和部署 `deploy/compose.yaml` 分别启动服务，不能根据辅助模块旧注释断言 API 托管 MCP。

### 7.2 本地工具、脚本和 Skill

| 能力 | 现状 | 复用边界 / 证据 |
| --- | --- | --- |
| 文件读取、代码搜索、shell 命令 | 由 Codex 本地执行能力调用；聊天层只识别活动类型和命令类别，不执行命令 | 新 Runtime 需要提供执行器；`chat_service.py::_command_category` 只是展示分类 |
| JADX 反编译和缓存查询 | `.agents/skills/apk-static-analysis/scripts/decompile_apk.py::main`，支持 `--find-package/--apk/--force/--output-dir`，依赖 `LINKLENS_JADX_EXECUTABLE` 和 JADX | 可作为独立 CLI 复用；当前没有 JADX MCP 工具注册 |
| Manifest 基线抽取辅助函数 | 同脚本 `_extract_deeplink_artifact/_component_entries` 有定义，但 `main()` 未调用 `_extract_deeplink_artifact`，仓库搜索未见外部调用 | 不能认定脚本当前自动产出完整 Deeplink 基线 JSON；接入需求待确认 |
| 研究方法和证据规则 | 两个项目 Skill 及 references；Worker 传绝对 Skill 路径，普通聊天提示词要求按需发现/读取 | 内容可复用；自研需要承接发现和加载。嵌套聊天 cwd 下 Codex 实际发现哪些 Skill 待确认 |
| `file_tools.py`、`feishu_tools.py` | 两文件当前均为 0 字节 | 没有实现、没有工具注册，不计入可用工具 |
| 公开搜索、动态工具、子 Agent | 存在对应活动映射 | 不足以证明具体工具已启用或有 Linklens 自研实现；实际工具名、配置与供应商支持待确认 |

Skill 不是一个独立的 Python 调度框架。当前 Worker 提供路径和提示，Agent 读取文档并执行其中工具步骤；没有在 `app/` 发现独立 Skill parser/registry/runner。[源码：`ResearchWorker.process_once`；`app/applications/linklens/agents/system_prompt.md`；项目 Skill 文档]

脚本还有一处实现与说明不一致：Skill 要求不要仅因 JADX 非零退出判断失败，但脚本 `main()` 对非零 returncode 直接 `_fail()`；`_looks_successful()` 对缓存则接受已有成功标记或 sources/resources 目录存在。迁移时应先明确所需行为，不能把说明文本当成已实施的验证策略。[源码：`.agents/skills/apk-static-analysis/SKILL.md`；`decompile_apk.py::main/_looks_successful`]

### 7.3 可脱离 Codex SDK 复用的部分

1. **整个 MCP 服务优先原样保留。** 自研 Runtime 使用标准 MCP 客户端读取工具 schema、调用工具并把结果交回模型；保留现有客户端生命周期、包名锁、超时和业务结果模型。当前依赖 `mcp==2.1.1` 已含客户端，Worker 已用它初始化 MCP，测试已使用 `mcp.Client` 调工具，无需为了替换 Codex 重写 MCP 协议。[源码：`pyproject.toml`；`check_mcp`；`tests/test_apk_mcp.py::call_apk`]
2. **APK 与飞书底层函数可以直接复用。** 若将来绕过 MCP 直接调用，则需额外承接原 wrapper 的超时、并发、Context、错误语义和工具 schema；这不等同于无需适配。[源码：`apk_tools.download_apk`；`mcp_server.create_server`；`FeishuClient`]
3. **研究业务校验和写回原样保留。** 新 Runtime 只需交付符合约定的最终 JSON；快照、包名/范围校验、记录标识、UUIDv4 token 与读回核验继续由业务层负责。[源码：`parse_agent_result`；`ResearchTaskResult.validate_for_task`；`ResearchResultService.publish/_ensure_record`]
4. **Skill 内容和 CLI 复用。** 沿用现有证据规范和 JADX，不复制一套业务规则；工具发现、加载策略与进程控制由新 Runtime 另行承接。[源码：项目两份 Skill；`decompile_apk.py::main`]

研究提示词禁止写飞书报告，但聊天和研究共用的 `ToolProfile` 仅列 MCP 服务，`_mcp_config_overrides()` 不配置工具名允许清单；注册的报告写工具仍在同一服务内。当前“研究 Agent 只分析”的约束是提示层规则，不能当成工具权限隔离。[源码：`app/applications/linklens/agents/research_task_prompt.md`；`tool_profile.py::build_linklens_tool_profile`；`codex_agent.py::_mcp_config_overrides`]

## 8. Codex SDK 依赖清单

### 8.1 版本与部署依赖

| 项目 | 已确认内容 | 依据 / 限制 |
| --- | --- | --- |
| 应用声明 | `openai-codex>=0.147.0`，无上限 | `pyproject.toml::project.dependencies`；开发环境升级可能产生漂移 |
| 本地安装 | `openai-codex 0.147.0`；元数据声明 `openai-codex-cli-bin==0.147.0`、`pydantic>=2.12` | `.venv/Lib/site-packages/openai_codex-0.147.0.dist-info/METADATA`；本地安装不代表生产镜像版本 |
| 部署约束 | SDK 与 CLI 包均固定 0.147.0 | `deploy/python-constraints.txt` |
| 镜像构建 | 默认 `ARG CODEX_SDK_VERSION=0.147.0`，安装项目与固定 SDK；构建时检查 bundled Codex | `deploy/Dockerfile.backend`；本次未构建/查看运行镜像 |
| 状态目录 | CODEX_HOME、业务数据、workspace 分别挂载 | `deploy/compose.yaml::x-runtime`；迁移不能忽略旧 Codex 状态保留 |

### 8.2 直接符号和行为依赖

| 依赖 | 调用位置 | 作用与替换负担 |
| --- | --- | --- |
| `Codex/CodexConfig` | `codex_agent.py::build_codex` | 子进程连接、运行环境、TOML 配置；集中放入 Codex Adapter |
| `thread_start/thread_resume` | `execute_codex/read_codex_thread` | 持久会话创建/恢复；新 Runtime 需要自己的会话标识与上下文存储 |
| `ApprovalMode.deny_all/Sandbox.full_access` | `execute_codex/read_codex_thread` | 运行权限配置；不能由目录划分替代 |
| `Thread.turn(output_schema=...)` | `execute_codex` | 启动 Agent Turn、提交结构化输出要求 |
| `TurnHandle.stream/interrupt` | `execute_codex/TurnControl` | 流式通知和取消；需要统一控制接口 |
| 私有 `_collect_turn_result` | `execute_codex`，从 `openai_codex.api` 导入 | 收集 Item/终态/最终消息；私有 API 升级风险，需封装 |
| `TurnStatus` | `execute_codex`，来自 `openai_codex.types` | completed/interrupted 等终态判断 |
| `Thread.read(include_turns=True)` | `read_codex_thread` | 原始消息与执行历史来源 |
| `generated.v2_all.ThreadReadResponse` | `codex_agent.py` TYPE_CHECKING 导入 | 类型层直接依赖；运行时投影还依赖返回结构 |
| SDK 通知 method/payload 与 Item.root 结构 | `ChatService.send_message.handle_codex_event`、历史/活动辅助函数；`ResearchWorker.process_once.on_event` | 虽多用 getattr，仍有协议耦合，不是 Runtime 无关契约 |
| SDK 特定控制器、异常和结果命名 | `ChatService`、`ResearchWorker`、`schemas/agent_runtime.py` | executor 替换之外还要统一取消、异常、返回类型 |
| Provider 配置、Responses 加密上下文代理 | `build_codex`、`core/config.py::Settings`、`codex_proxy.py` | 传输与兼容层；可抽为 Provider Adapter，勿混入业务工具 |

直接 `openai_codex` 导入集中在 `app/applications/linklens/agents/codex_agent.py`；间接行为依赖主要位于 `chat_service.py`、`workers/research_tasks.py`、会话映射和运行配置。不能仅按 import 统计得出“只有一个文件需要改”。

### 8.3 当前已经具备的替换切口

- `ChatService.__init__(executor=..., thread_reader=...)`：已有执行与历史读取注入。
- `ResearchWorker.__init__(executor=...)`：已有执行注入，业务状态和写回与执行器分离。
- `ToolProfile/MCPServerConfig`：已有工具连接描述，但目前只表达 endpoint 和超时，不是完整的工具权限或模型工具 registry。
- `CodexExecutionResult`：已有小型结果封装，但缺失 usage、事件日志、统一 Runtime 标识。

以上是现有切口，不等同于已有完整 Adapter。尤其 `ChatService` 自己创建 `TurnControl` 并解析原始 SDK 历史，Worker 自己匹配 `turn/started` 和 `CodexTurnInterrupted`，仅替换 executor 仍会留下这些依赖。

## 9. 渐进替换边界与建议顺序（仅设计建议）

### 9.1 推荐 Adapter 边界

建议让业务层只表达“执行一次任务、读取会话历史、请求取消”，让 Codex Adapter 负责 SDK 类型、事件、历史投影和 provider overrides；自研 Runtime 实现同一业务契约。这里的命名和接口职责是提案，仓库尚未存在这些类型。

| 建议抽象 | 应包含的责任 | 现有依据与必要性 |
| --- | --- | --- |
| Runtime 执行接口 | 文字/指令、业务上下文、工具配置、可选会话绑定、输出 schema；返回会话/运行 ID 和最终输出 | `execute_codex` 已形成参数边界；`CodexExecutionResult` 是最小雏形 |
| Runtime 事件接口 | started、消息增量/修正、活动、可选推理摘要、统一终态；保留 message_id、phase 和稳定活动 ID | 当前 `ChatStreamEvent` 可作为外部兼容目标；原始 SDK 映射从 ChatService 移到 Adapter |
| 历史读取接口 | 返回业务消息投影，而不是 `ThreadReadResponse` | `ChatService.read_messages/_build_visible_messages` 当前依赖 SDK 原始结构 |
| 取消接口 | 请求停止、早到请求、句柄绑定、清理、终态；区分“已请求”和“已停止” | `TurnControl` 已处理关键竞态，但直接持有 `TurnHandle` |
| 会话绑定 | provider/runtime 类型、外部 session ID、存储版本或等价路由信息 | 现有 `Conversation.codex_thread_id` 无法可靠区分两个 Runtime |
| Provider 与工具执行边界 | Provider 负责模型协议；MCP 客户端负责工具发现/调用；本地命令执行器负责进程与权限 | 当前这些由 Codex 承接，业务工具实现则已独立 |

建议保留现有前端 HTTP/SSE 类型，先在后端归一化；不建议为了短期兼容让自研 Runtime 长期伪造整套 Codex Notification/ThreadReadResponse。[依据：`ChatService` 的原始结构读取分散在事件、历史与活动辅助函数中]

### 9.2 哪些可原样保留，哪些必须适配

| 分组 | 模块 | 条件与限制 |
| --- | --- | --- |
| 可原样保留 | AuthService、Database、飞书客户端、APK 下载、MCP 服务、研究接收/任务 Service/结果 Service、业务 Schema | 维持原有数据及凭据/目录条件，不改变业务契约 |
| 可保留业务逻辑，需要边界改造 | ChatService、ResearchWorker、ConversationService/Conversation、运行上下文配置 | 移除 SDK 事件、控制器和历史结构依赖；并存时扩展会话绑定 |
| 可保留内容，需要运行支持 | 两个 Skill 及其 references/templates、JADX 脚本 | 自研提供发现/读取、CLI 执行和取消；先确认脚本说明与实现差异 |
| 可继续使用 | 前端会话/SSE 渲染、结果页、能力货架、标题生成逻辑 | 保持外部 API 语义；标题模型连接配置可随后独立命名 |
| 应留在 Codex Adapter，最终可移除 | Codex 进程、SDK 类型、TOML overrides、Thread/Turn API、私有 collector | 旧会话完全迁移或停止需要兼容之前，不应删除 |
| 条件保留 | 本机 Responses 兼容代理 | 取决于新 Provider 是否仍遇到同类加密上下文问题，不能未经验证直接删或照搬 |

### 9.3 建议实施顺序与验收条件

| 顺序 | 后续可能涉及的文件/部位 | 建议动作及原因 | 应先满足的验收条件 |
| --- | --- | --- | --- |
| 1. 固化兼容契约 | `schemas/agent_runtime.py`、`schemas/conversation.py`；`codex_agent.py` 的桥接职责；`chat_service.py` 的事件/历史辅助函数 | 明确运行、取消、事件、历史的中立语义；先用 Codex Adapter 保持现状，避免边写模型循环边改变业务行为 | 相同输入下会话绑定、文本 phase、异常/取消、历史展示语义不变 |
| 2. 建立最小工具循环并隔离验证 | 未来 Runtime/Provider/工具执行层，保留 `mcp_server.py/apk_tools.py/feishu_client.py` | 复用已有 MCP 客户端和业务工具；补模型工具调用 ID 关联、错误反馈、预算和取消，再接本地命令/Skill | 工具失败与模型失败可区分；调用结果正确回填；任务不能无限循环；写工具按任务允许范围开放 |
| 3. 从研究任务小范围接入 | `workers/research_tasks.py::ResearchWorker.__init__/process_once/_fail`；未来 Runtime 装配点 | 沿已有 executor 切口路由新任务；新 run 无需承接旧聊天历史，结果已有严格校验和确定性写回 | 无外部写回的对照任务先验证真实工具、完整 JSON、confidence、包名/范围校验与取消，再验证交付 |
| 4. 新聊天会话接入 | `main.py::lifespan`；`ChatService` 的 executor/thread_reader/控制器；`Conversation` 绑定 | 新会话按 Runtime 路由，旧会话继续走 Codex；新 Runtime 自己持久化完整模型上下文 | 多轮、断开后读历史、late phase、并发、停止后新 Turn 等行为可靠；可切回旧 Runtime |
| 5. 处理历史与运行治理 | 会话模型/迁移、历史读取 Adapter、进程/任务协调、部署配置 | 明确旧 Thread 保留、只读展示或受控导出；增加运行审计和资源约束 | 不丢工具调用对应关系；多进程取消/互斥有明确策略；旧数据可追溯 |
| 6. 收敛依赖 | `pyproject.toml`、`deploy/python-constraints.txt`、`Dockerfile.backend`、`compose.yaml`、Codex 配置与代理 | 仅在不再需要 Codex 执行或读取旧历史时移除 SDK/CLI 和相关服务依赖 | 已确认旧会话去向、回滚办法、工具与任务交付等价性 |

步骤 2 和 3 分别处理 Runtime 能力与业务宿主接入，不能把“注入一个执行器”当成已完成自研 Runtime。每一步都是将来的可审阅方案，本次没有实施。

旧聊天先并存比直接转换更稳妥：`_build_visible_messages()` 已过滤工具 Item，仅拿当前 UI 历史无法重建完整模型上下文；Codex 的加密 reasoning 或内部压缩状态也不能假设可移植。是否保留旧会话只读、继续用 Codex 或导出可见历史后开启新上下文，需要后续产品决策。[源码依据：`read_codex_thread`；`_build_visible_messages`；`codex_proxy.without_encrypted_reasoning`]

### 9.4 现有能力与成熟实现的复用提醒

- Codex SDK 已提供 Thread 恢复、流、取消和持久化读取。本地 SDK 还有 `TurnHandle.run()`，但当前项目用私有 collector 是为了旁路观察流；不能在迁移或清理时直接改用会自行消费流的 run 而忽略事件回调。[本地 SDK：`openai_codex/api.py::TurnHandle.run/stream/interrupt`；`app/applications/linklens/agents/codex_agent.py::_tap`]
- 已有 MCP 客户端和服务端，已有飞书官方 SDK 与现有客户端封装；新的 Runtime 应复用这些协议实现和业务客户端，不重复实现下载、飞书转换、写回幂等。[源码：`pyproject.toml`；`check_mcp`；`FeishuClient`；`ResearchResultService`]
- OpenAI 官方仓库入口为 [openai/codex](https://github.com/openai/codex)，与本地包 METADATA 一致；本次只核对本地已安装 SDK 的控制层和[官方 App Server 文档](https://learn.chatgpt.com/docs/app-server)中的 stdio/Thread/Turn/事件/取消边界。没有调研 Pi 源码，也没有进行 GitHub 同类项目选型；不能把参考设计写成当前仓库已具备的能力。

## 10. 主要技术风险与待确认问题

| 风险 / 优先级 | 已确认的源码事实及影响 | 待确认或后续验证 |
| --- | --- | --- |
| 历史迁移，P0 | 会话历史在 Codex；展示 API 丢弃工具 Item。只替换 LLM 会丢失续聊所需上下文 | 旧会话继续运行/只读/导出策略；完整历史可导出范围、压缩信息和加密状态可移植性。依据：`read_codex_thread`、`_build_visible_messages` |
| 权限隔离，P0 | `Sandbox.full_access`；状态目录不是安全隔离。系统提示词的“不得修改/删除 workspace”也不是文件权限控制 | 新 Runtime 的目录、命令和凭据权限策略。依据：`ExecutionContext`、`execute_codex`、`system_prompt.md` |
| 写工具开放，P0 | 研究任务禁止发布报告，但工具配置与聊天共用、没有工具名允许清单 | 任务级工具过滤和写入授权如何落在执行层。依据：`research_task_prompt.md`、`ToolProfile`、`_mcp_config_overrides` |
| 输出 schema 信息损失，P0 | `DeeplinkEntry.intent_conditions: list[dict]` 未声明嵌套属性；`agent_output_schema()` 把所有 object 收紧为 `additionalProperties=False`，无 properties 的 dict 会被收紧为空对象 | 网关/模型是否丢失 actions/categories/data；本地 list[dict] 校验不能证明语义完整，需检查原始 `deeplinks.entries[].intent_conditions`。依据：`app/applications/linklens/schemas/deeplink.py::DeeplinkEntry`、`agent_output_schema` |
| 取消传播，P0 | 已有 SDK interrupt、Worker stop 和下载临时目录清理逻辑；取消不撤销已写飞书结果 | 真实流中断能否终止 MCP 下载、JADX 子进程和后续写入；同时覆盖早到停止与结束竞态。依据：`TurnControl`、`ResearchWorker._heartbeat`、`apk_tools._obtain_apk`、`decompile_apk.py::main` |
| 多进程聊天协调，P1 | 活动控制与同会话锁仅在 ChatService 所在进程内，未使用研究任务的数据库租约 | 多 API 副本下取消落到另一进程、同 Thread 并发和进程退出策略。依据：`ChatService._conversation_lock/_active_turn/stop_active_turn` |
| 流可靠性，P1 | 无界 Queue、无应用层心跳/重放，浏览器断开不自动取消；完成事件无正文 | 慢客户端背压、代理超时、重连和终态确认；新 Runtime 必须产生可展示消息事件。依据：`conversations.stream_message`、`AssistantPage.sendPrompt` |
| Schema 通过不等于业务正确，P1 | 有包名/范围/confidence 校验，但开放 dict 内部内容不完整仍可能通过；旧业务模型也有容错逻辑 | 实际任务对照要检查原始字段和证据，不能只看 HTTP 200 或 JSON 可解析。依据：`parse_agent_result`、`ResearchTaskResult.validate_for_task`、`DeeplinkEntry` |
| SDK 升级/私有接口，P1 | 开发依赖无版本上限，部署固定；应用调用私有 `_collect_turn_result` 且依赖 generated Item 结构 | 未来升级行为差异及锁定策略。依据：`pyproject.toml`、部署 constraints、`execute_codex` |
| 资源预算与可观测性，P1 | 应用结果仅含文本/Thread/Turn ID；无自研模型轮次/Token 预算；MCP 全局并发配置未见消费 | SDK 内部预算与重试策略、真实每任务资源成本、usage/trace 契约。依据：`CodexExecutionResult`、`execute_codex`、`APKSettings` |
| Skill/脚本一致性，P1 | Skill 说明与反编译非零退出处理不一致；Manifest 抽取函数未进入脚本主链 | 迁移前确定脚本真实产物契约、缓存有效性和 Skill 发现机制。依据：`decompile_apk.py::main/_looks_successful/_extract_deeplink_artifact` |
| 部署与配置漂移，P1 | 当前包含未提交代理和部署修改；代码默认不等于 .env 生效值 | 生产镜像版本、模型、代理路径、事件开关及 MCP 工具发现清单。本次未读生产配置或访问服务器。依据：`Settings`、`ResearchTaskSettings`、`compose.yaml` |

## 11. 后续验证清单与本次证据边界

现有测试源码可作为后续 Adapter 的契约样例，但本次没有执行，不能写成通过结果：

| 测试文件 / 示例函数 | 可借用的验证内容 | 本次证据级别 |
| --- | --- | --- |
| `tests/test_agent.py::test_build_codex_injects_mcp_server_overrides/test_read_codex_thread_uses_public_thread_read` | SDK 配置和历史调用边界 | Fake/monkeypatch 测试源码 |
| `tests/test_chat_message_phases.py::test_sdk_message_lifecycle_preserves_identity_and_late_phase/test_history_keeps_all_parts_without_promoting_commentary` | message_id、late phase、历史与流正文选择 | 测试源码 |
| `tests/test_chat_service.py::test_stream_reasoning_deltas_are_emitted_and_kept_out_of_text/test_read_messages_filters_internal_codex_items` | 推理摘要分离和历史过滤 | 测试源码 |
| `tests/test_conversations_api.py::test_stream_message_returns_sse_events_without_thread_id` | SSE 对外封装与内部 ID 边界 | 测试源码 |
| `tests/test_apk_mcp.py::test_schema_cache_force_and_client_lifecycle` | 标准 MCP 调用、schema、缓存、客户端生命周期 | mock 仓库/本地 MCP 测试源码 |
| `tests/test_feishu_mcp.py::test_feishu_tools_registered_and_callable` | 8 个工具注册及结构化返回 | 替身飞书客户端测试源码 |
| `tests/test_research_tasks.py::test_writeback_retry_does_not_rerun_agent/test_writeback_token_persisted_before_request/test_ownership_and_crash_recovery/test_agent_invalid_result_never_written` | 写回恢复、token 持久化、租约、无效结果拦截 | FakeFeishu/替身执行器测试源码 |
| `tests/test_codex_proxy.py::test_no_retry_after_tool_output/test_second_error_is_returned_without_third_attempt` | 特定错误降级且不重复已输出的工具步骤 | MockTransport 测试源码 |

后续真实验证建议先在隔离目录和不写外部结果表的模式下，比较同一任务的模型输出、实际工具调用、完整结构字段和取消终态，再单独验证飞书交付。聊天要覆盖新建/续聊/历史/断线/停止后再次发送；研究要覆盖分析失败、租约失效、写回重试和重启恢复。这些均为后续建议，本次没有新增测试、运行 Runtime、安装依赖或修改业务实现。
