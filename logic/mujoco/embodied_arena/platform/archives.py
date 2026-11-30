"""Checksummed, path-safe snapshots and atomic restoration into fresh directories."""

import hashlib
import json
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path, PurePosixPath


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def safe_file(root, relative):
    parts = PurePosixPath(relative).parts
    if (
        not parts
        or relative.startswith("/")
        or "\\" in relative
        or any(p in (".", "..") or ":" in p for p in parts)
    ):
        raise ValueError("快照文件路径无效")
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("快照文件路径越界")
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
            raise ValueError("快照文件不允许链接")
    return path


def file_record(root, path):
    return {
        "path": path.relative_to(root).as_posix(),
        "size": path.stat().st_size,
        "sha256": sha256(path),
    }


def copy_artifacts(source_root, destination, job_ids):
    records = []
    for job_id in job_ids:
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ValueError("无效场次路径")
        base = safe_file(source_root, f"jobs/{job_id}")
        if not base.exists():
            continue
        for path in base.rglob("*"):
            relative = path.relative_to(source_root).as_posix()
            safe_file(source_root, relative)
            if not path.is_file():
                continue
            target = safe_file(destination, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            record = file_record(destination, target)
            record["job_id"] = job_id
            records.append(record)
    return records


def verify_snapshot(snapshot, incomplete=False):
    snapshot = Path(snapshot).resolve()
    manifest_path = safe_file(snapshot, "manifest.json")
    if not (snapshot / "COMPLETE").is_file() or (
        (snapshot / "IN_PROGRESS").exists() and not incomplete
    ):
        raise ValueError("快照尚未完成")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version", 1) >= 2:
        if (snapshot / "COMPLETE").read_text().strip() != sha256(manifest_path):
            raise ValueError("快照清单校验失败")
        seen = set()
        for item in manifest["files"]:
            if item["path"] in seen:
                raise ValueError("快照存在重复文件")
            seen.add(item["path"])
            path = safe_file(snapshot, item["path"])
            if (
                not path.is_file()
                or path.stat().st_size != item["size"]
                or sha256(path) != item["sha256"]
            ):
                raise ValueError("快照文件校验失败: " + item["path"])
        if "arena.sqlite3" not in seen:
            raise ValueError("快照缺少数据库")
        if any(item["path"] not in seen for item in manifest.get("artifacts", [])):
            raise ValueError("产物未包含在文件校验清单中")
    for package in manifest["packages"]:
        if not re.fullmatch(r"[0-9a-f]{32}", package["id"]):
            raise ValueError("无效提交路径")
        archive = safe_file(snapshot, f"uploads/{package['id']}.zip")
        if sha256(archive) != package["sha256"]:
            raise ValueError("提交包校验失败")
    with closing(
        sqlite3.connect(f"file:{(snapshot / 'arena.sqlite3').as_posix()}?mode=ro", uri=True)
    ) as db:
        if (
            db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchall()
        ):
            raise ValueError("快照数据库校验失败")
        if set(db.execute("SELECT id,sha256 FROM submissions")) != {
            (p["id"], p["sha256"]) for p in manifest["packages"]
        }:
            raise ValueError("快照数据库与提交清单不一致")
    return manifest


def restore(snapshot, destination):
    from .packages import inspect_package
    from .settings import Settings

    snapshot, destination = Path(snapshot).resolve(), Path(destination).resolve()
    if destination.exists():
        raise ValueError("恢复目标必须是全新目录")
    manifest = verify_snapshot(snapshot)
    stage = destination.with_name(destination.name + ".restoring-" + uuid.uuid4().hex)
    stage.mkdir(parents=True, exist_ok=False)
    try:
        shutil.copy2(snapshot / "arena.sqlite3", stage / "arena.sqlite3")
        artifact_jobs = {item["job_id"] for item in manifest.get("artifacts", [])}
        with closing(sqlite3.connect(stage / "arena.sqlite3")) as db, db:
            environments = tuple(r[0] for r in db.execute("SELECT id FROM environments"))
            statuses = dict(db.execute("SELECT id,state FROM submissions"))
            db.execute("DELETE FROM sessions")
            db.execute("UPDATE settings SET value=? WHERE key='installation'", (uuid.uuid4().hex,))
            db.execute(
                "UPDATE jobs SET artifacts_expired=1 WHERE state IN ('completed','failed','cancelled')"
            )
            for job_id in artifact_jobs:
                db.execute("UPDATE jobs SET artifacts_expired=0 WHERE id=?", (job_id,))
        (stage / "uploads").mkdir()
        for package in manifest["packages"]:
            identifier = package["id"]
            source = snapshot / "uploads" / f"{identifier}.zip"
            shutil.copy2(source, stage / "uploads" / source.name)
            if statuses[identifier] != "static_failed":
                inspect_package(
                    source,
                    stage / "submissions" / identifier,
                    Settings(data=stage, available_environments=environments),
                )
        for item in manifest.get("artifacts", []):
            relative = item["path"]
            if not relative.startswith("jobs/"):
                raise ValueError("产物清单必须指向 jobs 目录")
            target = safe_file(stage, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(safe_file(snapshot, relative), target)
        # Windows scanners can briefly hold newly extracted files open. Keep
        # the atomic publish, and retry only recognized sharing/access errors.
        for attempt in range(11):
            try:
                stage.rename(destination)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 10:
                    raise
                time.sleep(0.2)
    except BaseException:
        # stage was created here and remains a sibling of the user-selected target.
        if stage.parent == destination.parent and stage.name.startswith(
            destination.name + ".restoring-"
        ):
            shutil.rmtree(stage)
        raise
    return {
        "data": str(destination),
        "submissions": len(manifest["packages"]),
        "sessions_revoked": True,
        "replays_restored": bool(manifest.get("artifacts")),
        "artifacts": len(manifest.get("artifacts", [])),
    }
