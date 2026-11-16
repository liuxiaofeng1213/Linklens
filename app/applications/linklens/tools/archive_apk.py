"""从 APK 归档服务及其 Git LFS 仓库获取本地分析文件。"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from mcp import Client

from app.applications.linklens.infra.apk_config import APKSettings


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(repo: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("GIT_LFS_SKIP_SMUDGE", None)
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, **kwargs)


def _checkout(config: APKSettings, package: str) -> dict | None:
    root = config.workspace_root
    root.mkdir(parents=True, exist_ok=True)
    repo = root / ".archive-repository"
    if not repo.exists():
        env = os.environ.copy()
        env["GIT_LFS_SKIP_SMUDGE"] = "1"
        subprocess.run(["git", "clone", "--no-checkout", config.archive_git_url, str(repo)],
                       env=env, check=True, capture_output=True)
    _git(repo, "fetch", "origin", "HEAD", capture_output=True)
    paths = _git(repo, "ls-tree", "-r", "--name-only", "FETCH_HEAD", "--", package,
                 capture_output=True).stdout.decode().splitlines()
    versions = [int(p.split("/")[1]) for p in paths
                if len(p.split("/")) == 3 and p.split("/")[1].isdigit()
                and p.endswith("/metadata.json")]
    if not versions:
        return None
    version = max(versions)
    prefix = f"{package}/{version}"
    metadata = json.loads(_git(repo, "show", f"FETCH_HEAD:{prefix}/metadata.json",
                               capture_output=True).stdout)
    filename = metadata["file_name"]
    digest = metadata["sha256"]
    target_dir = root / package / str(version) / digest
    target_dir.mkdir(parents=True, exist_ok=True)
    archive = target_dir / filename
    cache_hit = archive.is_file() and _sha256(archive) == digest
    if not cache_hit:
        pointer = _git(repo, "show", f"FETCH_HEAD:{prefix}/{filename}", capture_output=True).stdout
        temporary = target_dir / (filename + ".part")
        try:
            with temporary.open("wb") as out:
                _git(repo, "lfs", "smudge", f"{prefix}/{filename}", input=pointer, stdout=out)
            if _sha256(temporary) != digest:
                raise ValueError("归档文件 SHA-256 不匹配")
            temporary.replace(archive)
        finally:
            temporary.unlink(missing_ok=True)
    apk = target_dir / "app.apk"
    if filename.lower().endswith(".xapk"):
        with zipfile.ZipFile(archive) as bundle, bundle.open(metadata["identity"]["base_apk"]["member"]) as source, apk.open("wb") as out:
            shutil.copyfileobj(source, out)
    else:
        shutil.copyfile(archive, apk)
    apk_sha = _sha256(apk)
    # JADX 的缓存路径使用实际 APK 的摘要，XAPK 的摘要可能不同。
    if apk_sha != digest:
        apk_dir = root / package / str(version) / apk_sha
        apk_dir.mkdir(parents=True, exist_ok=True)
        apk.replace(apk_dir / "app.apk")
        apk = apk_dir / "app.apk"
    return {"status": "success", "package_name": package, "version_code": version,
            "local_path": str(apk.resolve()), "sha256": apk_sha,
            "archive_sha256": digest, "archive_type": metadata["artifact"]["artifact_type"],
            "cache_hit": cache_hit}


async def obtain_apk(config: APKSettings, package: str) -> dict:
    result = await asyncio.to_thread(_checkout, config, package)
    if result:
        return result
    async with Client(config.archive_mcp_url, mode="legacy", raise_exceptions=True) as client:
        response = await client.call_tool("submit_task_app", {"package": package})
        task = response.structured_content
        while task.get("ok") and task.get("state") in ("queued", "running"):
            await asyncio.sleep(5)
            response = await client.call_tool("get_task", {"task_id": task["task_id"]})
            task = response.structured_content
        if not task.get("ok") or task.get("state") != "succeeded":
            return {"status": "error", "message": "归档任务失败", "task": task}
    result = await asyncio.to_thread(_checkout, config, package)
    return result or {"status": "error", "message": "归档任务成功，但仓库中未找到安装包"}
