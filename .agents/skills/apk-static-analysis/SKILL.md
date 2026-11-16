---
name: apk-static-analysis
description: >
  使用 JADX 等本地 CLI 对 Android APK 做静态分析。适用于用户要求反编译或逆向 APK、查看 AndroidManifest.xml、查找 Deeplink / intent-filter、检查权限或导出组件、识别包内 SDK，或进行 APK/源码静态分析。
---

# APK 静态分析

## 目标

对 Android APK 做静态分析：获取安装包、反编译、检查 Manifest / Deeplink / 权限 /
导出组件 / SDK 线索等。按用户问题范围回答，不默认扩展成完整合作情报报告。

## 工作流

1. 明确 Package（及必要时的国家 / 变体）；记录 APK 来源、版本和本次分析范围。
2. 调用 `download_apk`，从 APK 归档仓库获取当前已归档版本的 APK。仓库没有该包时，工具会提交归档任务并等待结果。
3. 将返回的 `local_path` 交给反编译脚本；脚本按 APK 摘要复用已有结果。XAPK 返回的是提取的 base APK，分析结论应说明不包含其他 split。
4. 反编译使用本 Skill 的 `scripts/decompile_apk.py`（默认输出到
   `workspace/analysis_apk/{package}/{variant}/{sha256}/`，支持 `--` 透传 JADX
   参数）。脚本自身也会在目标目录已存在成功结果时直接返回 `cache_hit=true`。
   不要自行把输出散落到会话临时目录。**成功以 Manifest / `sources/**/*.java` 为准，
   不要把 JADX 非 0 退出或 sources 顶层文件数为 0 当成反编译失败**（详见 jadx.md）。
5. 按需读取参考文件，只加载与当前问题相关的部分。
6. 结论区分已确认事实、推断和未知；工具失败或未发现不等于能力不存在；
   静态分析不等于实机跳通。
7. 每条 Deeplink 都要带 `inferred_destination`（中文业务含义的跳转界面，必填；
   禁止复述英文路径，如不要写「miniapp food 相关页面」），并在回答里向用户说明
   这是推测及其依据。

## 按需读取参考文件

- JADX 调用约定、反编译复用与工具限制：读取 [references/jadx.md](references/jadx.md)。
- Manifest / Deeplink / 参数追踪与友商 SDK 线索：读取 [references/apk-analysis.md](references/apk-analysis.md)。

## 工具边界

- APK 下载：MCP `download_apk`（归档任务、Git LFS 拉取与摘要校验）；分析用文件优先看
  `workspace/analysis_apk/`，下载缓存在 `workspace/apks/`。
- 反编译：本 Skill 脚本 + 环境变量 `LINKLENS_JADX_EXECUTABLE` 指向的 JADX CLI。
- 变量为空、可执行文件不存在或命令失败时，说明具体限制，不据此否定 App 能力；
  不要读取整个 `.env` 寻找路径。

## 与合作情报 Skill 的关系

需要合作可行性、场景复用、飞书接入文档或正式合作报告时，使用
`cooperation-research`。本 Skill 只负责 APK 技术侧静态分析。
