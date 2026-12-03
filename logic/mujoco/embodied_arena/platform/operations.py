"""Local maintenance with scoped retention, automatic snapshots and durable alerts."""

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import closing


class Operations:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self._size_cache = (0.0, 0)
        self.controller = None
        with store.connect(write=True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY,kind TEXT,message TEXT,created REAL,resolved INTEGER DEFAULT 0)"
            )

    def alert(self, kind, message):
        with self.store.connect(write=True) as db:
            old = db.execute(
                "SELECT id FROM alerts WHERE kind=? AND message=? AND resolved=0", (kind, message)
            ).fetchone()
            if not old:
                db.execute(
                    "INSERT INTO alerts VALUES (?,?,?,?,0)",
                    (uuid.uuid4().hex, kind, message[:1000], time.time()),
                )
            db.execute(
                "DELETE FROM alerts WHERE id NOT IN (SELECT id FROM alerts ORDER BY created DESC LIMIT 1000)"
            )

    def backup(self):
        admission = (
            self.controller.admission if self.controller else __import__("contextlib").nullcontext()
        )
        with admission, self.lock:
            from .lifecycle import require_daily

            with self.store.connect() as db:
                require_daily(db)
            if self.store.one(
                "SELECT 1 AS active FROM job_attempts WHERE finished IS NULL LIMIT 1"
            ):
                from .lifecycle import ModeConflict

                raise ModeConflict("请等待当前运行释放资源后再备份")
            root = (self.settings.data / "backups").resolve()
            root.mkdir(exist_ok=True)
            target = root / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
            target.mkdir()
            (target / "IN_PROGRESS").write_text(str(time.time()), encoding="utf-8")
            # Hold a write reservation while copying immutable upload archives so
            # the database and snapshot package set represent one committed state.
            with self.store.connect(write=True) as db:
                packages = [dict(r) for r in db.execute("SELECT id,sha256 FROM submissions")]
                with (
                    closing(sqlite3.connect(self.store.path)) as source,
                    closing(sqlite3.connect(target / "arena.sqlite3")) as dest,
                ):
                    source.backup(dest)
            (target / "uploads").mkdir()
            for package in packages:
                source = self.settings.data / "uploads" / f"{package['id']}.zip"
                if source.exists():
                    shutil.copy2(source, target / "uploads" / source.name)
                else:
                    raise RuntimeError("备份缺少提交原包，快照不可用于恢复")
            # Copy only terminal jobs from the same SQLite snapshot, excluding
            # attempts whose executor has not finished releasing resources yet.
            with closing(sqlite3.connect(target / "arena.sqlite3")) as frozen:
                artifact_jobs = [
                    r[0]
                    for r in frozen.execute(
                        "SELECT id FROM jobs WHERE state IN ('completed','failed','cancelled') AND NOT EXISTS (SELECT 1 FROM job_attempts a WHERE a.job_id=jobs.id AND a.finished IS NULL)"
                    )
                ]
            from .archives import copy_artifacts, file_record

            artifacts = copy_artifacts(self.settings.data, target, artifact_jobs)
            files = [file_record(target, target / "arena.sqlite3")]
            files += [file_record(target, f) for f in (target / "uploads").glob("*.zip")]
            files += artifacts
            (target / "manifest.json").write_text(
                json.dumps(
                    {
                        "created": time.time(),
                        "packages": packages,
                        "includes": "database, original ZIPs and completed job artifacts",
                        "schema_version": 2,
                        "artifacts": artifacts,
                        "files": files,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            (target / "COMPLETE").write_text(
                hashlib.sha256((target / "manifest.json").read_bytes()).hexdigest(),
                encoding="utf-8",
            )
            from .archives import verify_snapshot

            verify_snapshot(target, incomplete=True)
            (target / "IN_PROGRESS").unlink(missing_ok=True)
            self.store.execute(
                "INSERT OR REPLACE INTO settings VALUES ('last_backup',?)", (str(time.time()),)
            )
            return target.name

    def maintain(self):
        admission = (
            self.controller.admission if self.controller else __import__("contextlib").nullcontext()
        )
        with admission, self.lock:
            from .lifecycle import require_daily

            with self.store.connect() as db:
                require_daily(db)
            return self._maintain()

    def _maintain(self):
        now = time.time()
        removed = 0
        cutoff = now - self.settings.retention_days * 86400
        for job in self.store.all(
            "SELECT id FROM jobs WHERE kind='practice' AND state IN ('completed','failed','cancelled') AND finished<? AND artifacts_expired=0 AND NOT EXISTS (SELECT 1 FROM job_attempts a WHERE a.job_id=jobs.id AND a.finished IS NULL)",
            (cutoff,),
        ):
            base = (self.settings.data / "jobs").resolve()
            folder = (base / job["id"]).resolve()
            if (
                folder.parent != base
                or len(job["id"]) != 32
                or any(c not in "0123456789abcdef" for c in job["id"])
            ):
                raise RuntimeError("拒绝清理非平台任务路径")
            if folder.exists():
                shutil.rmtree(folder)
            self.store.execute("UPDATE jobs SET artifacts_expired=1 WHERE id=?", (job["id"],))
            removed += 1
        base = (self.settings.data / "backups").resolve()
        if base.exists():
            complete = sorted(
                (
                    p
                    for p in base.iterdir()
                    if p.is_dir()
                    and re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{8}", p.name)
                    and (p / "COMPLETE").exists()
                    and not (p / "IN_PROGRESS").exists()
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for folder in complete[self.settings.backup_keep :]:
                if folder.resolve().parent != base:
                    raise RuntimeError("备份目录越界")
                shutil.rmtree(folder)
        self.store.execute("DELETE FROM sessions WHERE expires<?", (now,))
        if shutil.disk_usage(self.settings.data).free < 2 * 1024**3:
            self.alert("disk", "可用磁盘不足 2 GB，请清理或扩容")
        return {"expired_practices": removed}

    def snapshot(self):
        last = self.store.one("SELECT value FROM settings WHERE key='last_backup'")
        queue = {
            row["state"]: row["n"]
            for row in self.store.all("SELECT state,count(*) AS n FROM jobs GROUP BY state")
        }
        running = self.store.one(
            "SELECT id,kind,started,current_attempt FROM jobs WHERE state IN ('preparing','running') ORDER BY started LIMIT 1"
        )
        stale = []
        now = time.time()
        for row in self.store.all(
            "SELECT id,kind,started,state,rules_version FROM jobs WHERE state IN ('preparing','running')"
        ):
            wall_limit = (
                self.settings.team_wall_timeout
                if row["rules_version"] == "2.4"
                else self.settings.wall_timeout
            )
            if row["started"] and now - row["started"] > wall_limit + 60:
                stale.append(row)
        jobs_root = (self.settings.data / "jobs").resolve()
        if now - self._size_cache[0] > 60 and self.store.setting("competition_mode") != "1":
            artifact_bytes = (
                sum(
                    p.stat().st_size
                    for p in jobs_root.rglob("*")
                    if p.is_file() and not p.is_symlink()
                )
                if jobs_root.exists()
                else 0
            )
            self._size_cache = (now, artifact_bytes)
        else:
            artifact_bytes = self._size_cache[1]
        return {
            "last_backup": float(last["value"]) if last else None,
            "backup_keep": self.settings.backup_keep,
            "practice_retention_days": self.settings.retention_days,
            "free_gb": round(shutil.disk_usage(self.settings.data).free / 1024**3, 2),
            "queue": queue,
            "running": running,
            "stale_jobs": stale,
            "artifact_bytes": artifact_bytes,
            "backup_age_seconds": (time.time() - float(last["value"])) if last else None,
            "competition_mode": self.store.setting("competition_mode") == "1",
            "scheduler": {
                "heartbeat": self.controller.scheduler_heartbeat,
                "thread_alive": bool(self.controller.thread and self.controller.thread.is_alive()),
                "cleanup_pending": self.controller.cleanup_pending,
                "last_error": self.controller.last_error,
            }
            if self.controller
            else None,
            "active_attempts": self.store.all(
                "SELECT a.id,a.job_id,a.number,a.pid,j.state,a.started,a.heartbeat FROM job_attempts a JOIN jobs j ON j.id=a.job_id WHERE a.finished IS NULL"
            ),
            "security": {
                **self.controller.security.snapshot(),
                "findings": self.controller.security.state.get("findings", [])[:200],
            }
            if self.controller and hasattr(self.controller, "security")
            else None,
            "performance": json.loads(self.store.setting("performance"))
            if self.store.one("SELECT value FROM settings WHERE key='performance'")
            else {
                "practice_replay_fps": self.settings.replay_fps,
                "official_replay_fps": self.settings.official_replay_fps,
                "spectator_view": self.settings.spectator_view,
                "jpeg_quality": self.settings.replay_jpeg_quality,
            },
            "last_drill": json.loads(self.store.setting("last_restore_drill"))
            if self.store.one("SELECT value FROM settings WHERE key='last_restore_drill'")
            else None,
            "alerts": self.store.all(
                "SELECT * FROM alerts WHERE resolved=0 ORDER BY created DESC LIMIT 50"
            ),
        }

    def health_check(self):
        snapshot = self.snapshot()
        if snapshot["free_gb"] < self.settings.disk_warning_gb:
            self.alert("disk", "可用磁盘不足 2 GB，请清理或扩容")
        for row in snapshot["stale_jobs"]:
            self.alert("stale_job", f"场次 {row['id'][:8]} 已超过运行时限，状态为 {row['state']}")
        if (
            snapshot["backup_age_seconds"] is not None
            and snapshot["backup_age_seconds"] > self.settings.backup_interval * 2
        ):
            self.alert("backup_stale", "最近一次自动备份已超过预期周期两倍")
        for attempt in snapshot["active_attempts"]:
            age = time.time() - (attempt["heartbeat"] or attempt["started"])
            timeout = self.settings.heartbeat_timeout + (
                self.settings.init_timeout if attempt["state"] == "preparing" else 0
            )
            if age > timeout:
                self.alert(
                    "heartbeat", f"运行 {attempt['job_id'][:8]} 的执行心跳异常，已交由调度器处理"
                )
            if (
                age > timeout
                and self.controller
                and not self.controller.process
                and not self.controller.cleanup_pending
            ):
                self.alert("orphan", f"运行 {attempt['job_id'][:8]} 的执行记录没有对应的受管进程")
        return snapshot

    def backups(self):
        root = self.settings.data / "backups"
        if not root.exists():
            return []
        result = []
        for path in sorted(root.iterdir(), reverse=True):
            if (
                not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{8}", path.name)
                or not path.is_dir()
                or path.is_symlink()
            ):
                continue
            try:
                manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
                result.append(
                    {
                        "name": path.name,
                        "created": manifest["created"],
                        "complete": (path / "COMPLETE").exists()
                        and not (path / "IN_PROGRESS").exists(),
                        "artifacts": len(manifest.get("artifacts", [])),
                        "bytes": sum(f["size"] for f in manifest.get("files", [])),
                    }
                )
            except (OSError, ValueError, KeyError):
                result.append({"name": path.name, "complete": False})
        return result

    def drill(self, name):
        import tempfile

        from .archives import restore, verify_snapshot
        from .lifecycle import ModeConflict, require_daily

        if not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{8}", name):
            raise ModeConflict("无效快照名称")
        admission = (
            self.controller.admission if self.controller else __import__("contextlib").nullcontext()
        )
        with admission, self.lock:
            with self.store.connect() as db:
                require_daily(db)
            if self.store.one(
                "SELECT 1 AS active FROM job_attempts WHERE finished IS NULL LIMIT 1"
            ):
                raise ModeConflict("请在执行位置空闲时进行恢复演练")
            source = self.settings.data / "backups" / name
            manifest = verify_snapshot(source)
            drill_root = self.settings.data / "restore-drills"
            drill_root.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=drill_root) as scratch:
                destination = __import__("pathlib").Path(scratch) / "restored"
                result = restore(source, destination)
                from .archives import sha256

                for item in manifest.get("artifacts", []):
                    if sha256(destination / item["path"]) != item["sha256"]:
                        raise RuntimeError("恢复演练产物校验失败")
                with closing(sqlite3.connect(destination / "arena.sqlite3")) as db:
                    if db.execute("SELECT count(*) FROM sessions").fetchone()[0] != 0:
                        raise RuntimeError("恢复演练没有撤销旧会话")
                result.pop("data", None)
                result.update(snapshot=name, verified=True, finished=time.time())
            self.store.execute(
                "INSERT OR REPLACE INTO settings VALUES ('last_restore_drill',?)",
                (json.dumps(result),),
            )
            return result

    def start(self):
        def run():
            while not self.stop.is_set():
                try:
                    self.health_check()
                    if self.store.setting("competition_mode") == "1":
                        self.stop.wait(5)
                        continue
                    last = self.store.one("SELECT value FROM settings WHERE key='last_backup'")
                    if (
                        not last
                        or time.time() - float(last["value"]) > self.settings.backup_interval
                    ):
                        self.backup()
                    self.maintain()
                except Exception as error:
                    self.alert("maintenance", str(error))
                self.stop.wait(60)

        self.thread = threading.Thread(target=run, name="arena-maintenance", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=20)
