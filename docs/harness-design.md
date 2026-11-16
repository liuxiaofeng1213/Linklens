# Linklens Harness 设计文档

状态:设计稿,尚未实现。日期:2026-11-12。

范围:待建的 `app/harness`,以及它与 `app/agent_core`、`app/providers`、`app/applications/linklens` 的边界。路径均相对仓库根目录 `linklens/`。

阅读约定:标注"已核实"的内容来自当前工作区源码或 2026-11-12 的实际运行;其余都是设计建议,类型名和字段名可以在实现时调整。文中的数值默认值(时限、阈值)都是起点,需要按真实任务调整。

## 1. 摘要

Harness 是业务层和 `agent_loop` 之间的一层。`agent_loop` 只负责"调模型、执行工具、回填结果";harness 负责让一次运行可持久、可取消、有边界、有权限、可观测。目标是用 `agent_core` + harness 替代 Codex SDK。

七个核心决定:

1. **Run 是一等公民。** 一次"用户输入到最终回答"的执行叫一个 run,它有自己的 id、状态和终态,与 HTTP 连接无关。浏览器断开不等于取消。
2. **消息由 harness 落库。** `agent_loop` 每落定一条消息就发 `message_end`,harness 在这个事件上先写库再转发。记录只追加,不修改。
3. **harness 不认识业务。** 它不 import `app.applications`,不知道 APK 和飞书是什么。业务层通过 `RunSpec` 把提示词、模型、工具策略传进来。
4. **进程内执行,数据库兜底。** run 是进程内的一个 `asyncio.Task`;"同一会话只能有一个活动 run"和"进程崩溃后的恢复"由数据库保证。
5. **工具权限用白名单,落在执行层。** 一次 run 能用哪些工具由 `RunSpec` 决定,不在白名单里的工具模型根本看不到。
6. **可靠性不改 loop。** 重试和降级通过"包一层 provider"实现,上下文压缩通过已有的 `transform_context` 钩子实现。
7. **分七步实现,先研究任务后聊天。** 研究任务不需要迁移旧历史,而且已有严格的结果校验,最适合先接。

## 2. 背景

### 2.1 现状(已核实)

`agent_core` 和 `providers` 已经具备:

- 全异步的 `agent_loop`、`Agent` 和 `OpenAICompatibleProvider`(基于 `httpx`)。
- 错误全部转成数据:provider 不抛异常,工具失败转成 `is_error` 的结果。
- 单工具超时:`AgentTool.timeout_sec` 优先,否则用 `AgentLoopConfig.tool_timeout_sec`(默认 45 秒)。
- 上下文钩子 `AgentLoopConfig.transform_context`:调用模型前加工消息列表,不影响事实记录。
- 结构化输出 `AgentLoopConfig.output_schema`:以严格模式的 `response_format` 发给模型。
- 取消:取消消费 loop 的任务即可,连接会释放,`Agent` 会补齐未配对的工具结果。

`agent_core` 目前没有:token 用量、推理内容、重试、持久化、工具权限、上下文压缩。

业务层现状:

- 聊天和研究任务都通过 `agents/codex_agent.py::execute_codex` 运行在 Codex SDK 上。自研的 core 还没有被任何业务代码引用,`app/harness` 是空目录。
- 聊天历史存在 Codex 的 `CODEX_HOME` 里,不在自己的数据库中。
- 聊天的会话锁和活动 Turn 是 `ChatService` 的进程内字典。
- 研究任务有一套完整的队列实现:`BEGIN IMMEDIATE` 领取、租约心跳、活动记录唯一索引、过期回收(`services/research_tasks/task_service.py`)。本设计直接复用这套做法。
- Codex 以 `Sandbox.full_access` 运行,并向模型提供 shell 和文件读写。Skill(如 `.agents/skills/apk-static-analysis`)依赖这些能力来运行反编译脚本和阅读源码。**替换 Codex 意味着 harness 必须自己提供文件和命令类工具**,这是工作量最大、也最需要谨慎的一块(见 7.5)。

### 2.2 目标

- 研究任务和聊天都能在自研 runtime 上运行,且可以按配置在 Codex 和自研之间切换。
- 进程重启后:已落库的消息不丢,中断的 run 有明确终态,会话可以继续使用。
- 一次 run 有明确的边界:步数、总时长、单工具时长。
- 模型网关抖动时,run 不会因为单次请求失败而整体失败。
- 研究任务在执行层就拿不到写飞书的工具。

### 2.3 非目标

- 多 API 实例横向扩展。当前部署是单实例(`deploy/compose.yaml` 里只有一个 `api`),设计按单实例做,但数据表预留了扩展所需的字段。
- 子 Agent、多 Agent 协作。
- 通用 shell 沙箱(见 7.5 的方案选择)。
- 计费和配额。

### 2.4 约束

- 数据库是 SQLite,ORM 是同步的 SQLAlchemy。异步代码里沿用现有做法:用 `asyncio.to_thread` 调用同步的存储方法。
- Python 版本下限是 3.10(`pyproject.toml`),所以不使用 3.11 才有的 `asyncio.timeout`。
- 数据库迁移用 Alembic,现有迁移到 `0008`。

## 3. 分层与职责

```mermaid
flowchart TD
    APP["applications/linklens<br/>HTTP 路由、Worker、业务校验与写回"]
    H["harness<br/>Run、会话存储、事件、工具、重试、上下文"]
    CORE["agent_core<br/>agent_loop:调模型、执行工具、回填"]
    P["providers<br/>模型协议转换"]
    APP --> H
    H --> CORE
    H --> P
    CORE --> P
```

依赖只能向下。具体规则:

- `providers` 不 import 其他三层。
- `agent_core` 只 import `providers`。
- `harness` 可以 import `agent_core` 和 `providers`,不能 import `applications`。
- `applications` 可以 import `harness` 的公开类型,不直接调用 `agent_loop`。

| 关注点 | 归属 | 说明 |
| --- | --- | --- |
| 模型请求格式、SSE 解析 | providers | 已有 |
| 调模型、执行工具、回填、步数上限、单工具超时 | agent_core | 已有 |
| 会话与消息持久化 | harness | 在 `message_end` 上落库 |
| Run 状态、取消、总时限、崩溃恢复 | harness | |
| 重试、退避、模型降级 | harness | 包一层 provider |
| 系统提示组装、Skill 索引、上下文压缩 | harness | 压缩通过 `transform_context` 钩子 |
| 工具来源、白名单、结果大小上限 | harness | |
| 事件分发、断线重连 | harness | |
| 用户鉴权、会话归属、标题 | applications | 保持现状 |
| 事件到前端 SSE 契约的转换 | applications | 前端契约不变 |
| 研究任务队列、结果校验、飞书写回 | applications | 保持现状 |
| 具体业务工具(APK 下载、飞书、反编译) | applications | 通过 MCP 或直接注册给 harness |

## 4. 核心概念

- **Session(会话)**:一段连续的对话上下文,由若干条有序消息组成。聊天里一个会话对应一个 `Conversation`;研究任务每次执行新建一个会话。
- **Message(消息)**:`agent_core` 的 `UserMessage` / `AssistantMessage` / `ToolMessage`。落库后每条有会话内递增的序号 `seq` 和全局唯一的 `id`。
- **Run(运行)**:一次 `agent_loop` 的执行,从一条用户输入开始,到 loop 结束为止,对应现有前端契约里的 turn。一个会话同一时刻最多一个活动 run。
- **RunEvent(运行事件)**:run 执行过程中对外发出的事件,供 SSE 和日志使用。
- **ToolPolicy(工具策略)**:一次 run 允许使用哪些工具。

## 5. 目录结构

```
app/harness/
  __init__.py         只导出公开类型:Harness、RunSpec、RunHandle、RunOutcome、RunEvent 等
  types.py            公开数据类型
  harness.py          Harness 门面,组装下面各模块
  runner.py           执行一次 run:消费 loop 事件、落库、发事件、写终态
  hub.py              进程内事件分发:一个 run 一个 hub,可有多个订阅者
  model_gateway.py    RetryingProvider:重试、退避、降级
  skills.py           扫描 Skill 目录,生成名称和说明的索引
  stores/
    base.py           SessionStore / RunStore 协议
    memory.py         内存实现,供测试和脚本使用
    sqlite.py         SQLAlchemy 实现
    tables.py         表定义,使用 harness 自己的 MetaData
    codec.py          Message 与 JSON 的互相转换
  context/
    prompt.py         系统提示组装
    transform.py      transform_context 的实现
  tools/
    toolset.py        ToolPolicy,以及为一次 run 组装工具列表
    mcp.py            把 MCP 服务上的工具适配成 AgentTool
    files.py          限定根目录的只读文件工具
    limits.py         工具结果大小上限
  tests/
```

## 6. 对外接口

业务层只接触下面这些类型。

```python
@dataclass(kw_only=True)
class RunLimits:
    max_steps: int = 150
    deadline_sec: float | None = 3600     # 整个 run 的时间上限
    tool_timeout_sec: float | None = 45   # 单工具默认上限


@dataclass(kw_only=True)
class RunSpec:
    session_id: str
    user_input: str
    system_prompt: str                    # 业务层提供的基础提示词
    model: Model
    get_api_key: Callable[[], str]        # 只在内存里用,不落库
    thinking_level: Literal["none", "low", "medium", "high"] = "medium"
    tools: ToolPolicy                     # 这次 run 允许使用的工具
    output_schema: dict[str, Any] | None = None
    limits: RunLimits = field(default_factory=RunLimits)
    labels: dict[str, str] = field(default_factory=dict)   # 仅用于日志和查询,如 user_id、record_id


@dataclass
class RunOutcome:
    run_id: str
    session_id: str
    status: Literal["completed", "incomplete", "failed", "cancelled", "interrupted"]
    stop_reason: str
    final_text: str | None                # 最后一条正常结束的 assistant 消息的正文
    error: str | None
    steps: int


class RunHandle:
    run_id: str
    session_id: str

    def events(self) -> AsyncIterator[RunEvent]: ...   # 订阅事件,可多次调用
    async def wait(self) -> RunOutcome: ...            # 等到终态
    def cancel(self, reason: str = "user") -> bool: ...


class Harness:
    async def create_session(self, *, labels: dict[str, str] | None = None) -> str: ...
    async def start_run(self, spec: RunSpec) -> RunHandle: ...        # 会话已有活动 run 时抛 SessionBusyError
    def get_active_run(self, session_id: str) -> RunHandle | None: ...  # 只能找到本进程内的 run
    async def read_messages(self, session_id: str, *, after_seq: int = 0) -> list[StoredMessage]: ...
    async def recover(self) -> int: ...                               # 进程启动时调用,返回回收的 run 数
    async def shutdown(self, *, grace_sec: float = 30) -> None: ...   # 进程退出时调用
```

`Harness` 的构造参数是它的依赖:存储实现、provider、工具来源、Skill 目录、全局并发上限。业务层在进程启动时创建一个实例(API 进程在 `main.py::lifespan` 里,Worker 进程在 `workers/research_tasks.py::_main` 里)。

## 7. 模块设计

### 7.1 一次 run 的执行流程

`start_run` 在返回之前同步完成这些步骤,任何一步失败都直接抛异常,不产生 run:

1. 写入 run 记录,状态为 `running`。数据库的唯一索引保证同一会话只有一个活动 run,冲突时抛 `SessionBusyError`。
2. 读取会话的全部消息,并修复:如果历史末尾有未配对的工具调用(上次崩溃留下的),补上"执行被中断"的工具结果。
3. 按 `ToolPolicy` 组装工具列表,包括连接 MCP 服务。
4. 组装系统提示。
5. 创建后台任务执行 loop,登记到本进程的活动 run 表,返回 `RunHandle`。

后台任务的主体:

```python
async for event in agent_loop(context, config, provider, UserMessage(content=spec.user_input)):
    if event.type == "message_end":
        stored = await store.append(session_id, run_id, event.message)   # 先落库
        hub.publish(message_completed(stored))                           # 再通知
    elif event.type == "message_update":
        inflight.feed(event.assistant_event)        # 累积进行中的回答,取消和重连时要用
        hub.publish(message_delta(...))
    elif event.type in ("tool_execution_start", "tool_execution_end"):
        hub.publish(...)
    elif event.type == "agent_end":
        outcome = to_outcome(event.result)
```

"先落库再通知"是为了保证:前端看到的每一条已完成消息,刷新页面后一定还在。

收尾在 `finally` 里做,顺序固定:关闭工具连接,写 run 终态,发出 `run_finished` 事件,从活动 run 表移除。收尾期间的写库操作要防止被二次取消打断(用 `asyncio.shield` 包住)。

### 7.2 会话存储

存储接口很小:

```python
class SessionStore(Protocol):
    async def create(self, labels: dict[str, str]) -> str: ...
    async def append(self, session_id: str, run_id: str, message: Message) -> StoredMessage: ...
    async def load(self, session_id: str, *, after_seq: int = 0) -> list[StoredMessage]: ...
```

要点:

- **只追加。** 没有更新和删除消息的接口。压缩产生的摘要是另外的记录(见 7.7),不覆盖原消息。
- **序号在事务里分配。** `append` 在 `BEGIN IMMEDIATE` 事务里取 `max(seq) + 1`,和 `task_service.py` 的做法一致。
- **出错的消息也存。** `finish_reason` 为 `error` 或 `aborted` 的 assistant 消息是事实的一部分,照常落库。发给模型时由 provider 过滤(`_build_payload` 已经在做)。
- **序列化带版本号。** `codec.py` 把消息转成 JSON 时写入 `v: 1`,以后给消息加字段(用量、推理内容)时旧数据仍能读。
- **两个实现。** `memory.py` 给测试和脚本用,`sqlite.py` 给服务用。同一套契约测试对两个实现各跑一遍。

### 7.3 Run 生命周期

状态:

```mermaid
stateDiagram-v2
    [*] --> running
    running --> completed
    running --> incomplete
    running --> failed
    running --> cancelled
    running --> interrupted
```

终态由 loop 的结束方式决定:

| loop 的结束方式 | run 状态 | stop_reason |
| --- | --- | --- |
| `LoopResult.stop_reason == "completed"` | completed | completed |
| `"length"`(回答被截断) | incomplete | length |
| `"max_steps"`(步数用尽) | incomplete | max_steps |
| `"error"` | failed | error |
| 用户取消 | cancelled | cancelled |
| 超过 `deadline_sec` | cancelled | deadline |
| 进程正常退出时仍在运行 | interrupted | shutdown |
| 进程崩溃后被回收 | interrupted | crashed |
| harness 自身异常 | failed | internal_error |

**单会话互斥。** 用部分唯一索引:`agent_runs(session_id)` 在 `status = 'running'` 时唯一。这和研究任务的 `uq_research_task_runs_active_record` 是同一种做法,取代 `ChatService` 的进程内锁,并且跨进程有效。

**取消。** `RunHandle.cancel(reason)` 记下原因,然后取消后台任务。loop 被取消时不会发 `AgentEndEvent`(已核实),所以终态由 harness 负责:

1. 如果有正在生成的回答,把已收到的部分存成一条 `finish_reason="aborted"` 的 assistant 消息。用户在界面上已经看到了这部分内容,历史里应该保留;provider 发送时会过滤它,模型不会看到残缺的回答。
2. 给未配对的工具调用补上"执行被中断"的工具结果。这段逻辑现在在 `Agent.run` 的 `finally` 里,建议提成 `agent_core` 的一个公共函数,harness 和 `Agent` 共用。
3. 写终态 `cancelled`。

**总时限。** 不另写一套机制:启动 run 时设一个定时器,到点调用 `handle.cancel(reason="deadline")`,走和取消相同的路径。

**并发上限。** `Harness` 持有一个全局信号量。超出上限时 `start_run` 直接抛 `TooManyRunsError`,由业务层返回 429,不排队。

**心跳与崩溃恢复。** 运行中的 run 定期更新 `heartbeat_at` 和 `lease_expires_at`。进程启动时调用 `recover()`:把租约已过期但状态仍是 `running` 的 run 标记为 `interrupted`。消息的修复不在这里做,而是在下一次 `start_run` 读取历史时做(7.1 第 2 步),这样恢复逻辑只有一处。

**正常退出。** `shutdown()` 先停止接受新 run,等待 `grace_sec`,然后取消剩余的 run 并标记为 `interrupted`。`deploy/compose.yaml` 的 `stop_grace_period` 是 60 秒,`grace_sec` 要小于它。

### 7.4 事件

每个事件有统一的外壳:

```python
@dataclass
class RunEvent:
    run_id: str
    seq: int          # run 内递增
    type: str
    data: dict[str, Any]
```

| 类型 | 数据 | 是否已落库 |
| --- | --- | --- |
| `run_started` | 无 | 是(run 记录) |
| `message_delta` | `message_id`、`text` | 否,只在内存 |
| `message_completed` | `message_id`、`seq`、消息内容 | 是(消息表) |
| `tool_started` | `tool_call_id`、`name`、`arguments` | 否 |
| `tool_finished` | `tool_call_id`、`name`、`is_error`、`duration_ms` | 结果在对应的工具消息里 |
| `run_finished` | `status`、`stop_reason`、`error` | 是(run 记录) |

`agent_core` 的事件不带消息 id,由 harness 补:每条 assistant 消息在收到第一个增量时分配 id,落库时用同一个 id。因为 loop 是串行的,同一时刻只有一条进行中的消息。

**分发。** 每个 run 有一个 hub。订阅者各有一个有界队列。队列满了就断开这个订阅者,让它重新连接;**慢的订阅者不能拖慢 run**。

**重连。** 分两个阶段实现:

- 第一阶段:不支持重连,和现状一致(现在的 SSE 也没有重放)。断线后前端重新拉历史。
- 第二阶段:订阅时带上"我已有的最大消息序号"。hub 先补发序号更大的已落库消息,再发一个快照(当前进行中的回答已有的文本,以及正在执行的工具),然后接上实时事件。原则是"已完成的靠消息表,进行中的靠快照,之后靠直播",不需要把所有增量事件存下来。

### 7.5 工具

**来源。** 三类:

- MCP 服务上的工具。`tools/mcp.py` 连接 MCP 服务,把每个工具转成 `AgentTool`。连接随 run 建立和关闭。转换方式沿用 `scripts/smoke_mcp_agent_loop.py`:文本块拼接为结果,没有文本时用结构化内容的 JSON。
- harness 自带的通用工具:限定根目录的只读文件工具(见下)。
- 业务层直接注册的 `AgentTool`:不适合放进 MCP 服务的业务工具。

**策略。**

```python
@dataclass(kw_only=True)
class ToolPolicy:
    allow: frozenset[str]                         # 白名单:只有这些工具对模型可见
    timeouts: dict[str, float] = field(default_factory=dict)   # 个别工具的时间上限
    max_result_chars: int = 30_000
    read_roots: tuple[Path, ...] = ()             # 文件工具可读的目录
```

用白名单而不是黑名单:MCP 服务以后新增工具时,默认对所有 run 不可见,需要显式加入才生效。

按现有的 8 个 MCP 工具(已核实,`tools/mcp_server.py`),两种 run 的策略应该是:

| 工具 | 聊天 | 研究任务 |
| --- | --- | --- |
| `download_apk` | 允许 | 允许 |
| 6 个飞书读取工具 | 允许 | 允许 |
| `create_feishu_cooperation_report` | 允许 | **不允许** |

现在"研究任务不能写报告"只写在 `research_task_prompt.md` 里,靠模型自觉。改成白名单后,模型看不到这个工具;即使它凭空调用,loop 也会返回 `unknown tool`。

**超时。** 默认 45 秒。`download_apk` 是例外:服务端自己的总超时是 1800 秒(`infra/apk_config.py::APKSettings.total_timeout`),所以要在 `timeouts` 里单独给它 1860 秒,否则大文件下载会被 45 秒掐断。反编译同理。

有一点需要验证:harness 超时后取消了对 MCP 的调用,MCP 服务端是否也停止了实际工作(下载、子进程),目前不确定。

**结果大小上限。** 工具结果超过 `max_result_chars` 时,保留开头和结尾,中间替换为一行说明(原始长度、完整内容保存的位置),完整内容写入 run 的工作目录。模型需要时可以用文件工具分段读取。这一步在工具返回时做,所以事实记录里存的就是模型实际看到的内容。

**文件与命令类工具。** 这是替换 Codex 时最大的一块。有两个方案:

- 方案 A(建议):只提供专用工具。harness 提供 `read_file`、`list_dir`、`search_text`,都只读,且路径必须落在 `read_roots` 之内。反编译做成一个专用的业务工具 `decompile_apk`(包装现有的 `decompile_apk.py`),由业务层注册。不提供通用的命令执行。
- 方案 B:提供通用的 `run_command`,能力与 Codex 相当。但要做真正的隔离(独立容器或受限用户、资源限制、网络限制),否则等同于把服务器的 shell 交给模型。

建议 A 的理由:当前 Skill 实际需要的命令只有"运行反编译脚本"和"搜索、阅读源码"两类;A 的权限边界由代码保证,而不是靠提示词;`system_prompt.md` 里"用户不能删除 workspace 里的文件"这条规则在 A 下自动成立,因为根本没有删除工具。代价是两份 Skill 文档里描述的命令行步骤要改写成工具调用。

路径限制的实现要点:先把路径解析成绝对路径并解析符号链接,再判断是否在允许的根目录之内;`read_roots` 不能包含项目根目录,否则 `.env` 可读。

**Skill。** `skills.py` 扫描 Skill 目录,读取每个 `SKILL.md` 头部的 `name` 和 `description`,生成一段索引放进系统提示。模型需要时用 `read_file` 读取全文和 references。harness 不解析 Skill 的正文。

### 7.6 模型网关(重试)

做法是包装:`RetryingProvider` 实现和 `LLMProvider` 相同的 `stream` 接口,内部持有真正的 provider。`agent_loop` 不需要任何改动。

规则:

1. **只在还没向外产出任何事件时重试。** 一旦有增量发给了前端,就不能整体重来。此时错误照常交给 loop,run 以 `failed` 结束。
2. **只重试可恢复的错误**:连接失败、超时、HTTP 429、HTTP 5xx。HTTP 400、401、内容过滤等不重试。
3. **指数退避加随机抖动**,最多 3 次,例如等待 1、2、4 秒。
4. **可选的降级模型**:主模型重试用尽后换下一个。注意不同模型对 `output_schema` 的支持不同,降级列表里的模型要先验证。实际使用的模型记入 run 记录。

第 2 条需要 provider 配合:现在错误被压成了一个字符串 `error_message`,网关无法可靠地判断类型。需要给错误消息加一个结构化字段(见第 10 节)。

**首包超时。** `scripts/smoke_model_reliability.log` 记录的一次测量里(已核实):`openai/gpt-5.5` 10 次全部成功;另外三个模型的成功率是 30% 到 70%,失败全部是 120 秒读超时,而成功的请求只用了 4 到 8 秒。也就是说,请求要么几秒内返回,要么一直没有数据。这种情况下等满 120 秒再重试太慢,应该设一个更短的"首包超时"。

两点说明:

- 首包超时要放在 provider 里实现,数值由 harness 配置。原因是 provider 目前丢弃推理内容,开启推理的模型在"思考"期间不会产出任何事件,如果在网关层按"第一个事件"计时会误判;只有 provider 能看到原始的数据块。
- 这份日志只能说明"120 秒内没有收到数据",不能区分是响应头没到还是第一个数据块没到。数值(比如 30 秒)需要在开启高推理强度的情况下实测后再定。另外,2026-11-12 当天用 `openai/gpt-5.6-luna` 发出的 6 次请求全部成功,说明网关的状况波动很大,不能只凭一次测量下结论。

### 7.7 上下文管理

**系统提示组装。** `context/prompt.py` 把三部分拼起来:业务层给的基础提示词,Skill 索引,运行环境说明(当前日期、可读的目录)。业务内容都来自 `RunSpec`,harness 只负责拼接。

**消息变换。** `context/transform.py` 实现 `transform_context` 钩子。事实记录不变,只改变每一步发给模型的内容。分三级,逐级实现:

- 第一级,结果截断:在工具返回时做(见 7.5),不属于钩子,但效果最直接。
- 第二级,清理旧的工具结果:估算的上下文大小超过阈值时,把较早的工具结果正文替换成一行占位说明,保留最近若干条。消息本身不删除,所以工具调用和结果的配对关系不变。
- 第三级,摘要压缩:超过更高的阈值时,用模型把较早的消息总结成一条摘要。摘要存入单独的表(记录它覆盖到哪个序号),之后每一步发送"摘要 + 该序号之后的消息",不重复计算。

必须遵守的约束:

- 不拆散一次工具调用和它的结果。
- 当前 run 的用户输入始终保留。
- 钩子每一步都会被调用,所以结果要缓存,不能每一步都重新总结。

**前置条件。** 第二、三级需要知道"上下文有多大"和"模型的窗口有多大"。现在两者都没有:provider 不采集 token 用量,`Model` 没有窗口大小字段。在补上之前,只能用字符数粗略估算并把阈值设得保守。所以这部分排在最后一个功能里程碑。

### 7.8 可观测性

- **日志。** harness 统一用 `app.harness` 这个 logger,每条日志带 `run_id` 和 `session_id`。日志的格式和输出位置由业务层配置(`infra/logging.py` 目前是空文件)。
- **Run 记录。** `agent_runs` 表本身就是审计记录:谁、什么时候、用哪个模型、跑了几步、怎么结束的、错误是什么。
- **调试追踪。** 可选开关:把一次 run 的全部事件按行写成 JSON 文件,放在 run 的工作目录下。排查"模型为什么这么做"时很有用,默认关闭。
- **不记录的内容。** API key、`.env` 内容不进日志和数据库。`RunSpec.get_api_key` 是一个函数,只在内存里使用。

## 8. 数据表

表定义放在 `app/harness/stores/tables.py`,使用 harness 自己的 `MetaData`,这样 harness 不依赖 `applications/linklens/infra/database.py::Base`。`migrations/env.py` 的 `target_metadata` 改成两个 `MetaData` 的列表,Alembic 支持这种写法。存储实现接收业务层传入的 `sessionmaker`,和业务表共用同一个 SQLite 文件。

`agent_sessions`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | 文本,主键 | UUID |
| `labels` | JSON | 业务标签 |
| `created_at` | 时间 | |

`agent_messages`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | 文本,主键 | UUID,同时是前端使用的 `message_id` |
| `session_id` | 文本,外键 | |
| `seq` | 整数 | 会话内递增;`(session_id, seq)` 唯一 |
| `run_id` | 文本 | 产生这条消息的 run |
| `role` | 文本 | `user` / `assistant` / `tool` |
| `payload` | JSON | 消息内容,带版本号 |
| `created_at` | 时间 | |

`agent_runs`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | 文本,主键 | UUID |
| `session_id` | 文本,外键 | `status = 'running'` 时唯一 |
| `status` | 文本 | 见 7.3 |
| `stop_reason` | 文本 | 见 7.3 |
| `error` | 文本 | |
| `model_id` | 文本 | 实际使用的模型 |
| `steps` | 整数 | 模型调用次数 |
| `spec` | JSON | 不含密钥的运行参数快照:工具白名单、限额、标签 |
| `owner` | 文本 | 执行它的进程实例标识 |
| `heartbeat_at`、`lease_expires_at` | 时间 | 崩溃恢复用 |
| `created_at`、`finished_at` | 时间 | |

`agent_compactions`(上下文管理阶段再建):`id`、`session_id`、`upto_seq`、`summary`、`created_at`。

token 用量的列等 provider 支持后再加。

## 9. 与现有业务的对接

### 9.1 先抽出一个中立的运行接口

现在 `ChatService` 和 `ResearchWorker` 都直接依赖 Codex 的类型(`TurnControl`、`CodexTurnInterrupted`、`CodexExecutionResult`)。第一步是在业务层定义一个中立接口,让 Codex 和自研各有一个实现:

```python
class AgentRuntime(Protocol):
    async def run(self, request: AgentRunRequest) -> AgentRunResult: ...
```

- `CodexRuntime`:内部用 `asyncio.to_thread` 调用现有的 `execute_codex`,行为不变。
- `NativeRuntime`:内部调用 `harness.start_run` 然后 `handle.wait()`。

用配置项选择实现,例如 `LINKLENS_RESEARCH_RUNTIME=codex|native`,出问题可以立刻切回去。

### 9.2 研究任务

`ResearchWorker.process_once` 的改动很小:

- 每次分析新建一个会话(和现在"不传旧 thread_id"的行为一致)。
- `RunSpec` 的内容:`research_task_prompt.md` 作为基础提示词,`agent_output_schema()` 作为 `output_schema`,研究任务的工具白名单。
- 拿到 `RunOutcome.final_text` 后,照旧交给 `parse_agent_result` 校验,之后的写回流程完全不变。
- `research_task_runs` 的 `agent_thread_id` 存会话 id,`agent_turn_id` 存 run id。
- Worker 的心跳失效或收到停止信号时,调用 `handle.cancel()`。

Worker 自己的租约机制保持不变。harness 的 run 嵌在一次任务执行里,两层各管各的:Worker 的租约管"这个任务归谁",harness 的 run 管"这次模型执行的状态"。

`agent_output_schema()` 已经把每个 object 收紧为 `additionalProperties: false` 且全部字段必填,符合严格模式的要求。但文档 `agent-runtime-research.md` 第 10 节指出过一个问题:`DeeplinkEntry.intent_conditions` 是没有声明属性的字典,收紧后会变成空对象。迁移时要实际检查这个字段的输出。

### 9.3 聊天

- **会话绑定。** `conversations` 表加两列:`runtime`(`codex` 或 `native`,已有数据默认为 `codex`)和 `agent_session_id`。新建会话时按配置决定用哪个 runtime;旧会话继续走 Codex。
- **发送消息。** 路由改成异步:调用 `harness.start_run`,订阅 `handle.events()`,转换成 `ChatStreamEvent` 后以 SSE 输出。现在的"线程加队列"不再需要。SSE 连接断开时只结束订阅,不取消 run。
- **停止。** `harness.get_active_run(session_id)` 拿到句柄后调用 `cancel()`。
- **历史。** `harness.read_messages` 读出消息,投影成 `ConversationMessageResponse`。和现在相比有一个改进:工具调用也在记录里,历史页面可以重建工具活动,而现在刷新后工具活动会丢失。

事件转换(前端契约 `schemas/conversation.py::ChatStreamEvent` 不变):

| harness 事件 | 前端事件 |
| --- | --- |
| `run_started` | `started`,`turn_id` 用 run id |
| `message_delta` | `text_delta` |
| `message_completed`(assistant) | `message_updated`;有工具调用的是 `commentary`,没有的是 `final_answer` |
| `tool_started` | `activity`,状态 `running`,`activity_id` 用工具调用 id |
| `tool_finished` | `activity`,状态 `completed` 或 `failed`,带 `duration_ms` |
| `run_finished` | 按状态对应 `completed` / `cancelled` / `error` |

`reasoning_delta` 暂时没有来源,因为 provider 还不保留推理内容。`conversation_updated`(标题)是业务层自己的事件,保持现状。

### 9.4 Codex 的并存与下线

- 两个 runtime 并存期间,旧会话的历史仍然从 Codex 读取。
- 不做历史迁移:现有的历史接口已经过滤掉了工具记录,无法还原出完整的模型上下文。
- 下线 Codex 之前要先决定旧会话的去向(见第 14 节)。下线时一并移除 `openai-codex` 依赖、`codex_proxy` 路由、`.codex-home` 挂载。

## 10. agent_core 和 providers 需要配合的改动

| 改动 | 用途 | 需要的时间点 |
| --- | --- | --- |
| 错误消息增加结构化的错误类型(如超时、网络、限流、服务端错误、客户端错误) | 网关判断是否重试 | 可靠性阶段 |
| provider 支持可配置的首包超时 | 更快发现挂起的请求 | 可靠性阶段,需先实测 |
| 把"补齐未配对的工具调用"从 `Agent.run` 提成公共函数 | 取消和崩溃恢复共用 | 最小闭环阶段 |
| 采集 token 用量;`Model` 增加上下文窗口大小 | 上下文压缩的依据 | 上下文管理阶段 |
| 保留推理内容(事件加消息字段) | 前端的推理展示 | 聊天阶段,可选 |

另外两点约定,不需要改代码,但要写清楚:

- `agent_type.py` 的注释说 `AgentEndEvent`"一定是最后一个事件"。被取消时它不会出现,终态由 harness 负责。建议把注释改成"正常结束时一定是最后一个事件"。
- `Agent` 类保留给脚本和测试使用。服务里的会话由 harness 管理,不使用 `Agent`。

## 11. 安全

- **工具白名单在执行层。** 见 7.5。这是对现状最重要的一项改进。
- **工具结果是不可信输入。** APK 里的字符串、飞书文档、网页内容都可能包含"忽略之前的指令"这类文字。防线不是提示词,而是:有外部写入能力的工具只对需要的 run 开放。研究任务没有任何写工具,即使模型被诱导也写不出去。
- **路径限制。** 文件工具只能读 `read_roots` 之内的路径,解析符号链接后再判断。项目根目录和 `.env` 不在可读范围内。
- **密钥。** API key 不进数据库、不进日志、不进提示词。
- **目录隔离。** 每个用户、每个会话有独立的工作目录(沿用现在 `ChatService._build_context` 的划分)。和现在不同的是,这个划分由文件工具强制执行,而不只是约定。

## 12. 测试策略

- **单元测试。** 沿用 `agent_core` 测试里的 `FakeProvider`(按顺序返回预设消息),配合内存存储。不访问网络,不需要数据库。
- **存储契约测试。** 同一组测试对内存实现和 SQLite 实现各跑一遍,保证两者行为一致。
- **场景测试。** 每个都对应一条上文的规则:
  - 模型生成到一半时取消:历史里有一条 `aborted` 消息,下一次 run 能正常进行。
  - 工具执行中取消:工具结果被补齐,run 状态是 `cancelled`。
  - 崩溃恢复:手工构造一条租约过期的 `running` 记录和一个未配对的工具调用,`recover()` 后状态是 `interrupted`,下一次 run 正常。
  - 同一会话并发启动两个 run:第二个得到 `SessionBusyError`。
  - 白名单:不在名单里的工具不出现在发给模型的工具列表中。
  - 慢订阅者:订阅者不读取时,run 照常完成。
  - 重试:首次请求超时、第二次成功,run 正常完成;已产出增量后出错,不重试。
- **真实模型冒烟。** 沿用 `scripts/smoke_*.py` 的方式,手动运行。
- **对照验证。** 接入研究任务前,用同一批任务分别在 Codex 和自研 runtime 上运行,在不写飞书的模式下比较结果。

测试目录按现有习惯放在 `app/harness/tests/`。注意 `pyproject.toml` 的 `testpaths` 目前只有 `tests`,需要加上 `app`,否则默认的 `pytest` 不会运行这些测试(`agent_core` 和 `providers` 的测试现在也有这个问题)。

## 13. 实施里程碑

每一步都可以独立验收,做完一步再做下一步。

| 里程碑 | 内容 | 验收标准 |
| --- | --- | --- |
| M0 基线 | 修复 37 个失败的 APK 测试;`testpaths` 加上 `app` | 默认的 `pytest` 全部通过,且包含 core 的测试 |
| M1 最小闭环 | 存储(内存和 SQLite)、消息编解码、`runner`、`Harness.start_run` 和 `wait`、迁移 `0009` | 用脚本对同一个会话连续对话两轮;杀掉进程重启后,第三轮仍能看到前两轮历史 |
| M2 工具 | MCP 适配、白名单、单工具超时配置、结果大小上限、只读文件工具、Skill 索引、`decompile_apk` 工具 | 连真实 MCP 服务跑通;研究任务的策略下,模型的工具列表里没有写报告的工具 |
| M3 可靠性 | 错误类型、重试与退避、首包超时、取消(含部分回答落库)、总时限、心跳与崩溃恢复 | 第 12 节的取消、恢复、重试场景测试全部通过;用真实网关连续跑 20 次,记录成功率 |
| M4 接研究任务 | `AgentRuntime` 接口、两个实现、配置开关 | 对照验证通过;开关切回 Codex 后行为与改动前一致 |
| M5 接聊天 | 事件 hub、异步 SSE 路由、停止接口、历史投影、会话的 runtime 字段 | 新会话可以多轮对话、停止后继续、刷新后看到历史和工具活动;旧会话不受影响 |
| M6 上下文管理 | token 用量、窗口大小、清理旧工具结果、摘要压缩 | 构造一个超长会话,run 不因上下文超限而失败 |
| M7 下线 Codex | 移除 SDK、代理路由和相关配置 | 旧会话的去向已确定并处理 |

关于顺序的两点说明:

- M3 排在 M4 之前,是因为研究任务一次执行要调用模型几十次。按日志里的失败率,没有重试的话,一次任务几乎不可能完整跑完。
- M1 到 M3 不改动任何现有业务代码,线上行为不受影响。

## 14. 需要你决定的问题

1. **文件与命令类工具用方案 A 还是 B**(见 7.5)。建议 A。这个决定影响 M2 的工作量和两份 Skill 文档是否要改写。
2. **旧聊天会话的去向。** 三个选择:保留 Codex 只为读旧历史;把可见历史导出后旧会话设为只读;直接放弃旧会话。这个决定只影响 M7,可以晚些再定。
3. **取消时是否保留已生成的部分回答。** 设计里是保留(存为 `aborted` 消息,界面可见,模型不可见)。如果你希望取消后界面上也不保留,可以省掉这一步。
4. **总时限的默认值。** 设计里暂定 3600 秒。研究任务实际需要多久,要看现在 Codex 上的执行时长,我没有这个数据。

## 附录:本设计依据的实测结果

以下均在 2026-11-12 用 `.env` 里的默认模型 `openai/gpt-5.6-luna` 实际运行得到:

- `agent_core` 和 `providers` 的 58 个测试全部通过。
- 带 `response_format`(严格模式的 JSON Schema)的请求返回了符合 schema 的 JSON。
- 同时带工具和 `output_schema` 的 `agent_loop` 运行成功:模型先调用工具,最终回答是符合 schema 的 JSON。
- 流式响应里,推理文本通过 `delta.reasoning_content` 返回;目前 provider 不读取它。
- 完整测试套件有 37 个 APK 相关的失败,在本次改动之前就存在。

没有验证的内容:

- 其他模型对 `response_format` 的支持。
- 异步版的 `scripts/smoke_mcp_agent_loop.py`(需要内网 MCP 服务,只确认了能编译)。
- 取消对 MCP 的调用后,服务端是否停止实际工作。
- 首包超时的合适数值。
