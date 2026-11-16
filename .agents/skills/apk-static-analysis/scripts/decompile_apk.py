#!/usr/bin/env python3
"""将 APK 反编译到项目 workspace/analysis_apk/ 下。

默认输出：
  workspace/analysis_apk/{package}/{variant}/{sha256}/

优先复用已有成功结果。`--` 之后的参数原样传给 JADX。

也可只查询本地是否已有反编译结果（不触发 JADX）：
  --find-package <package_name>

stdout 示例（一行一个键值）：
  output_dir=...
  cache_hit=true|false
  jadx=...
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


META_NAME = ".linklens-meta.json"
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_PACKAGE_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"
)


def _fail(message: str, code: int = 1) -> None:
    print(f"error={message}", file=sys.stderr)
    raise SystemExit(code)


def _project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd().resolve()


def _analysis_root(project_root: Path | None = None) -> Path:
    root = project_root or _project_root()
    return (root / "workspace" / "analysis_apk").resolve()


def _resolve_jadx() -> Path:
    raw = os.environ.get("LINKLENS_JADX_EXECUTABLE", "").strip()
    if not raw:
        _fail("LINKLENS_JADX_EXECUTABLE 未设置或为空")
    path = Path(raw)
    if not path.is_file():
        _fail(f"JADX 可执行文件不存在: {path}")
    return path


def _jadx_version(jadx: Path) -> str:
    try:
        completed = subprocess.run(
            [str(jadx), "--version"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        _fail(f"无法执行 JADX --version: {error}")
    text = (completed.stdout or completed.stderr or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    return first or "unknown"


def _looks_successful(output_dir: Path) -> bool:
    meta_path = output_dir / META_NAME
    if meta_path.is_file():
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict) and payload.get("status") == "success":
            return True
    return (output_dir / "sources").is_dir() or (output_dir / "resources").is_dir()


def _default_output_dir(apk: Path, analysis_root: Path) -> Path:
    """从 workspace/apks/{pkg}/{variant}/{sha}/app.apk 推导分析目录。"""

    resolved = apk.resolve()
    parts = resolved.parts
    try:
        apks_index = parts.index("apks")
    except ValueError:
        apks_index = -1

    if apks_index >= 1 and parts[apks_index - 1] == "workspace":
        remainder = parts[apks_index + 1 :]
        # package / variant / sha256 / app.apk
        if len(remainder) >= 4 and _SHA256_RE.match(remainder[2]):
            package, variant, sha256 = remainder[0], remainder[1], remainder[2]
            return analysis_root / package / variant / sha256

    # 非标准缓存路径：落到 analysis_apk/_unscoped/{apk父目录名或文件名}
    key = resolved.parent.name if _SHA256_RE.match(resolved.parent.name) else resolved.stem
    return analysis_root / "_unscoped" / key


def _find_package_outputs(package: str, analysis_root: Path) -> list[Path]:
    package_dir = analysis_root / package
    if not package_dir.is_dir():
        return []

    found: list[Path] = []
    for meta in package_dir.rglob(META_NAME):
        candidate = meta.parent
        if _looks_successful(candidate):
            found.append(candidate)
    if found:
        return sorted(found)

    # 无 meta 时，退化为 sources/resources 目录。
    for sources in package_dir.rglob("sources"):
        if sources.is_dir() and _looks_successful(sources.parent):
            found.append(sources.parent)
    return sorted(set(found))


def _write_meta(
    output_dir: Path,
    *,
    apk: Path,
    jadx: Path,
    jadx_version: str,
    extra_args: list[str],
    cache_hit: bool,
) -> None:
    apk_sha = apk.parent.name if _SHA256_RE.match(apk.parent.name) else None
    payload = {
        "apk_path": str(apk.resolve()),
        "apk_sha256": apk_sha,
        "output_dir": str(output_dir.resolve()),
        "jadx_executable": str(jadx),
        "jadx_version": jadx_version,
        "arguments": list(extra_args),
        "cache_hit": cache_hit,
        "status": "success",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    meta_path = output_dir / META_NAME
    meta_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _emit(*, output_dir: Path, cache_hit: bool, jadx: Path | None = None) -> None:
    print(f"output_dir={output_dir.resolve()}")
    print(f"cache_hit={'true' if cache_hit else 'false'}")
    if jadx is not None:
        print(f"jadx={jadx}")


# ---------------------------------------------------------------------------
# Deeplink baseline 提取
#
# 解析 AndroidManifest.xml，确定性地盘点 intent-filter 中可识别的 Deeplink 入口。
#
# 产物结构与 app/schemas/deeplink.py 的 DeeplinkArtifact 对齐：
#   {"package_name", "app_label"?, "entries": [DeeplinkEntry, ...]}
# confidence 仅允许 confirmed|inferred；intent_conditions 为对象数组。
# ---------------------------------------------------------------------------

_ANDROID_NS = "http://schemas.android.com/apk/res/android"
_PACKAGE_ARTIFACT_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"
)


def _android_attr(element: ET.Element, name: str) -> str | None:
    return element.get(f"{{{_ANDROID_NS}}}{name}")


def _as_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    lowered = value.strip().lower()
    if lowered in {"true", "1"}:
        return True
    if lowered in {"false", "0"}:
        return False
    return None


def _resolve_component(name: str | None, package: str | None) -> str | None:
    if not name:
        return None
    if name.startswith(".") and package:
        return f"{package}{name}"
    if "." not in name and package:
        return f"{package}.{name}"
    return name


def _manifest_path(output_dir: Path) -> Path | None:
    candidate = output_dir / "resources" / "AndroidManifest.xml"
    if candidate.is_file():
        return candidate
    # 退化查找：个别 JADX 版本输出位置不同。
    for found in output_dir.rglob("AndroidManifest.xml"):
        if found.is_file():
            return found
    return None


def _data_dict(data: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in (
        "scheme",
        "host",
        "port",
        "path",
        "pathPrefix",
        "pathPattern",
        "pathSuffix",
        "mimeType",
    ):
        value = _android_attr(data, key)
        if value:
            out[key] = value
    return out


def _filter_paths(datas: list[dict[str, str]]) -> list[str]:
    paths: list[str] = []
    for data in datas:
        for key in ("path", "pathPrefix", "pathPattern", "pathSuffix"):
            if key in data and data[key] not in paths:
                paths.append(data[key])
    return paths


def _rough_destination(
    *,
    path: str,
    host: str,
    component: str | None,
) -> str:
    """基于 path/host/组件名给出中文业务含义的兜底推测。

    把 slug 翻译成用户能看懂的界面（如 miniapp-food → 外卖点餐小程序页），
    而不是复述英文路径。真正结合代码证据的判断由上层 AI 覆盖。
    """

    try:
        root = _project_root()
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from app.schemas.deeplink_infer import infer_destination

        return infer_destination(
            path_pattern=path,
            host=host,
            component=component,
        )
    except Exception:
        return "应用内功能页（推测，路径含义不明确）"


def _component_entries(
    component: ET.Element,
    *,
    package: str | None,
) -> list[dict]:
    """从单个 activity / activity-alias 中抽取 Deeplink 入口。"""

    name = _resolve_component(_android_attr(component, "name"), package)
    exported = _as_bool(_android_attr(component, "exported"))
    enabled = _as_bool(_android_attr(component, "enabled"))
    permission = _android_attr(component, "permission")

    entries: list[dict] = []
    for intent_filter in component.findall("intent-filter"):
        actions = [
            _android_attr(action, "name")
            for action in intent_filter.findall("action")
        ]
        categories = [
            _android_attr(category, "name")
            for category in intent_filter.findall("category")
        ]
        datas = [_data_dict(data) for data in intent_filter.findall("data")]
        datas = [data for data in datas if data]

        schemes = [data["scheme"] for data in datas if data.get("scheme")]
        if not schemes:
            # 没有 scheme 的 intent-filter 不构成可寻址的 Deeplink。
            continue
        hosts = [data["host"] for data in datas if data.get("host")]
        paths = _filter_paths(datas)

        intent_conditions = [
            {
                "actions": [a for a in actions if a],
                "categories": [c for c in categories if c],
                "data": datas,
            }
        ]

        for scheme in dict.fromkeys(schemes):
            for host in dict.fromkeys(hosts) or [""]:
                for path in paths or [""]:
                    entries.append(
                        {
                            "scheme": scheme,
                            "host": host,
                            "path_pattern": path,
                            "component": name,
                            "exported": exported,
                            "enabled": enabled,
                            "permission": permission,
                            "intent_conditions": intent_conditions,
                            "inferred_destination": _rough_destination(
                                path=path,
                                host=host,
                                component=name,
                            ),
                            "source_type": "static_manifest",
                            "confidence": "confirmed",
                            "analysis_depth": "discovered",
                        }
                    )
    return entries


def _extract_deeplink_artifact(
    manifest_path: Path,
    *,
    fallback_package: str | None,
) -> dict | None:
    try:
        root = ET.parse(manifest_path).getroot()
    except (ET.ParseError, OSError):
        return None

    package = root.get("package") or fallback_package
    if not package or not _PACKAGE_ARTIFACT_RE.match(package):
        return None

    application = root.find("application")
    if application is None:
        return None

    entries: list[dict] = []
    for tag in ("activity", "activity-alias"):
        for component in application.findall(tag):
            entries.extend(_component_entries(component, package=package))

    if not entries:
        return None

    return {"package_name": package, "entries": entries}


def _package_from_output_dir(output_dir: Path) -> str | None:
    """从 analysis_apk/{package}/{variant}/{sha}/ 推导包名。"""

    parts = output_dir.resolve().parts
    try:
        index = parts.index("analysis_apk")
    except ValueError:
        return None
    if index + 1 < len(parts):
        candidate = parts[index + 1]
        if _PACKAGE_ARTIFACT_RE.match(candidate):
            return candidate
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Decompile an APK into workspace/analysis_apk/, "
            "reusing local output when present."
        ),
    )
    parser.add_argument(
        "--apk",
        type=Path,
        default=None,
        help="Absolute or relative path to app.apk",
    )
    parser.add_argument(
        "--find-package",
        dest="find_package",
        default=None,
        help="Only search local analysis_apk for an existing package output",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore existing analysis output and re-decompile",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Override output directory",
    )
    args, extra = parser.parse_known_args(argv)
    if extra and extra[0] == "--":
        extra = extra[1:]

    analysis_root = _analysis_root()

    if args.find_package:
        package = args.find_package.strip()
        if not _PACKAGE_RE.match(package):
            _fail(f"包名不合法: {package}")
        matches = _find_package_outputs(package, analysis_root)
        print(f"analysis_root={analysis_root}")
        print(f"package={package}")
        print(f"match_count={len(matches)}")
        if not matches:
            print("cache_hit=false")
            return 0
        print("cache_hit=true")
        for path in matches:
            print(f"output_dir={path.resolve()}")
        return 0

    if args.apk is None:
        _fail("必须提供 --apk，或使用 --find-package 仅查询本地结果")

    apk = args.apk.expanduser().resolve()
    if not apk.is_file():
        _fail(f"APK 不存在: {apk}")

    output_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir is not None
        else _default_output_dir(apk, analysis_root)
    )

    if not args.force and _looks_successful(output_dir):
        _emit(output_dir=output_dir, cache_hit=True)
        return 0

    jadx = _resolve_jadx()
    version = _jadx_version(jadx)

    output_dir.mkdir(parents=True, exist_ok=True)
    command = [str(jadx), "-d", str(output_dir), *extra, str(apk)]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        _fail(f"无法启动 JADX: {error}")

    if completed.returncode != 0:
        details = (completed.stderr or completed.stdout or "").strip()
        if details:
            print(details, file=sys.stderr)
        _fail(f"JADX 退出码 {completed.returncode}")

    if not _looks_successful(output_dir):
        _fail("JADX 已结束但未生成 sources/ 或 resources/")

    _write_meta(
        output_dir,
        apk=apk,
        jadx=jadx,
        jadx_version=version,
        extra_args=extra,
        cache_hit=False,
    )
    _emit(output_dir=output_dir, cache_hit=False, jadx=jadx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
