"""Competition, debugging and operations endpoints using the portal's existing permissions."""

import json
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .competition import schedule, standings
from .lifecycle import ModeConflict, artifact_folder, cancel_job, require_daily, set_mode


class TournamentInput(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    users: list[str] = Field(min_length=2, max_length=16)
    rounds: int = Field(default=2, ge=1, le=5)
    duration: float = Field(default=60, ge=1, le=120)
    scene: Literal["room", "cyber_city"] = "cyber_city"


class CompetitionModeInput(BaseModel):
    enabled: bool


class SnapshotInput(BaseModel):
    name: str


class PerformanceInput(BaseModel):
    practice_replay_fps: float = Field(default=2, ge=0.2, le=10)
    official_replay_fps: float = Field(default=1, ge=0.2, le=10)
    spectator_view: bool = True
    jpeg_quality: int = Field(default=76, ge=40, le=95)


class EnvironmentInput(BaseModel):
    environment: str


def install(
    app, store, settings, controller, ops, catalog, actor, administrator, job_for, public_job
):
    @app.post("/api/admin/competition-mode")
    def competition_mode(body: CompetitionModeInput, user=Depends(administrator)):
        with controller.admission, ops.lock:
            if body.enabled and (
                controller.security.state["state"] == "running"
                or catalog.building
                or app.state.deployer.snapshot()["state"] == "running"
            ):
                raise ModeConflict("请等待环境部署完成后再开始比赛")
            if not body.enabled and (controller.process or controller.cleanup_pending):
                raise ModeConflict("正在结束执行进程和释放资源，请稍后结束比赛模式")
            with store.connect(write=True) as db:
                cancelled = set_mode(db, body.enabled, user["id"])
        controller.wake.set()
        return {"competition_mode": body.enabled, "cancelled_jobs": cancelled}

    @app.get("/api/admin/competition-mode/events")
    def mode_events(user=Depends(administrator)):
        return store.all("SELECT * FROM mode_events ORDER BY created DESC LIMIT 100")

    @app.get("/api/jobs/{identifier}/attempts")
    def attempts(identifier: str, user=Depends(actor)):
        job_for(identifier, user)
        rows = store.all("SELECT * FROM job_attempts WHERE job_id=? ORDER BY number", (identifier,))
        for row in rows:
            row["snapshot"] = json.loads(row["snapshot"])
            if user["role"] != "admin":
                for key in ("snapshot", "pid", "exit_code"):
                    row.pop(key, None)
                row["message"] = {
                    "completed": "运行完成",
                    "failed": "运行失败，请查看自己的策略日志或联系管理员",
                    "interrupted": "服务中断，已记录",
                    "cancelled": "任务已取消，不会自动恢复",
                }.get(row["state"], "运行中")
        return {"schema_version": 1, "attempts": rows}

    @app.get("/api/jobs/{identifier}/history")
    def history(identifier: str, user=Depends(actor)):
        job = job_for(identifier, user)
        rows = store.all(
            "SELECT id,from_state,to_state,message,created FROM job_state_events WHERE job_id=? ORDER BY id",
            (identifier,),
        )
        if user["role"] != "admin" and job["kind"] == "official":
            rows = [
                {
                    "id": row["id"],
                    "from_state": row["from_state"],
                    "to_state": row["to_state"],
                    "created": row["created"],
                }
                for row in rows
            ]
        return {"schema_version": 1, "job_id": identifier, "events": rows}

    @app.get("/api/jobs/{identifier}/attempts/{attempt_id}/logs/{player}")
    def attempt_log(identifier: str, attempt_id: str, player: int, user=Depends(actor)):
        job = job_for(identifier, user)
        from .team_api import participants

        owners = (
            [p["user_id"] for p in participants(store, job)]
            if job.get("team_submissions")
            else [job["player_a"], job["player_b"]]
        )
        if player not in range(len(owners)) or (
            user["role"] != "admin" and owners[player] != user["id"]
        ):
            raise HTTPException(404, "找不到日志")
        if not store.one(
            "SELECT id FROM job_attempts WHERE id=? AND job_id=?", (attempt_id, identifier)
        ):
            raise HTTPException(404, "找不到运行记录")
        path = artifact_folder(store, identifier, attempt_id) / f"player-{player}.log"
        return {
            "text": path.read_text(encoding="utf-8", errors="replace")[-32768:]
            if path.exists()
            else "本次运行尚未产生策略日志"
        }

    @app.get("/api/admin/jobs/{identifier}/attempts/{attempt_id}/executor-log")
    def executor_log(identifier: str, attempt_id: str, user=Depends(administrator)):
        job_for(identifier, user)
        if not store.one(
            "SELECT id FROM job_attempts WHERE id=? AND job_id=?", (attempt_id, identifier)
        ):
            raise HTTPException(404, "找不到运行记录")
        path = artifact_folder(store, identifier, attempt_id) / "executor.log"
        return {
            "text": path.read_text(encoding="utf-8", errors="replace")[-32768:]
            if path.exists()
            else "尚无执行日志"
        }

    @app.get("/api/tournaments")
    def tournaments(user=Depends(actor)):
        rows = store.all(
            "SELECT * FROM tournaments"
            + ("" if user["role"] == "admin" else " WHERE published=1")
            + " ORDER BY created DESC"
        )
        return [{**row, "standings": standings(store, row["id"])} for row in rows]

    @app.post("/api/admin/tournaments")
    def create(body: TournamentInput, user=Depends(administrator)):
        with controller.admission, ops.lock:
            if (
                controller.security.state["state"] == "running"
                or catalog.building
                or app.state.deployer.snapshot()["state"] == "running"
            ):
                raise ModeConflict("请等待环境部署完成后再开始比赛")
            try:
                identifier = schedule(
                    store, user["id"], body.name, body.scene, body.duration, body.rounds, body.users
                )
            except ValueError as error:
                raise HTTPException(400, str(error)) from None
            controller.wake.set()
            return {"id": identifier, "standings": standings(store, identifier)}

    @app.post("/api/admin/tournaments/{identifier}/publish")
    def publish(identifier: str, user=Depends(administrator)):
        summary = standings(store, identifier)
        if not summary["total"] or summary["completed"] != summary["total"]:
            raise HTTPException(409, "所有场次完成后才可发布总榜；失败场次请先重试")
        with store.connect(write=True) as db:
            db.execute("UPDATE tournaments SET published=1 WHERE id=?", (identifier,))
            db.execute("UPDATE jobs SET published=1 WHERE tournament_id=?", (identifier,))
        return {"ok": True}

    @app.get("/api/runtimes")
    def runtimes(user=Depends(actor)):
        return catalog.list()

    @app.post("/api/admin/runtimes")
    def publish_runtime(body: EnvironmentInput, user=Depends(administrator)):
        with controller.admission, ops.lock:
            if (
                controller.security.state["state"] == "running"
                or store.setting("competition_mode") == "1"
            ):
                raise ModeConflict("正式比赛期间不能部署运行环境")
            if app.state.deployer.snapshot()["state"] == "running":
                raise HTTPException(409, "基础环境正在部署，请等待完成")
            if store.one("SELECT count(*) AS n FROM jobs WHERE state IN ('preparing','running')")[
                "n"
            ]:
                raise HTTPException(409, "请等待当前场次结束后准备环境")
            try:
                catalog.publish(body.environment)
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            return catalog.list()

    @app.get("/api/admin/operations")
    def operations(user=Depends(administrator)):
        return ops.snapshot()

    @app.get("/api/admin/backups")
    def backups(user=Depends(administrator)):
        return ops.backups()

    @app.post("/api/admin/restore-drill")
    async def restore_drill(body: SnapshotInput, user=Depends(administrator)):
        try:
            return await run_in_threadpool(ops.drill, body.name)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/admin/security")
    def audit_security(body: EnvironmentInput, user=Depends(administrator)):
        with controller.admission, ops.lock:
            require_daily_mode = store.setting("competition_mode") == "1"
            if (
                require_daily_mode
                or controller.process
                or controller.cleanup_pending
                or catalog.building
                or app.state.deployer.snapshot()["state"] == "running"
            ):
                raise ModeConflict("请在日常模式且执行位置空闲时进行安全检查")
            controller.deploying.set()
            try:
                return controller.security.start(body.environment)
            except BaseException:
                controller.deploying.clear()
                raise

    @app.get("/api/admin/security")
    def security_report(environment: str | None = None, user=Depends(administrator)):
        if environment and not store.one("SELECT 1 FROM environments WHERE id=?", (environment,)):
            raise HTTPException(404, "运行环境不存在")
        return controller.security.snapshot(environment)

    @app.post("/api/admin/performance")
    def performance(body: PerformanceInput, user=Depends(administrator)):
        with controller.admission, ops.lock, store.connect(write=True) as db:
            require_daily(db)
            if (
                controller.process
                or db.execute(
                    "SELECT 1 FROM job_attempts WHERE finished IS NULL LIMIT 1"
                ).fetchone()
            ):
                raise ModeConflict("请等待当前执行结束后修改回放设置")
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES ('performance',?)",
                (json.dumps(body.model_dump()),),
            )
        return body.model_dump()

    @app.get("/api/admin/runs")
    def runs(
        state: str = "",
        kind: str = "",
        tournament_id: str = "",
        submission_id: str = "",
        reason: str = "",
        attempt_number: int | None = None,
        page: int = 1,
        user=Depends(administrator),
    ):
        if page < 1 or page > 100000 or (attempt_number is not None and attempt_number < 1):
            raise HTTPException(400, "无效页码或运行次数")
        clauses, values = [], []
        for column, value in (
            ("j.state", state),
            ("j.kind", kind),
            ("j.tournament_id", tournament_id),
            ("a.reason", reason),
            ("a.number", attempt_number),
        ):
            if value not in ("", None):
                clauses.append(column + "=?")
                values.append(value)
        if submission_id:
            clauses.append("(j.submission_a=? OR j.submission_b=?)")
            values.extend((submission_id, submission_id))
        sql = " FROM jobs j LEFT JOIN job_attempts a ON a.job_id=j.id" + (
            " WHERE " + " AND ".join(clauses) if clauses else ""
        )
        total = store.one("SELECT count(*) AS n" + sql, values)["n"]
        rows = store.all(
            "SELECT j.id AS job_id,j.kind,j.state AS job_state,j.tournament_id,j.submission_a,j.submission_b,a.id,a.number,a.state,a.reason,a.started,a.finished,a.heartbeat,a.exit_code"
            + sql
            + " ORDER BY COALESCE(a.started,j.created) DESC,j.id LIMIT 50 OFFSET ?",
            (*values, (page - 1) * 50),
        )
        return {"page": page, "total": total, "rows": rows}

    @app.post("/api/admin/jobs/{identifier}/terminate")
    def terminate(identifier: str, user=Depends(administrator)):
        job_for(identifier, user)
        with store.connect(write=True) as db:
            cancel_job(db, identifier, "管理员手动终止，不会自动重试")
        controller.wake.set()
        return {"cancelled": True, "resource_release_pending": bool(controller.process)}

    @app.post("/api/admin/backup")
    async def backup(user=Depends(administrator)):
        return {"snapshot": await run_in_threadpool(ops.backup)}

    @app.post("/api/admin/maintenance")
    async def maintenance(user=Depends(administrator)):
        return await run_in_threadpool(ops.maintain)

    @app.post("/api/admin/alerts/{identifier}/resolve")
    def resolve(identifier: str, user=Depends(administrator)):
        store.execute("UPDATE alerts SET resolved=1 WHERE id=?", (identifier,))
        return {"ok": True}

    @app.post("/api/jobs/{identifier}/retry")
    def retry(identifier: str, user=Depends(actor)):
        with controller.admission, ops.lock:
            job = job_for(identifier, user)
            if job["kind"] == "official" and user["role"] != "admin":
                raise HTTPException(403, "正式比赛只能由管理员重试")
            with store.connect(write=True) as db:
                if job["kind"] != "official":
                    require_daily(db)
                if db.execute(
                    "SELECT 1 FROM job_attempts WHERE job_id=? AND finished IS NULL", (identifier,)
                ).fetchone():
                    raise ModeConflict("上次运行正在退出，请等待资源释放后再重试")
                if job["kind"] == "official" and (
                    controller.security.state["state"] == "running"
                    or catalog.building
                    or app.state.deployer.snapshot()["state"] == "running"
                ):
                    raise ModeConflict("请等待环境部署完成后再开始比赛")
                current = db.execute(
                    "SELECT state,attempts FROM jobs WHERE id=?", (identifier,)
                ).fetchone()
                if current["state"] not in ("failed", "cancelled") or current["attempts"] >= 5:
                    raise HTTPException(409, "仅可重试中断或失败的场次，最多五次")
                db.execute(
                    "UPDATE jobs SET state='queued',message='按原版本、种子与出生位置重新运行',progress=0,result=NULL,started=NULL,finished=NULL,artifacts_expired=0,attempts=attempts+1 WHERE id=?",
                    (identifier,),
                )
                if job["kind"] == "official":
                    set_mode(db, True, user["id"])
                if job["kind"] == "check":
                    db.execute(
                        "UPDATE submissions SET state='waiting_check' WHERE id=?",
                        (job["submission_a"],),
                    )
            controller.wake.set()
            return {"id": identifier}

    @app.get("/api/jobs/{identifier}/diagnostics")
    def diagnostics(identifier: str, user=Depends(actor)):
        job = job_for(identifier, user)
        path = artifact_folder(store, identifier) / "diagnostics.json"
        if not path.exists():
            return {"players": [], "timeline": [], "message": "运行开始后生成，刷新可查看"}
        data = json.loads(path.read_text(encoding="utf-8"))
        # Detailed timing belongs to the owner, while published scores remain public.
        from .team_api import participants

        owners = (
            [p["user_id"] for p in participants(store, job)]
            if job.get("team_submissions")
            else [job["player_a"], job["player_b"]]
        )
        allowed = [
            p for p, owner in enumerate(owners) if user["role"] == "admin" or owner == user["id"]
        ]
        data["players"] = [p for p in data.get("players", []) if p["player"] in allowed]
        data["timeline"] = [
            {
                k: v
                for k, v in row.items()
                if k == "time" or any(k.endswith("_" + str(p)) for p in allowed)
            }
            for row in data.get("timeline", [])
        ]
        return data

    @app.get("/api/compare")
    def compare(first: str, second: str, user=Depends(actor)):
        jobs = [job_for(key, user) for key in (first, second)]
        output = []
        for job in jobs:
            from .team_api import participants

            owners = (
                [p["user_id"] for p in participants(store, job)]
                if job.get("team_submissions")
                else [job["player_a"], job["player_b"]]
            )
            allowed = [
                p
                for p, owner in enumerate(owners)
                if user["role"] == "admin" or owner == user["id"]
            ]
            if not allowed:
                raise HTTPException(404, "只能比较自己的运行结果")
            result = json.loads(job["result"]) if job["result"] else {}
            for pid in allowed:
                output.append(
                    {
                        "job": job["id"],
                        "player": pid,
                        "state": job["state"],
                        "scene": job["scene"],
                        "score": result.get("scores", [None, None])[pid],
                        "health": (
                            min(result.get("health", [0] * 8)[pid * 2 : pid * 2 + 2])
                            if job.get("rules_version") == "2.4"
                            else result.get("health", [None, None])[pid]
                        ),
                        "wall_seconds": result.get("wall_seconds"),
                        "duration": job["duration"],
                    }
                )
        return output
