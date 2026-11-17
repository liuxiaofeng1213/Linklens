# Session / Storage

Session 管理一个本地元数据快照，SessionStore 是注入的异步 Protocol，
PostgresSessionStore 负责 PostgreSQL 持久化。消息直接复用 Provider 的 dataclass。
本模块没有到 `app.applications.linklens` 的依赖，也不连接业务 SQLite。

## 安装与独立迁移

在仓库根目录执行 PowerShell：

```powershell
python -m pip install -e '.[postgres,dev]'
$env:HARNESS_DATABASE_URL = 'postgresql+asyncpg://user:password@127.0.0.1:5432/harness'
python -m alembic -c alembic-harness.ini upgrade head
```

Harness 不自动加载 LinkLens 的 `.env` 或业务 settings。迁移只读取显式的环境变量
`HARNESS_DATABASE_URL`（或程序传入的 `sqlalchemy.url`），使用独立的
`harness_alembic_version` 版本表。原有 `alembic.ini` 继续只管理 SQLite。
运行时不会建表；调用方负责创建数据库、执行迁移、创建和释放引擎。

## 使用

```python
import asyncio
import os
from uuid import uuid4

from sqlalchemy.ext.asyncio import create_async_engine

from app.harness.session import NewMessage, Session
from app.harness.session.storage.postgres import PostgresSessionStore
from app.providers.models.messages import UserMessage


async def main():
    engine = create_async_engine(os.environ["HARNESS_DATABASE_URL"])
    try:
        store = PostgresSessionStore(engine)
        session = await Session.create(store)
        # 在提交前生成 ID 并保留 NewMessage，失败后不要重新生成 ID 重试。
        batch = [NewMessage(id=str(uuid4()), message=UserMessage(content="你好"))]
        await session.append(batch)
        restored = await Session.open(store, session.session_id)
        messages = await restored.get_messages(page_size=100)
        print(restored.revision, messages)
    finally:
        await engine.dispose()


asyncio.run(main())
```

Session ID 和消息 ID 使用小写、带连字符的标准 UUID 字符串；ToolCall.id 是模型协议
中的标识，不要求 UUID。NewMessage 由调用方生成，消息 ID 在所有 Session 中全局唯一。

## 一致性与边界

- 追加先校验参数、编码并拷贝消息 payload，再开启事务。CAS 同时执行
  `revision + 1` 和 `last_seq + 批次数量`，返回序号上界，然后在同一事务批量插入。
  任何数据库写入/提交失败都回滚；只有提交成功才返回并更新 Session 本地状态。
- 每次存储操作获取独立连接，固定使用 READ COMMITTED；数据库行更新与唯一约束
  保障跨实例的一致性。没有 Python Lock，也没有额外 SELECT FOR UPDATE。
- Session 对象不保证多个协程并发修改本地状态的安全性。多个 Session 对象可以
  指向同一个 ID。相同 Session 的 Run 执行协调留给后续 Runtime。
- 版本冲突直接抛出 SessionConflictError，不刷新本地 revision、不重试。
  调用方可以显式 refresh 后自行决定后续行为。稳定 ID 用于识别重复写入，
  不保证请求级幂等；连接在 COMMIT 附近断开时，调用方需重新读取数据库确认结果。
- get_messages 捕获当前本地 last_seq，所有页都传递 until_seq。
  SQL 执行 `seq > after_seq AND seq <= until_seq ORDER BY seq LIMIT limit`。
  其他实例追加的数据在显式 refresh 前不可见。直到该上界的完整历史会加载到内存；
  大历史调用方可直接使用 Store 分页接口。
- after_seq、until_seq 是 0 到 BIGINT 上限的整数；limit/page_size 为 1..1000，
  布尔值不视作整数。until_seq <= after_seq 是合法空区间，但仍检查 Session 存在。
- JSON 格式使用 v=1、type 和完整 message 字段。解码恢复 UserMessage、
  AssistantMessage、ToolMessage 及嵌套 ToolCall。未知版本、未知字段和非法字段会
  明确报错。arguments 仅支持 JSON 值及字符串键；tuple、NaN、任意 Python 对象
  等无法无损表达的值会被拒绝。PostgreSQL JSONB 自身的数值/Unicode限制仍适用。
- append-only 是本模块 API 的约束，不防止具有写权限的外部 SQL 修改或删除数据。
  本版本不包含认证、多租户、Context Management、Checkpoint 或 Runtime。

## 测试

```powershell
# 单元测试：不需要 PostgreSQL，不用 SQLite 模拟数据库一致性。
python -m pytest tests/harness -m unit -q

# 集成测试：真实 PostgreSQL，运行迁移后测试存储事务。
$env:HARNESS_TEST_DATABASE_URL = 'postgresql+asyncpg://user:password@127.0.0.1:5432/harness_test'
python -m pytest tests/harness -m postgres -q

# 既有 Core / Provider 回归（不在默认 testpaths 中）。
python -m pytest app/agent_core/tests app/providers/tests -q
```

集成测试在指定数据库中创建随机独立 schema，结束后只清理该 schema；测试账号
需要 CREATE SCHEMA 权限。未设置 HARNESS_TEST_DATABASE_URL 时明确 skip，
设置了无效连接时测试失败，不回退到 Mock。不要指向生产数据库。
