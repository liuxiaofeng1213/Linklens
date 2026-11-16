# LinkLens Docker 部署与基本概念

本地 WSL 构建两个 linux/amd64 镜像，导出后上传服务器。服务器通过 Rootless Docker
和 Compose 运行，不需要现场拉取基础镜像或安装 Python、Node、Java。
应用运行仍需要访问模型网关、飞书、公司 APK 平台，以及研究中使用的网站。

APK 获取使用 APK archive MCP 和 GitLab Git LFS。后端镜像包含 Git LFS 和 SSH 客户端；
运行 LinkLens MCP 的容器需要网络访问归档 MCP 与 GitLab，并配置具备仓库读取权限的
SSH 凭据和已验证的 known_hosts。请通过部署环境挂载凭据，不要写入镜像或仓库。
可用 `LINKLENS_APK_ARCHIVE_MCP_URL` 和 `LINKLENS_APK_ARCHIVE_GIT_URL` 覆盖默认地址。
首次拉取会在 workspace 下创建仓库和缓存；XAPK 仅提取 base APK 供静态分析。

## Docker 在这里做什么

- **镜像（image）**：应用源码、依赖和运行环境组成的模板。后端镜像内有 Python、
  Codex SDK 及配套 CLI、Java/JADX；前端镜像内有编译后的页面和 Nginx。
- **容器（container）**：从镜像启动的运行实例。同一个后端镜像分别启动 API、MCP、
  Worker 三个容器，各自执行不同入口。停止容器不会删除镜像。
- **Dockerfile**：制作镜像的步骤。`docker build` 执行这些步骤，不是启动应用。
- **Compose**：描述多个容器的启动参数、依赖、网络和挂载。`docker compose up -d`
  按配置启动，`-d` 表示后台运行。
- **端口映射**：`127.0.0.1:8080:8080` 将宿主机回环地址的 8080 映射到 Web 容器
  的 8080。API 的 8000 和 MCP 的 8765 没有发布到宿主机。
- **持久化挂载**：容器里的 `/app/.linklens-data` 等目录映射到宿主机 `data/`。
  替换镜像、删除容器后这些文件还在；镜像自身不包含运行期数据。
- **save/load**：`docker save` 导出镜像，`docker load` 导入。不是备份数据库，
  也不是导出运行中的容器。数据需要单独备份。
- **Rootless**：Docker 服务和容器由普通账号运行。容器里的 root 不是宿主机 root。
  只操作自己的 Rootless context，不使用 sudo，不挂载宿主机 Docker socket。

## 本地构建

在本地 WSL 的项目目录执行（账号需要能访问本地 Docker 服务）：

```bash
bash scripts/build_release.sh
```

也可指定版本和 Windows 桌面输出目录：

```bash
bash scripts/build_release.sh v0.1.0 /mnt/d/Users/xiaofeng.liu1/Desktop
```

构建需要下载基础镜像、apt/PyPI/npm 依赖及 JADX。Python 运行依赖通过
`python-constraints.txt` 固定主要依赖为当前已运行环境的版本；Linux 独有的 uvloop
及未约束的传递依赖另行解析，不安装 Windows 的 pywin32。完整版本记录在发布包中。
构建产物 `linklens-<版本>.tar.gz` 包含镜像 tar、Compose 配置、构建机器已有的 Linux
Compose 插件、配置模板、校验和及说明。构建机器需要安装 Compose 插件。
没有真实 `.env`、本地数据库、登录信息或 APK 缓存。修改源码后需要重新构建镜像。
手工修改镜像里的文件会在更新容器时丢失。

若已有可运行的 JADX 发行目录，可复用它，避免访问 GitHub。目录必须包含 Linux
启动脚本 `bin/jadx` 和 `lib/`（通常 Windows 的同一发行目录也包含该脚本）：

```bash
LINKLENS_JADX_DIST_DIR=/mnt/d/jadx-master/build/jadx \
  bash scripts/build_release.sh v0.1.0 /mnt/d/Users/xiaofeng.liu1/Desktop
```

发行目录复制到被 Git 忽略的 `deploy/vendor/jadx/`，只用于构建。发布包的
`jadx-version.txt` 记录实际版本；不要把本地开发版描述成官方固定发行版。

## 服务器首次部署

确认 `docker info` 使用 rootless，`docker compose version` 可用。Compose 插件可在
其他电脑下载 Linux x86_64 二进制，上传到 `~/.docker/cli-plugins/docker-compose`，
执行 `chmod +x`，不需要 sudo。

把发布包上传到 `~/rootless-install/`，解压后将发布内容放到稳定目录 `~/linklens/`。
首次部署示例，文件名按实际版本替换：

```bash
export PATH="$HOME/bin:$PATH"
mkdir -p "$HOME/linklens-releases"
tar -xzf "$HOME/rootless-install/linklens-v0.1.0.tar.gz" -C "$HOME/linklens-releases"
cd "$HOME/linklens-releases/linklens-v0.1.0"
sha256sum -c SHA256SUMS
docker load -i linklens-images.tar
# 若服务器还没有 Compose，使用发布包中的插件（不需要 sudo）
mkdir -p "$HOME/.docker/cli-plugins"
install -m 0755 docker-compose-linux-x86_64 "$HOME/.docker/cli-plugins/docker-compose"
docker compose version

mkdir -p "$HOME/linklens"
cp compose.yaml .env.example README.md "$HOME/linklens/"
cd "$HOME/linklens"
umask 077
cp .env.example .env
chmod 600 .env
mkdir -p data/app data/codex data/workspace
# 用编辑器填写 .env 中的模型 Key 和飞书 App ID/Secret
nano .env

docker compose config --quiet
docker compose up -d --wait --wait-timeout 180
docker compose ps -a
curl -fsS http://127.0.0.1:8080/healthz
```

首版新建 SQLite 数据库。迁移服务成功后才启动 API；MCP 健康后启动 Worker/Web。
`migrate` 显示 `Exited (0)` 是正常结果。不使用热重载，API 保持一个进程，Worker
保持一个实例。API、MCP、Worker 通过 Compose 共享网络空间，沿用 MCP 的
127.0.0.1:8765 配置。健康检查验证 API HTTP 和 MCP 端口；仍需实际业务验收。
Nginx 使用 Docker 内部 DNS 动态解析 API，允许容器重建后地址变化。

项目现在通过公司 SSO 登录。正式入口使用已登记的 HTTPS 域名，后端 session 放在 HttpOnly Cookie 中。
部署前先按 [SSO 更新说明](SSO.md) 填写凭据并执行数据库迁移；旧开发账号不会自动合并。
默认仍绑定 127.0.0.1，由现有受控反向代理转发。宿主机 8080 需保持可用。

现有本地 `.env` 中的 Windows 路径不要复制；Compose 已覆盖容器所需路径。
其他业务设置可以在部署 `.env` 中添加。模型/飞书 Key 不放进 Dockerfile。
不要将带真实配置的 `docker compose config` 输出贴到聊天；使用 `--quiet` 验证。

## 验收与常用命令

```bash
cd "$HOME/linklens"
docker compose ps -a                    # 查看状态
docker compose logs --tail=100 api mcp worker web
docker compose logs -f api              # 实时日志；Ctrl+C 只结束看日志
docker compose restart worker          # 重启一个服务
docker compose stop                    # 停止，保留容器和数据
docker compose start                   # 启动已有容器
docker compose down                    # 删除这组容器/网络，保留宿主机 data/
docker compose up -d --wait             # 创建/更新并启动
```

验证页面与登录、真实聊天流式输出、模型网关、MCP 工具、APK 下载/JADX，以及飞书
读取/任务执行。涉及飞书写回的任务需使用明确的验收任务，避免重复生成业务文档。
`hello-world` 成功只证明能运行容器，不代表容器内出站网络或全部业务已经成功。

## 数据与更新

### 加密推理错误兼容

Compose 为 Codex 配置了 API 内部转发入口，真实上游仍取 `.env` 中的
`LINKLENS_CODEX_BASE_URL`。更新本版本时必须同时更新 `compose.yaml`，只修改镜像
版本不会启用兼容入口。保留服务器真实 `.env` 和 `data/`，不要用配置模板覆盖。

正常请求原样转发。仅在上游返回 `invalid_encrypted_content`，且尚未输出有效
事件时，移除输入中的加密 reasoning 条目并重试一次；保留其他消息、工具调用和
工具结果，不重启整个任务。输出开始后不重试。降级会失去该请求的内部推理连续性，
模型可能重新分析。API 日志中的 `Codex 加密推理降级` 表示触发了兜底，不代表
重试成功；最终是否成功需结合聊天或任务状态判断。其他错误仍原样返回。

入口仅允许回环地址并校验模型 Key，不对浏览器开放；不记录请求正文或凭据。

`~/linklens/data/app`：SQLite、账号、会话和会话工作目录。
`~/linklens/data/codex`：Codex 线程和运行状态。
`~/linklens/data/workspace`：APK、反编译结果和研究任务产物。
发布目录中的 `.env` 与 `data/` 不随镜像更新替换。

为了备份一致的 SQLite 和运行状态，先停服务，再打包：

```bash
cd "$HOME/linklens"
docker compose stop
tar -czf "$HOME/linklens-backup-$(date +%Y%m%d-%H%M%S).tar.gz" data .env compose.yaml
docker compose start
```

备份中有密钥和用户数据，按内部要求保管。更新时先备份，导入新镜像，更新
`compose.yaml` 和 `.env` 中的 `LINKLENS_IMAGE_TAG`，然后 `docker compose up -d --wait`。
未来涉及数据库迁移的版本，旧镜像不一定兼容新数据库；不能仅改镜像版本就认定
可以回滚，需要恢复配套数据备份。不要执行 `docker system prune` 去清理共享数据。

重启策略与已配置的 Linger=yes 使容器能够随用户 Docker 服务恢复，但服务器重启
后的恢复必须在服务器上实际验证。当前服务器提示 CPU/I/O 控制器未委派，所以
本配置不声称 CPU/I/O 硬限制有效；日志已配置轮转，APK/分析目录仍需监控磁盘。

2026-10-12 构建时，npm audit 报告 Vite/PostCSS 的 source-map-js 1.2.1 有高等级
告警。最终 Web 镜像只包含 Nginx 和静态产物，没有 Node/npm/node_modules；此次
沿用现有前端锁文件，未执行 npm audit fix。构建依赖升级作为单独维护事项。
