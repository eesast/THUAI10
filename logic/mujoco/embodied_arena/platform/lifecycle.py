"""Durable competition mode, atomic job ownership and immutable run history."""

import json
import re
import time
import uuid
from dataclasses import asdict, replace

from embodied_arena.config import MatchConfig

ACTIVE = ("queued", "waiting_node", "preparing", "running")


class ModeConflict(ValueError):
    pass


def initialize(db):
    db.execute("INSERT OR IGNORE INTO settings VALUES ('competition_mode','0')")
    columns = {r[1] for r in db.execute("PRAGMA table_info(jobs)")}
    if "current_attempt" not in columns:
        db.execute("ALTER TABLE jobs ADD COLUMN current_attempt TEXT")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS job_attempts (
            id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
            number INTEGER NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '', started REAL NOT NULL, finished REAL,
            pid INTEGER, exit_code INTEGER, snapshot TEXT NOT NULL,
            UNIQUE(job_id,number));
        CREATE TABLE IF NOT EXISTS mode_events (
            id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, actor TEXT NOT NULL,
            created REAL NOT NULL, cancelled_jobs TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_state_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id),
            from_state TEXT, to_state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
            created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS job_state_events_job ON job_state_events(job_id, id);
        CREATE TABLE IF NOT EXISTS job_state_edges (from_state TEXT NOT NULL,to_state TEXT NOT NULL,PRIMARY KEY(from_state,to_state));
        INSERT OR IGNORE INTO job_state_edges VALUES
            ('queued','waiting_node'),('queued','preparing'),('queued','cancelled'),('queued','failed'),
            ('waiting_node','queued'),('waiting_node','preparing'),('waiting_node','cancelled'),('waiting_node','failed'),
            ('preparing','running'),('preparing','completed'),('preparing','cancelled'),('preparing','failed'),('preparing','queued'),
            ('running','completed'),('running','cancelled'),('running','failed'),('running','queued'),
            ('failed','queued'),('cancelled','queued');
        CREATE TRIGGER IF NOT EXISTS validate_job_state
        BEFORE UPDATE OF state ON jobs
        WHEN OLD.state != NEW.state AND NOT EXISTS(SELECT 1 FROM job_state_edges WHERE from_state=OLD.state AND to_state=NEW.state)
        BEGIN SELECT RAISE(ABORT,'Invalid job state transition'); END;
        CREATE TRIGGER IF NOT EXISTS validate_job_initial_state
        BEFORE INSERT ON jobs WHEN NEW.state NOT IN ('queued','waiting_node')
        BEGIN SELECT RAISE(ABORT,'Invalid initial job state'); END;
        CREATE TRIGGER IF NOT EXISTS audit_job_creation AFTER INSERT ON jobs
        BEGIN INSERT INTO job_state_events(job_id,from_state,to_state,message,created)
            VALUES(NEW.id,NULL,NEW.state,NEW.message,strftime('%s','now')); END;

        CREATE TRIGGER IF NOT EXISTS protect_job_state_event_updates BEFORE UPDATE ON job_state_events
        BEGIN SELECT RAISE(ABORT,'State history is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS protect_job_state_event_deletes BEFORE DELETE ON job_state_events
        BEGIN SELECT RAISE(ABORT,'State history is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_job_state_changes
        AFTER UPDATE OF state ON jobs
        WHEN OLD.state IS NOT NEW.state
        BEGIN
            INSERT INTO job_state_events(job_id,from_state,to_state,message,created)
            VALUES(OLD.id,OLD.state,NEW.state,NEW.message,strftime('%s','now'));
        END;
    """)

    db.execute(
        "INSERT INTO job_state_events(job_id,from_state,to_state,message,created) SELECT id,NULL,state,'历史状态基线',created FROM jobs WHERE NOT EXISTS (SELECT 1 FROM job_state_events WHERE job_id=jobs.id)"
    )
    attempt_columns = {row[1] for row in db.execute("PRAGMA table_info(job_attempts)")}
    if "heartbeat" not in attempt_columns:
        db.execute("ALTER TABLE job_attempts ADD COLUMN heartbeat REAL")


def in_competition(db):
    return (
        db.execute("SELECT value FROM settings WHERE key='competition_mode'").fetchone()[0] == "1"
    )


def require_daily(db):
    if in_competition(db):
        raise ModeConflict("正式比赛期间禁止上传、练习和策略检查，请等待管理员结束比赛模式")


def cancel_job(db, identifier, message):
    job = db.execute(
        "SELECT kind,submission_a,state FROM jobs WHERE id=?", (identifier,)
    ).fetchone()
    if not job or job["state"] not in ACTIVE:
        raise ModeConflict("场次已经结束")
    db.execute(
        "UPDATE jobs SET state='cancelled',message=?,finished=? WHERE id=?",
        (message, time.time(), identifier),
    )
    if job["kind"] == "check":
        submission = db.execute(
            "SELECT state,report FROM submissions WHERE id=?", (job["submission_a"],)
        ).fetchone()
        if submission and submission["state"] in ("checking", "waiting_check"):
            report = json.loads(submission["report"])
            if report:
                report[-1] = {
                    "name": "编译与隔离运行接口",
                    "state": "waiting",
                    "detail": message + "；请在日常模式下手动重新检查",
                }
            db.execute(
                "UPDATE submissions SET state='waiting_check',report=? WHERE id=?",
                (json.dumps(report, ensure_ascii=False), job["submission_a"]),
            )


def set_mode(db, enabled, actor):
    if in_competition(db) == enabled:
        return []
    if (
        not enabled
        and db.execute(
            "SELECT 1 FROM jobs WHERE kind='official' AND state IN ('queued','waiting_node','preparing','running') LIMIT 1"
        ).fetchone()
    ):
        raise ModeConflict("正式比赛尚未结束，请先完成或取消剩余场次")
    cancelled = []
    now = time.time()
    if enabled:
        jobs = db.execute(
            "SELECT id,kind,submission_a FROM jobs WHERE kind!='official' AND state IN ('queued','waiting_node','preparing','running')"
        ).fetchall()
        cancelled = [j["id"] for j in jobs]
        db.execute(
            "UPDATE jobs SET state='cancelled',message='因正式比赛取消，不会自动恢复',finished=? WHERE kind!='official' AND state IN ('queued','waiting_node','preparing','running')",
            (now,),
        )
        for job in jobs:
            if job["kind"] == "check":
                row = db.execute(
                    "SELECT state,report FROM submissions WHERE id=?", (job["submission_a"],)
                ).fetchone()
                if row and row["state"] in ("waiting_check", "checking"):
                    report = json.loads(row["report"])
                    if report:
                        report[-1] = {
                            "name": "编译与隔离运行接口",
                            "state": "waiting",
                            "detail": "因正式比赛取消检查；比赛模式结束后请手动重新检查",
                        }
                    db.execute(
                        "UPDATE submissions SET state='waiting_check',report=? WHERE id=?",
                        (json.dumps(report, ensure_ascii=False), job["submission_a"]),
                    )
    db.execute(
        "UPDATE settings SET value=? WHERE key='competition_mode'", ("1" if enabled else "0",)
    )
    db.execute(
        "INSERT INTO mode_events VALUES (?,?,?,?,?)",
        (uuid.uuid4().hex, int(enabled), actor, now, json.dumps(cancelled)),
    )
    return cancelled


def claim(store, available, source_sha256, settings=None):
    if not available:
        return None
    with store.connect(write=True) as db:
        if db.execute(
            "SELECT 1 FROM jobs WHERE state IN ('preparing','running') OR EXISTS (SELECT 1 FROM job_attempts a WHERE a.job_id=jobs.id AND a.finished IS NULL) LIMIT 1"
        ).fetchone():
            return None
        mode = in_competition(db)
        row = db.execute(
            "SELECT * FROM jobs WHERE state IN ('queued','waiting_node') AND environment IN ("
            + ",".join("?" for _ in available)
            + ") AND "
            + ("kind='official'" if mode else "kind!='official'")
            + " ORDER BY CASE kind WHEN 'check' THEN 0 ELSE 1 END,created,id LIMIT 1",
            tuple(available),
        ).fetchone()
        if not row:
            return None
        job = dict(row)
        previous = db.execute(
            "SELECT snapshot FROM job_attempts WHERE job_id=? ORDER BY number LIMIT 1", (job["id"],)
        ).fetchone()
        if previous:
            snapshot = json.loads(previous["snapshot"])
        else:
            config = replace(
                MatchConfig.load(),
                rules_version=job.get("rules_version", "legacy"),
                spawn_rotation=job.get("spawn_rotation", 0),
                scene=job["scene"],
                duration=job["duration"],
                seed=job["seed"],
                spawn_swap=bool(job.get("spawn_swap", 0)),
                task_set=job.get("task_set", "legacy"),
                render_shadows=False,
            )
            snapshot = {
                "schema_version": 1,
                "config": asdict(config),
                "environment": job["environment"],
                "image_id": available[job["environment"]],
                "source_sha256": source_sha256,
                "performance": json.loads(store.setting("performance"))
                if store.one("SELECT value FROM settings WHERE key='performance'")
                else {
                    "practice_replay_fps": settings.replay_fps if settings else 2,
                    "official_replay_fps": settings.official_replay_fps if settings else 1,
                    "jpeg_quality": settings.replay_jpeg_quality if settings else 76,
                    "spectator_view": settings.spectator_view if settings else True,
                },
                "submissions": [
                    dict(
                        db.execute("SELECT id,sha256 FROM submissions WHERE id=?", (k,)).fetchone()
                    )
                    for k in (
                        json.loads(job["team_submissions"])
                        if job.get("team_submissions")
                        else [job["submission_a"], job["submission_b"]]
                    )
                ],
                "team_roster": [
                    dict(
                        db.execute(
                            "SELECT COALESCE(t.name,u.username) AS name,s.user_id FROM submissions s JOIN users u ON s.user_id=u.id LEFT JOIN teams t ON t.user_id=u.id WHERE s.id=?",
                            (key,),
                        ).fetchone()
                    )
                    for key in json.loads(job["team_submissions"])
                ]
                if job.get("team_submissions")
                else [],
            }
        if snapshot["image_id"] != available[job["environment"]]:
            raise ModeConflict("运行环境与本场首次运行不一致，请恢复固定镜像")
        from .environments import runtime_settings

        current_limits = (
            runtime_settings(store, settings, job["environment"]).limits() if settings else None
        )
        if "runner_limits" not in snapshot and current_limits is not None:
            snapshot["runner_limits"] = current_limits
        number = db.execute(
            "SELECT COALESCE(max(number),0)+1 FROM job_attempts WHERE job_id=?", (job["id"],)
        ).fetchone()[0]
        attempt = uuid.uuid4().hex
        now = time.time()
        db.execute(
            "INSERT INTO job_attempts (id,job_id,number,state,started,snapshot) VALUES (?,?,?,'preparing',?,?)",
            (attempt, job["id"], number, now, json.dumps(snapshot, ensure_ascii=False)),
        )
        db.execute(
            "UPDATE jobs SET state='preparing',message='准备独立仿真进程',started=?,finished=NULL,progress=0,result=NULL,current_attempt=?,image_id=? WHERE id=?",
            (now, attempt, snapshot["image_id"], job["id"]),
        )
        if job["kind"] == "check":
            db.execute("UPDATE submissions SET state='checking' WHERE id=?", (job["submission_a"],))
        job.update(current_attempt=attempt, state="preparing", image_id=snapshot["image_id"])
        return job


def finish(store, job_id, reason="", exit_code=None):
    """Finalize one attempt only after the child and its containers have stopped."""
    with store.connect(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        attempt = job["current_attempt"]
        if (
            attempt
            and db.execute("SELECT finished FROM job_attempts WHERE id=?", (attempt,)).fetchone()[0]
            is not None
        ):
            return
        state = job["state"]
        now = time.time()
        if state in ("preparing", "running"):
            state = "failed"
            db.execute(
                "UPDATE jobs SET state='failed',message='仿真进程异常中断',finished=? WHERE id=?",
                (now, job_id),
            )
        message = db.execute("SELECT message FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
        reason = (
            "competition_mode"
            if state == "cancelled" and "正式比赛" in message
            else reason
            or (
                "completed"
                if state == "completed"
                else "cancelled"
                if state == "cancelled"
                else "execution_failed"
            )
        )
        if attempt:
            db.execute(
                "UPDATE job_attempts SET state=?,reason=?,message=?,finished=?,exit_code=? WHERE id=? AND finished IS NULL",
                (state, reason, message, now, exit_code, attempt),
            )
        if state == "failed" and job["kind"] == "official" and job["attempts"] < 2:
            db.execute(
                "UPDATE jobs SET state='queued',message='运行异常，按原版本和配置自动重试',attempts=attempts+1,progress=0,result=NULL,finished=NULL WHERE id=?",
                (job_id,),
            )


def recover(store):
    with store.connect(write=True) as db:
        if in_competition(db):
            db.execute(
                "UPDATE jobs SET state='cancelled',message='因正式比赛取消，不会自动恢复',finished=? WHERE kind!='official' AND state IN ('queued','waiting_node','preparing','running')",
                (time.time(),),
            )
        rows = db.execute("SELECT * FROM jobs WHERE state IN ('preparing','running')").fetchall()
        for job in rows:
            if job["current_attempt"]:
                db.execute(
                    "UPDATE job_attempts SET state='interrupted',reason='service_restart',message='服务中断，从头重跑',finished=? WHERE id=? AND finished IS NULL",
                    (time.time(), job["current_attempt"]),
                )
            if job["attempts"] < 2:
                db.execute(
                    "UPDATE jobs SET state='queued',message='服务恢复：按原版本与配置重跑',attempts=attempts+1,progress=0,result=NULL,started=NULL,finished=NULL WHERE id=?",
                    (job["id"],),
                )
            else:
                db.execute(
                    "UPDATE jobs SET state='failed',message='自动重试已达两次，请管理员检查',finished=? WHERE id=?",
                    (time.time(), job["id"]),
                )
        db.execute(
            "UPDATE job_attempts SET state='cancelled',reason=CASE WHEN (SELECT message FROM jobs WHERE id=job_attempts.job_id) LIKE '%正式比赛%' THEN 'competition_mode' ELSE 'cancelled' END,message=(SELECT message FROM jobs WHERE id=job_attempts.job_id),finished=? WHERE finished IS NULL AND job_id IN (SELECT id FROM jobs WHERE state='cancelled')",
            (time.time(),),
        )
        db.execute(
            "UPDATE job_attempts SET state=(SELECT state FROM jobs WHERE jobs.id=job_attempts.job_id),reason='service_restart',message='服务重启后补记已结束运行',finished=? WHERE finished IS NULL AND job_id IN (SELECT id FROM jobs WHERE state IN ('completed','failed'))",
            (time.time(),),
        )
        db.execute("UPDATE submissions SET state='waiting_check' WHERE state='checking'")


def artifact_folder(store, job_id, attempt_id=None):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise ValueError("Invalid job id")
    if attempt_id is None:
        row = store.one("SELECT current_attempt FROM jobs WHERE id=?", (job_id,))
        attempt_id = row["current_attempt"] if row else None
    base = store.folder / "jobs" / job_id
    if attempt_id:
        if not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise ValueError("Invalid attempt id")
        return base / "attempts" / attempt_id
    return base
