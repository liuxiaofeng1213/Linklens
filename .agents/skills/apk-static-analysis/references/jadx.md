# JADX 调用约定

## 本地优先

用户询问某 APK 的逻辑、Manifest、Deeplink 或 SDK 线索时：

1. 先调用 `download_apk` 获取归档仓库当前版本和本地路径。
2. 使用返回的 `local_path` 调用下方反编译脚本；脚本按 APK 摘要复用已有成功结果。
3. 如需查看历史分析，可用 `--find-package <package_name>` 查询，但不能据此认定是当前归档版本。

## 可执行文件

运行环境通过 `LINKLENS_JADX_EXECUTABLE` 提供 JADX 可执行文件路径。
使用终端读取该变量，检查文件是否存在，再执行 `--version`。

Windows PowerShell：`& $env:LINKLENS_JADX_EXECUTABLE --version`  
Linux shell：`"$LINKLENS_JADX_EXECUTABLE" --version`  

这些变量由 shell 在执行时读取，不是 Skill 模板占位符。
变量为空、文件不存在或执行失败时，说明具体工具限制；
不要据此判断 App 不具备相关能力；不要读取整个 `.env` 文件寻找路径。

## 反编译（优先脚本）

仅在本地 `workspace/analysis_apk/` 没有可用产物，且已有 `app.apk` 路径时运行：

```bash
python .agents/skills/apk-static-analysis/scripts/decompile_apk.py --apk <app.apk绝对路径>
```

默认输出目录（相对项目根）：

```text
workspace/analysis_apk/{package}/{variant}/{sha256}/
```

由 `workspace/apks/{package}/{variant}/{sha256}/app.apk` 路径自动推导。
stdout 返回 `output_dir`、`cache_hit`，以及必要时的 `jadx_returncode` / `status`；
目标目录已有成功结果时不会再次调用 JADX。

需要额外 JADX 参数时，用 `--` 透传，例如：

```bash
python .agents/skills/apk-static-analysis/scripts/decompile_apk.py --apk <app.apk> -- --deobf
```

强制重做（一般不需要）：

```bash
python .agents/skills/apk-static-analysis/scripts/decompile_apk.py --apk <app.apk> --force
```

## 成功判定（避免误判失败）

- **以产物为准，不以 JADX 退出码单独判失败。** 大型或混淆 APK 上 JADX 常对部分类报错并非 0 退出，但仍可能已写出完整 `resources/AndroidManifest.xml` 和大量 `sources/**/*.java`。脚本在此情况下返回成功，并标记 `status=success_with_warnings`。
- 脚本失败仅当：进程无法启动，或结束后仍没有可用 Manifest / 任意 `.java`。
- **不要用「sources 顶层文件数」判断是否为空。** `sources/` 顶层几乎只有包名目录，浅层 `Get-ChildItem -File` / `ls` 会得到 0；应看 `resources/AndroidManifest.xml` 是否存在，或递归查找 `sources/**/*.java`，或以 `--find-package` 的 `cache_hit` 为准。
- 若 stderr 出现 `warning=JADX 退出码 … 按成功处理`，继续在 `output_dir` 上分析，不要重跑 JADX，也不要写成「反编译失败」。

## 逃生口

脚本不可用、或需要一次性调试 JADX 行为时，可直接调用
`LINKLENS_JADX_EXECUTABLE`。仍应把 `-d` 指到
`workspace/analysis_apk/{package}/{variant}/{sha256}/`，
避免输出散落到会话临时目录。路径含空格时正确引用。
直接调用 JADX 时同样：**非 0 退出 ≠ 失败**；先检查输出目录是否有 Manifest / `.java`，再决定是否重试。优先改回使用本脚本，以便写入 `.linklens-meta.json`。

## 复用

同一 `package + variant + sha256` 的反编译结果放在 `workspace/analysis_apk/`，
跨会话可复用。用户再次问逻辑 / Deeplink 时，以本地目录为准，不要默认重新反编译。
范围或 JADX 参数明显不同且会影响结论时，说明差异；必要时再用 `--force` 或透传新参数重做。
