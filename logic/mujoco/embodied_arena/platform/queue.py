"""Single-slot scheduler supervising an independent simulation process per attempt."""

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import asdict
from pathlib import Path

from embodied_arena.config import ROOT

from .isolation import docker, probe
from .lifecycle import artifact_folder, claim, finish, recover


class CompetitionQueue:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        from .versioning import source_digest

        self.source_sha256 = source_digest()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.deploying = threading.Event()
        self.admission = threading.RLock()
        self.inspections = set()
        self.thread = None
        self.process = None
        self.cleanup_pending = False
        self.pending_finish = None
        self.node = {
            "ready": False,
            "environment": settings.environment,
            "message": "正在检测执行环境…",
            "gpu": False,
        }
        self.nodes = {}
        self.node_checked = 0.0
        self.scheduler_heartbeat = None
        self.last_error = None

    def refresh(self):
        from .environments import runtime_settings

        nodes = {}
        for row in self.store.all("SELECT id FROM environments"):
            runtime = runtime_settings(self.store, self.settings, row["id"])
            node = probe(runtime)
            if node.get("ready"):
                key = "image:" + row["id"]
                with self.store.connect(write=True) as db:
                    db.execute(
                        "INSERT OR IGNORE INTO settings VALUES (?,?)", (key, node["image_id"])
                    )
                    pinned = db.execute(
                        "SELECT value FROM settings WHERE key=?", (key,)
                    ).fetchone()[0]
                if node["image_id"] != pinned:
                    node = {
                        **node,
                        "ready": False,
                        "message": "镜像摘要变化，请恢复已固定的运行环境",
                    }
            if node.get("ready"):
                self.store.execute(
                    "UPDATE environments SET image_id=?,status=? WHERE id=?",
                    (node["image_id"], node["message"], row["id"]),
                )
            nodes[row["id"]] = node
        self.nodes = nodes
        self.node = nodes.get(self.settings.environment, {"ready": False, "message": "环境未发布"})
        self.node_checked = time.monotonic()
        return self.node

    def start(self):
        recover(self.store)
        self.thread = threading.Thread(target=self.loop, name="arena-queue", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=40)
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=5)

    def clean_containers(self):
        filters = [
            "--filter",
            f"label=org.thuai10.mujoco.installation={self.store.setting('installation')}",
        ]
        result = docker(["ps", "-aq", *filters], timeout=8)
        if result.returncode:
            raise RuntimeError("执行引擎不可用，无法确认旧策略已停止；保留队列等待恢复")
        for container in result.stdout.split():
            if not re.fullmatch(r"[0-9a-f]{12,64}", container):
                raise RuntimeError("执行引擎返回无效容器标识")
            removed = docker(["rm", "-f", container], timeout=8)
            if removed.returncode:
                raise RuntimeError("旧策略容器尚未释放，暂停启动下一局")
        remaining = docker(["ps", "-aq", *filters], timeout=8)
        if remaining.returncode or remaining.stdout.strip():
            raise RuntimeError("尚未确认旧策略容器释放，暂停启动下一局")

    def loop(self):
        self.cleanup_pending = True
        while not self.stop.is_set():
            self.scheduler_heartbeat = time.time()
            try:
                if self.cleanup_pending:
                    self.clean_containers()
                    self.cleanup_pending = False
                    if self.pending_finish:
                        finish(self.store, *self.pending_finish)
                        self.pending_finish = None
                if time.monotonic() - self.node_checked > 15:
                    self.refresh()
                if not self.deploying.is_set():
                    available = {
                        key: node["image_id"]
                        for key, node in self.nodes.items()
                        if node.get("ready")
                    }
                    with self.admission:
                        job = (
                            None
                            if self.inspections
                            else claim(self.store, available, self.source_sha256, self.settings)
                        )
                    if job:
                        self.run(job, job["image_id"])
                        continue
                for name, node in self.nodes.items():
                    if not node.get("ready"):
                        self.store.execute(
                            "UPDATE jobs SET state='waiting_node',message=? WHERE environment=? AND state='queued'",
                            (node["message"], name),
                        )
            except Exception as error:
                self.last_error = str(error)[-1000:]
                from .operations import Operations

                Operations(self.store, self.settings).alert("scheduler", self.last_error)
                with (self.settings.data / "worker-errors.log").open("a", encoding="utf-8") as log:
                    log.write(traceback.format_exc(limit=6)[-8000:] + "\n")
            self.wake.wait(2)
            self.wake.clear()

    def cancelled(self, job_id):
        row = self.store.one("SELECT state FROM jobs WHERE id=?", (job_id,))
        return self.stop.is_set() or not row or row["state"] == "cancelled"

    def run(self, job, image_id):
        folder = artifact_folder(self.store, job["id"], job["current_attempt"])
        folder.mkdir(parents=True, exist_ok=True)
        values = asdict(self.settings)
        values["data"] = str(self.settings.data.resolve())
        request = folder / "execution.json"
        snapshot = json.loads(
            self.store.one(
                "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
            )["snapshot"]
        )
        request.write_text(
            json.dumps(
                {
                    "settings": values,
                    "job": job,
                    "source_sha256": snapshot["source_sha256"],
                    "image_id": image_id,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        process = None
        reason = ""
        try:
            if self.cancelled(job["id"]):
                return
            python = sys.executable
            if python.lower().endswith("pythonw.exe"):
                python = str(Path(python).with_name("python.exe"))
            with (folder / "executor.log").open("wb") as log:
                process = subprocess.Popen(
                    [python, "-m", "embodied_arena.platform.execution", str(request.resolve())],
                    cwd=ROOT,
                    stdin=subprocess.PIPE,
                    stdout=log,
                    stderr=log,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)},
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.process = process
                self.store.execute(
                    "UPDATE job_attempts SET pid=?,state='running' WHERE id=?",
                    (process.pid, job["current_attempt"]),
                )
                started = time.monotonic()
                while process.poll() is None:
                    self.scheduler_heartbeat = time.time()
                    attempt = self.store.one(
                        "SELECT a.heartbeat,j.state FROM job_attempts a JOIN jobs j ON j.current_attempt=a.id WHERE a.id=?",
                        (job["current_attempt"],),
                    )
                    stale_heartbeat = time.monotonic() - started > (
                        self.settings.init_timeout + self.settings.heartbeat_timeout
                        if attempt["state"] == "preparing"
                        else self.settings.heartbeat_timeout
                    ) and (
                        not attempt["heartbeat"]
                        or time.time() - attempt["heartbeat"] > self.settings.heartbeat_timeout
                    )
                    if (
                        self.cancelled(job["id"])
                        or stale_heartbeat
                        or time.monotonic() - started
                        > (
                            self.settings.team_wall_timeout
                            if job.get("rules_version") == "2.4"
                            else self.settings.wall_timeout
                        )
                        + 30
                    ):
                        reason = (
                            "service_shutdown"
                            if self.stop.is_set()
                            else "cancelled"
                            if self.cancelled(job["id"])
                            else "heartbeat_timeout"
                            if stale_heartbeat
                            else "wall_timeout"
                        )
                        process.stdin.close()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
                        break
                    self.stop.wait(0.1)
        except Exception:
            reason = "executor_start_failed"
            with (folder / "executor.log").open("a", encoding="utf-8") as log:
                log.write(traceback.format_exc(limit=6))
            raise
        finally:
            if process:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
            self.process = None
            self.cleanup_pending = True
            try:
                self.clean_containers()
                self.cleanup_pending = False
            except Exception:
                self.pending_finish = (job["id"], reason, process.returncode if process else None)
                raise
            if not self.stop.is_set() or self.store.one(
                "SELECT state FROM jobs WHERE id=?", (job["id"],)
            )["state"] in ("completed", "failed", "cancelled"):
                finish(self.store, job["id"], reason, process.returncode if process else None)
