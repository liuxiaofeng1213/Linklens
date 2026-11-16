# LinkLens SSO 更新与联调

本次交付是源码覆盖包，应用到现有 LinkLens 源码目录后构建，不是完整仓库或 Docker 镜像。
包内不包含 .env、数据库、真实 Client Secret 或依赖目录。没有修改线上环境。

## 行为

- 直接访问首页；已有 Cookie 就恢复用户，未认证自动进入公司 SSO。
- 已审批的回调为 `https://linklens.transsion.com/`。首页接收 code/state，POST 到 `/api/auth/sso/callback`，后端换 token、查询 profile、设置 HttpOnly Cookie。
- 所有能通过该 SSO 应用认证的用户均可使用；外部用户是否能认证仍由 SSO 应用配置决定。
- 新用户以 `mi-sso + external_subject` 建账号，不合并 local-dev 账号及其聊天记录。迁移 0008 仅将工号索引改成非唯一，保留所有原有数据。
- 默认闲置 30 天失效，正常 API 请求续期；超过期限自动进入 SSO。如果 SSO 自身也失效，仍需在公司页面认证。
- 网络异常和 5xx 不清除会话，不反复跳转；页面提供重试。移除工号登录、退出按钮以及对应 HTTP 接口。
- 旧开发登录 token 不再接受。上线后的首次访问需要经过 SSO，新账号看不到旧聊天记录，这是本次确认的行为。

## 配置（在服务器的现有部署 .env 中追加，勿覆盖其他配置）

```dotenv
LINKLENS_SSO_CLIENT_ID=填写审批提供的ClientID
LINKLENS_SSO_CLIENT_SECRET=填写审批提供的ClientSecret
LINKLENS_SSO_REDIRECT_URI=https://linklens.transsion.com/
LINKLENS_SSO_SUBJECT_FIELD=employeeNo
LINKLENS_SESSION_DAYS=30
LINKLENS_AUTH_COOKIE_SECURE=true
```

必须从 HTTPS 正式域名访问。生产前后端保持同源，不设置前端 VITE_API_BASE_URL 即可。
本机 HTTP 测试才可将 `LINKLENS_AUTH_COOKIE_SECURE=false`；测试地址也必须经过 SSO 登记。

身份映射默认用手册提供的工号 employeeNo，首次正式接入前应确认工号不会重复分配给不同人员；若 SSO 方指定 uid 为永久唯一标识，在创建第一个正式账号前改为 `uid`。上线后改变此项会创建新的账号，不能随意切换。

HTTPX 使用 POST 表单调用 accessToken 和 profile，不把 Client Secret/token 拼在 URL 中。手册虽允许 POST，但没有明确参数承载形式；真实服务是否接受表单需要本次服务器联调确认。没有实现 GET 携密钥的自动降级。

## 构建与发布

1. 备份现有源码，将覆盖包解压到仓库根目录。按包内 `DELETE_FILES.txt` 删除两个已废弃文件（不删除其他文件）。
2. 在已有 Linux 构建环境的源码根目录执行；后端构建沿用原流程的 `deploy/vendor/jadx/bin` 和 `lib`，若该目录不存在，先按原构建流程准备 JADX。

```bash
docker build --platform linux/amd64 -f deploy/Dockerfile.backend -t linklens-backend:sso-20261028 .
docker build --platform linux/amd64 -f deploy/Dockerfile.web -t linklens-web:sso-20261028 .
```

若构建机不是运行服务器，将两张镜像 `docker save` 后传到服务器，再 `docker load`。不要仅更新源码而不重建镜像。

3. 进入服务器已有的部署目录（包含 compose.yaml、.env、data），先备份现有 `.env` 并记录旧镜像 tag，再添加上面的 SSO 配置并设置 `LINKLENS_IMAGE_TAG=sso-20261028`。原有绑定地址、模型和飞书配置保持现值。
4. 在短维护窗口内停止服务、备份数据库，然后迁移并重建容器。下面命令在现有部署目录执行；备份必须包含 SQLite WAL 文件，因此备份整个 data/app 目录。

```bash
docker compose stop web worker mcp api
cp -a data/app "data/app.before-sso-$(date +%Y%m%d-%H%M%S)"
docker compose run --rm migrate
docker compose up -d --force-recreate --wait --wait-timeout 180
docker compose ps -a
curl -fsS http://127.0.0.1:8080/healthz
```

迁移失败应停止后续上线操作，恢复旧 tag/配置后启动旧镜像。上线后如已产生新数据，不要直接恢复旧数据库覆盖新数据。0008 降级需要先解决重复工号，不建议直接执行 `alembic downgrade`。

## 最短验收

1. 打开 `https://linklens.transsion.com/`，进入公司 SSO 后返回主页；地址栏清除 code/state；显示 SSO 姓名和工号。
2. 新建聊天、刷新页面，仍为同一用户且能看到刚创建的聊天；旧开发聊天不出现在新账号下。
3. 使用另一浏览器配置文件登录另一员工，确认不能看到第一个员工的聊天。
4. 浏览器临时断网再刷新：显示连接失败/重试，不删除 Cookie；恢复网络重试后回到主页。
5. `/api/auth/dev-login` 和 `/api/auth/logout` 不再可用；侧栏无退出按钮。

真实登录失败时，只提供状态码、脱敏错误和发生步骤；不要粘贴请求 Cookie、code、token 或密钥。
项目 Nginx 已去掉 access log 中的查询字符串；如果域名前还有网关/负载均衡，需要同样避免记录首页 OAuth code 查询参数。

## 本地验证

```bash
python -m pytest tests/test_sso_auth.py tests/test_conversations_api.py tests/test_conversation_service.py tests/test_chat_service.py tests/test_capabilities.py tests/test_bitable_results.py -q
cd frontend
npm test
npm run build
```

这些测试使用模拟 SSO 和临时数据库，涵盖一次性回调状态校验、错误不暴露 token、旧账号保留和隔离、Cookie 认证、会话续期、401/5xx/断网恢复。服务器真实 SSO 换 token/profile 尚未验证。
