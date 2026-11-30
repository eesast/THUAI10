"""Trusted per-job simulation process; contestant code still runs only in containers."""

import argparse
import importlib.metadata
import json
import math
import os
import secrets
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict
from pathlib import Path

from .isolation import IsolatedPool
from .lifecycle import artifact_folder, in_competition
from .robot_contract import validate_manifest
from .settings import Settings
from .store import Store


class JobExecutor:
    def __init__(self, store, settings, source_sha256):
        self.store, self.settings = store, settings
        self.source_sha256 = source_sha256
        self.stop = threading.Event()
        self.current_attempt = None

    def cancelled(self, job_id):
        row = self.store.one("SELECT state,kind,current_attempt FROM jobs WHERE id=?", (job_id,))
        return (
            self.stop.is_set()
            or not row
            or row["state"] not in ("preparing", "running")
            or (self.current_attempt and row["current_attempt"] != self.current_attempt)
            or (row["kind"] != "official" and self.store.setting("competition_mode") == "1")
        )

    def run(self, job, image_id):
        from embodied_arena.config import MatchConfig
        from embodied_arena.display import composite
        from embodied_arena.engine import Arena

        self.current_attempt = job["current_attempt"]
        self.store.execution_attempt = self.current_attempt
        arena = pool = None
        folder = artifact_folder(self.store, job["id"], job["current_attempt"])
        folder.mkdir(parents=True, exist_ok=True)
        from .environments import runtime_settings

        runtime = runtime_settings(self.store, self.settings, job["environment"])
        diagnostics = {
            "players": [],
            "timeline": [],
            "phases": {"policy": 0.0, "physics": 0.0, "render": 0.0, "replay": 0.0, "archive": 0.0},
        }

        def save_diagnostics():
            if pool:
                import numpy as np

                diagnostics["players"] = [
                    {
                        "player": pid,
                        "transport": pool.agents[pid].transport,
                        "calls": len(values),
                        "mean_ms": round(float(np.mean(values)), 3) if values else 0,
                        "p95_ms": round(float(np.percentile(values, 95)), 3) if values else 0,
                        "max_ms": round(max(values), 3) if values else 0,
                    }
                    for pid, values in enumerate(pool.latencies)
                ]
            temp = folder / "diagnostics.tmp"
            temp.write_text(json.dumps(diagnostics), encoding="utf-8")
            temp.replace(folder / "diagnostics.json")

        start = time.monotonic()
        try:
            from .versioning import source_digest

            if source_digest() != self.source_sha256:
                raise RuntimeError("平台源代码或配置已更新，请重启服务后继续评测")
            attempt = self.store.one(
                "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
            )
            snapshot = json.loads(attempt["snapshot"])
            config = MatchConfig(**snapshot["config"])
            performance = snapshot.get("performance", {})
            expected_limits = snapshot.get("runner_limits", runtime.limits())
            current_limits = runtime.limits()
            if config.rules_version == "legacy" and "team_wall_seconds" not in expected_limits:
                current_limits.pop("team_wall_seconds", None)
            if expected_limits != current_limits:
                raise RuntimeError("本场资源限额已变化，请恢复首次运行的配置")
            for saved in snapshot["submissions"]:
                current = self.store.one(
                    "SELECT sha256 FROM submissions WHERE id=?", (saved["id"],)
                )
                if not current or current["sha256"] != saved["sha256"]:
                    raise RuntimeError("提交版本校验值与首次运行不一致")
            if self.cancelled(job["id"]):
                return
            team_mode = config.rules_version == "2.4"
            if team_mode:
                from embodied_arena.crisis_engine import CrisisArena

                arena = CrisisArena(config, cameras=True)
                for slot, team in enumerate(snapshot.get("team_roster", [])):
                    arena.referee.teams[slot]["name"] = team["name"]
            else:
                arena = Arena(config, cameras=True)
            if self.cancelled(job["id"]):
                return
            public = asdict(config)
            public.pop("seed", None)
            if team_mode:
                public.update(
                    shot_cooldown=0.8,
                    respawn_delay=6.0,
                    stun_seconds=0.0,
                    miss_damage=0.0,
                    team_count=4,
                    robots_per_team=2,
                    shield_capacity=40,
                    city_target=60,
                    failure_penalty=30,
                )
            submissions = [
                self.store.one("SELECT * FROM submissions WHERE id=?", (key,))
                for key in (
                    json.loads(job["team_submissions"])
                    if job.get("team_submissions")
                    else [job["submission_a"], job["submission_b"]]
                )
            ]
            if self.cancelled(job["id"]):
                return
            orders = [
                validate_manifest(
                    json.loads(
                        (
                            self.settings.data / "submissions" / s["id"] / "submission.json"
                        ).read_text(encoding="utf-8-sig")
                    )
                )
                for s in submissions
            ]
            pool = IsolatedPool(
                [self.settings.data / "submissions" / s["id"] for s in submissions],
                image_id,
                runtime,
                self.store.setting("installation"),
                job["id"],
                public,
                [r.home for r in arena.robots],
                cancelled=lambda: self.cancelled(job["id"]),
                joint_orders=orders,
                log_directory=folder,
            )
            if job["kind"] == "check":
                for _ in range(3):
                    pool.act(
                        [arena.observation(p) for p in range(4 if team_mode else 2)], strict=True
                    )
                submission = submissions[0]
                reports = json.loads(submission["report"])
                reports[-1] = {
                    "name": "编译与隔离运行接口",
                    "state": "passed",
                    "detail": (
                        "包内全部 Python 文件编译成功；四个团队隔离实例通过双机联合观测与三次动作检查；不代表策略完成城市任务"
                        if team_mode
                        else "包内全部 Python 文件编译成功；两个独立实例导入成功并连续 3 次返回有效动作；不代表策略能完成任务"
                    ),
                }
                followup = None
                if team_mode:
                    job["auto_practice"] = False
                with self.store.connect(write=True) as db:
                    current = db.execute(
                        "SELECT state FROM jobs WHERE id=?", (job["id"],)
                    ).fetchone()
                    if current[0] not in ("preparing", "running") or in_competition(db):
                        return
                    if job.get("auto_practice"):
                        paused = (
                            db.execute(
                                "SELECT value FROM settings WHERE key='practice_paused'"
                            ).fetchone()[0]
                            == "1"
                        )
                        active = db.execute(
                            "SELECT active FROM users WHERE id=?", (submission["user_id"],)
                        ).fetchone()[0]
                        count = db.execute(
                            "SELECT count(*) FROM jobs WHERE user_id=? AND kind='practice' AND state IN ('queued','waiting_node','preparing','running')",
                            (submission["user_id"],),
                        ).fetchone()[0]
                        if active and not paused and count < 2:
                            followup = uuid.uuid4().hex
                            db.execute(
                                "INSERT INTO jobs (id,kind,user_id,submission_a,submission_b,state,message,duration,scene,seed,created) VALUES (?,'practice',?,?,?,'queued',?,?,?,?,?)",
                                (
                                    followup,
                                    submission["user_id"],
                                    submission["id"],
                                    submission["id"],
                                    "接口检查通过，已自动加入练习队列",
                                    self.settings.practice_duration,
                                    "cyber_city",
                                    secrets.randbelow(2**31),
                                    time.time(),
                                ),
                            )
                            db.execute(
                                "UPDATE jobs SET environment=?,task_set='mixed-v1' WHERE id=?",
                                (submission["environment"], followup),
                            )
                            reports[-1]["detail"] += "；已自动加入城市练习队列"
                        else:
                            reports[-1]["detail"] += (
                                "；自动练习暂未启动，请在队列恢复或空位后手动发起"
                            )
                    db.execute(
                        "UPDATE submissions SET state='ready',report=? WHERE id=?",
                        (json.dumps(reports, ensure_ascii=False), submission["id"]),
                    )
                    db.execute(
                        "UPDATE jobs SET state='completed',message='接口检查通过，可发起练习或报名',progress=1,finished=?,result=? WHERE id=?",
                        (
                            time.time(),
                            json.dumps(
                                {
                                    "checked_calls": 3,
                                    "image_id": image_id,
                                    "followup_job_id": followup,
                                    "compiled_all_python": True,
                                }
                            ),
                            job["id"],
                        ),
                    )
                return
            frames = []
            replay_fps = (
                performance.get("official_replay_fps", self.settings.official_replay_fps)
                if job["kind"] == "official"
                else performance.get("practice_replay_fps", self.settings.replay_fps)
            )
            replay_fps = max(0.2, min(10.0, replay_fps))
            capture_interval = 1.0 / replay_fps
            frame_folder = folder / "frames"
            frame_folder.mkdir(exist_ok=True)

            def capture():
                image = composite(
                    arena, spectator=performance.get("spectator_view", self.settings.spectator_view)
                )
                image.save(
                    frame_folder / f"{len(frames):04d}.jpg",
                    quality=performance.get("jpeg_quality", self.settings.replay_jpeg_quality),
                )
                frames.append(
                    {
                        "time": round(arena.time, 3),
                        "health": [p.health for p in arena.referee.players],
                        "scores": arena.referee.result()["scores"]
                        if team_mode
                        else [p.score for p in arena.referee.players],
                        **({"city": arena.referee.result()["city"]} if team_mode else {}),
                    }
                )
                temp = folder / "replay.tmp"
                temp.write_text(
                    json.dumps(
                        {
                            "schema_version": 2 if team_mode else 1,
                            "rules_version": config.rules_version,
                            "fps": replay_fps,
                            "frames": frames,
                        }
                    ),
                    encoding="utf-8",
                )
                temp.replace(folder / "replay.json")

            capture()
            self.store.update_job(job["id"], state="running", message="仿真运行中")
            last_capture = last_update = 0.0
            for _ in range(math.ceil(config.duration / config.control_dt)):
                if self.cancelled(job["id"]):
                    return
                wall_limit = (
                    self.settings.team_wall_timeout if team_mode else self.settings.wall_timeout
                )
                if time.monotonic() - start > wall_limit:
                    raise TimeoutError(f"本局超过实际运行时间上限 {wall_limit:g} 秒")
                tick = time.monotonic()
                observations = [arena.observation(p) for p in range(4 if team_mode else 2)]
                diagnostics["phases"]["render"] += time.monotonic() - tick
                tick = time.monotonic()
                actions = pool.act(observations)
                diagnostics["phases"]["policy"] += time.monotonic() - tick
                for event in pool.events:
                    kind = event.pop("type")
                    arena.referee.event(arena.time, kind, **event)
                pool.events.clear()
                tick = time.monotonic()
                arena.step(actions)
                diagnostics["phases"]["physics"] += time.monotonic() - tick
                if arena.time - last_capture >= capture_interval - 1e-8:
                    tick = time.monotonic()
                    capture()
                    last_capture = arena.time
                    diagnostics["phases"]["replay"] += time.monotonic() - tick
                if time.monotonic() - last_update >= 1:
                    last_update = time.monotonic()
                    diagnostics["timeline"].append(
                        {
                            "time": round(arena.time, 2),
                            **{
                                f"health_{pid}": p.health
                                for pid, p in enumerate(arena.referee.players)
                            },
                            **{
                                f"score_{pid}": p.score
                                for pid, p in enumerate(arena.referee.players)
                            },
                        }
                    )
                    if team_mode:
                        diagnostics["timeline"][-1] = {
                            "time": round(arena.time, 2),
                            **{
                                f"health_{team}": min(
                                    p.health for p in arena.referee.players[team * 2 : team * 2 + 2]
                                )
                                for team in range(4)
                            },
                            **{
                                f"score_{team}": score
                                for team, score in enumerate(arena.referee.result()["scores"])
                            },
                        }
                    diagnostics["timeline"][-1].update(
                        {
                            f"latency_{pid}": round(sum(v[-50:]) / len(v[-50:]), 3) if v else 0
                            for pid, v in enumerate(pool.latencies)
                        }
                    )
                    save_diagnostics()
                    self.store.update_job(
                        job["id"],
                        progress=min(1.0, arena.time / config.duration),
                        message=f"仿真 {arena.time:.1f} / {config.duration:g} 秒",
                    )
            if frames[-1]["time"] < arena.time - 1e-8:
                capture()
            tick = time.monotonic()
            result = arena.save(folder)
            diagnostics["phases"]["archive"] += time.monotonic() - tick
            result["schema_version"] = 2 if team_mode else 1
            if team_mode:
                from .team_scoring import verify_scorecard

                scorecard = verify_scorecard(arena.referee.events, result)
                (folder / "scorecard.json").write_text(
                    json.dumps(scorecard, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            if source_digest() != self.source_sha256:
                raise RuntimeError("评测过程中平台源代码或配置发生变化，请重试")
            reproduction = {
                "schema_version": 1,
                "attempt_id": job["current_attempt"],
                "job_id": job["id"],
                "image_id": image_id,
                "environment": runtime.environment,
                "submissions": [
                    {"id": s["id"], "sha256": s["sha256"], "user_id": s["user_id"]}
                    for s in submissions
                ],
                "config": asdict(config),
                "wall_seconds": round(time.monotonic() - start, 2),
                "platform_version": importlib.metadata.version("embodied-arena"),
                "platform_source_sha256": self.source_sha256,
                "runner_limits": runtime.limits(),
                "performance": performance,
                "wire_protocol": "bounded-json-array-cache-v2",
            }
            (folder / "reproduction.json").write_text(
                json.dumps(reproduction, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            for pid, metrics in enumerate(diagnostics["players"]):
                metrics["events"] = dict(
                    __import__("collections").Counter(
                        e["type"]
                        for e in arena.referee.events
                        if (
                            e.get("player", -9) // 2 == pid if team_mode else e.get("player") == pid
                        )
                    )
                )
            diagnostics["real_time_factor"] = round(
                config.duration / max(0.001, time.monotonic() - start), 3
            )
            result.pop("seed", None)
            result["wall_seconds"] = reproduction["wall_seconds"]
            self.store.update_job(
                job["id"],
                state="completed",
                message="成绩与回放已保存",
                progress=1.0,
                finished=time.time(),
                result=result,
            )
        except Exception as error:
            if self.cancelled(job["id"]):
                return
            detail = str(error)[-4000:]
            from .operations import Operations

            try:
                Operations(self.store, self.settings).alert(
                    "job_failed", "场次 " + job["id"][:8] + " 运行失败，请查看管理员日志"
                )
            except Exception:
                pass
            (folder / "error.txt").write_text(
                traceback.format_exc(limit=8)[-16000:], encoding="utf-8"
            )
            self.store.update_job(job["id"], state="failed", message=detail, finished=time.time())
            if job["kind"] == "check":
                submission = self.store.one(
                    "SELECT report FROM submissions WHERE id=?", (job["submission_a"],)
                )
                reports = json.loads(submission["report"])
                reports[-1] = {"name": "编译与隔离运行接口", "state": "failed", "detail": detail}
                self.store.execute(
                    "UPDATE submissions SET state='check_failed',report=? WHERE id=?",
                    (json.dumps(reports, ensure_ascii=False), job["submission_a"]),
                )
        finally:
            save_diagnostics()
            if arena:
                diagnostics["event_counts"] = [
                    dict(
                        __import__("collections").Counter(
                            e["type"]
                            for e in arena.referee.events
                            if (
                                e.get("player", -9) // 2 == pid
                                if team_mode
                                else e.get("player") == pid
                            )
                        )
                    )
                    for pid in range(4 if config.rules_version == "2.4" else 2)
                ]
                save_diagnostics()
            if pool:
                for pid, agent in enumerate(pool.agents):
                    (folder / f"player-{pid}.log").write_bytes(bytes(agent.logs))
                pool.close()
            if arena:
                arena.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    values = request["settings"]
    values["data"] = Path(values["data"])
    values["available_environments"] = tuple(values["available_environments"])
    settings = Settings(**values)
    store = Store(settings.data)
    executor = JobExecutor(store, settings, request["source_sha256"])

    def parent_watch():
        # The server owns this pipe. EOF also arrives after an unclean server exit.
        os.read(sys.stdin.fileno(), 1)
        executor.stop.set()
        time.sleep(3)
        os._exit(75)

    threading.Thread(target=parent_watch, daemon=True).start()
    heartbeat_stop = threading.Event()

    def heartbeat():
        while not heartbeat_stop.wait(1):
            store.execute(
                "UPDATE job_attempts SET heartbeat=? WHERE id=? AND finished IS NULL",
                (time.time(), request["job"]["current_attempt"]),
            )

    threading.Thread(target=heartbeat, daemon=True).start()
    # This lock also prevents overlap with a briefly surviving orphan worker.
    with (settings.data / "execution.lock").open("a+b") as lock:
        lock.seek(0)
        lock.write(b"0")
        lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if executor.cancelled(request["job"]["id"]):
            return
        from .versioning import source_digest

        if source_digest() != request["source_sha256"]:
            raise RuntimeError("平台代码与固定运行版本不一致，拒绝启动仿真")
        from .queue import CompetitionQueue

        CompetitionQueue(store, settings).clean_containers()
        try:
            executor.run(request["job"], request["image_id"])
        finally:
            heartbeat_stop.set()


if __name__ == "__main__":
    main()
