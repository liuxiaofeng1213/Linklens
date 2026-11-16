# LinkLens

面向三方生态的合作情报研究与技术可行性分析 Agent。支持对话研究、APK 静态分析、飞书读写，以及 Deeplink / 友商情报结果页。

## 本地启动

1. 创建虚拟环境并安装依赖：`pip install -e ".[dev]"`
2. 复制 `.env.example` 为 `.env`，填写模型 Key、飞书凭据和 JADX 路径
3. 运行数据库迁移：`alembic upgrade head`
4. 一条命令启动 API、MCP、Worker：

```powershell
.\scripts\dev_all.ps1
```

保持终端开启，Ctrl+C 停止。端口被占用时先停掉旧进程。前端开发服务在 `frontend/` 下按该目录说明启动。

## 主要能力

- **对话 Agent**：研究第三方 App 与传音合作机会，可走完整合作情报并写回飞书
- **研究任务**：飞书按钮触发，Worker 异步执行并写回多维表格
- **结果页**：`app.html?view=deeplinks` / `app.html?view=partners`，数据来自飞书结果表

## 部署

Docker 构建、服务器部署与运维见 [deploy/README.md](deploy/README.md)。
