"""Team registration, versioned four-team jobs and the trusted score/replay API."""

import io
import json
import secrets
import time
import uuid
import zipfile

from fastapi import Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from embodied_arena.config import DOCS_ROOT

from .lifecycle import ModeConflict, artifact_folder, require_daily, set_mode
from .packages import template_zip


class TeamInput(BaseModel):
    name: str = Field(min_length=2, max_length=40)


class TeamSchedule(BaseModel):
    teams: list[str] = Field(min_length=4, max_length=4)
    rotations: bool = True
    duration: float = Field(default=360, ge=0.04, le=360)


class TeamPractice(BaseModel):
    submission_id: str
    duration: float = Field(default=30, ge=0.04, le=360)


def participants(store, job):
    if not job.get("team_submissions"):
        return []
    return [
        store.one(
            "SELECT s.id,s.user_id,s.name,s.revision,t.id AS team_id,COALESCE(t.name,u.username) AS team_name FROM submissions s JOIN users u ON u.id=s.user_id LEFT JOIN teams t ON t.user_id=u.id WHERE s.id=?",
            (key,),
        )
        for key in json.loads(job["team_submissions"])
    ]


def team_template(environment):
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(template_zip(environment))) as original,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z,
    ):
        for name in original.namelist():
            if name not in ("submission.json", "policy.py", "README.md"):
                z.writestr(name, original.read(name))
        manifest = json.loads(original.read("submission.json"))
        manifest.update(
            api_version=2, rules_version="2.4", robots_per_team=2, name="双机团队策略 2.4"
        )
        z.writestr("submission.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr(
            "policy.py",
            '''"""Minimal team contract. Replace with navigation, perception and motor control."""
class Policy:
    def __init__(self, player_id=0, config=None):
        self.team = player_id
        self.config = config or {}

    def act(self, observation):
        return {
            "choice": 0 if observation["mission"]["selected"] is None else None,
            "robots": [{"joint_targets": robot["proprio"]["q"].copy(),
                        "fire": False, "shield": False, "interact": None}
                       for robot in observation["robots"]]
        }
''',
        )
        z.writestr("README.md", (DOCS_ROOT / "TEAM_API_V24.md").read_text(encoding="utf-8"))
        z.writestr("RULES_V24.md", (DOCS_ROOT / "RULES_V24.md").read_text(encoding="utf-8"))
    return output.getvalue()


def insert_team_job(
    db, owner, ids, kind="official", duration=360, seed=None, rotation=0, group=None
):
    identifier = uuid.uuid4().hex
    rows = [db.execute("SELECT * FROM submissions WHERE id=?", (key,)).fetchone() for key in ids]
    if len(ids) != 4 or any(not r or r["state"] != "ready" or r["api_version"] != 2 for r in rows):
        raise ModeConflict("四支队伍均需通过 API 2 双机接口检查")
    if len({r["environment"] for r in rows}) != 1:
        raise ModeConflict("四队必须使用同一运行环境")
    db.execute(
        "INSERT INTO jobs(id,kind,user_id,submission_a,submission_b,state,message,duration,scene,seed,created,environment,task_set,rules_version,spawn_rotation,team_submissions,rotation_group) VALUES(?,?,?,?,?,'queued',?,?,'cyber_city',?,?,?,'mixed-v1','2.4',?,?,?)",
        (
            identifier,
            kind,
            owner,
            ids[0],
            ids[1],
            "四队八机正式赛"
            if duration == 360 and kind == "official"
            else "四队八机调试场（不计正式总榜）",
            duration,
            seed if seed is not None else secrets.randbelow(2**31),
            time.time(),
            rows[0]["environment"],
            rotation,
            json.dumps(ids),
            group,
        ),
    )
    return identifier


def install(app, store, settings, controller, actor, administrator, job_for, public_job):
    @app.get("/api/rules/2.4")
    def rules(user=Depends(actor)):
        return {
            "version": "2.4",
            "text": (DOCS_ROOT / "RULES_V24.md").read_text(encoding="utf-8"),
            "scoring": {"mission": 45, "cargo": 30, "combat": 10, "control": 15},
            "city_target": 60,
            "failure_penalty": 30,
        }

    @app.get("/api/team-template")
    def template(user=Depends(actor)):
        return Response(
            team_template(settings.environment),
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=team-v24.zip"},
        )

    @app.get("/api/teams")
    def teams(user=Depends(actor)):
        return store.all(
            "SELECT t.*,s.id AS submission_id,s.api_version,s.state,s.environment FROM teams t LEFT JOIN entries e ON e.user_id=t.user_id LEFT JOIN submissions s ON s.id=e.submission_id ORDER BY t.created"
        )

    @app.post("/api/teams")
    def save_team(body: TeamInput, user=Depends(actor)):
        with controller.admission, store.connect(write=True) as db:
            require_daily(db)
            name = body.name.strip()
            if len(name) < 2:
                raise HTTPException(422, "队伍名至少两个有效字符")
            if db.execute(
                "SELECT 1 FROM teams WHERE name=? COLLATE NOCASE AND user_id!=?", (name, user["id"])
            ).fetchone():
                raise HTTPException(409, "队伍名称已被使用")
            db.execute(
                "INSERT INTO teams VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET name=excluded.name",
                (uuid.uuid4().hex, user["id"], name, time.time()),
            )
        return {"ok": True}

    @app.post("/api/team-practices")
    def practice(body: TeamPractice, user=Depends(actor)):
        with controller.admission, store.connect(write=True) as db:
            require_daily(db)
            sub = db.execute(
                "SELECT user_id FROM submissions WHERE id=?", (body.submission_id,)
            ).fetchone()
            if not sub or sub[0] != user["id"]:
                raise HTTPException(404, "找不到本队策略")
            if (
                db.execute(
                    "SELECT count(*) FROM jobs WHERE user_id=? AND kind='practice' AND state IN ('queued','preparing','waiting_node','running')",
                    (user["id"],),
                ).fetchone()[0]
                >= 2
            ):
                raise ModeConflict("最多保留两场未结束练习")
            identifier = insert_team_job(
                db, user["id"], [body.submission_id] * 4, "practice", body.duration
            )
        controller.wake.set()
        return {"id": identifier}

    @app.post("/api/admin/team-matches")
    def schedule(body: TeamSchedule, user=Depends(administrator)):
        if len(set(body.teams)) != 4:
            raise HTTPException(422, "请选择四支不同队伍")
        with controller.admission:
            if controller.deploying.is_set():
                raise ModeConflict("环境维护或扫描中，请稍后排赛")
            with store.connect(write=True) as db:
                ids = []
                for key in body.teams:
                    row = db.execute(
                        "SELECT e.submission_id FROM teams t JOIN entries e ON e.user_id=t.user_id JOIN users u ON u.id=t.user_id WHERE t.id=? AND u.active=1",
                        (key,),
                    ).fetchone()
                    if not row:
                        raise ModeConflict("队伍必须启用并锁定报名版本")
                    ids.append(row[0])
                group = uuid.uuid4().hex
                seed = secrets.randbelow(2**31)
                jobs = [
                    insert_team_job(db, user["id"], ids, "official", body.duration, seed, r, group)
                    for r in range(4 if body.rotations else 1)
                ]
                set_mode(db, True, user["id"])
            controller.wake.set()
        return {
            "group": group,
            "jobs": jobs,
            "rules_version": "2.4",
            "official_scoring": body.duration == 360 and body.rotations,
        }

    def review_allowed(job, user):
        if user["role"] == "admin" or job["kind"] != "official":
            return
        if not job["published"]:
            raise HTTPException(409, "完整评分与战术回放在本组结束并发布后开放")
        if job.get("rotation_group") and store.one(
            "SELECT 1 FROM jobs WHERE rotation_group=? AND (state!='completed' OR published=0)",
            (job["rotation_group"],),
        ):
            raise HTTPException(409, "本组尚未全部发布")

    @app.get("/api/jobs/{identifier}/scorecard")
    def scorecard(identifier: str, user=Depends(actor)):
        job = job_for(identifier, user)
        review_allowed(job, user)
        if job.get("rules_version") != "2.4":
            raise HTTPException(409, "此场次使用历史规则")
        folder = artifact_folder(store, identifier)
        path = folder / "scorecard.json"
        if not path.exists():
            raise HTTPException(409, "评分器尚未生成结果")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.get("/api/jobs/{identifier}/tactics")
    def tactics(identifier: str, user=Depends(actor)):
        job = job_for(identifier, user)
        review_allowed(job, user)
        path = artifact_folder(store, identifier) / "tactics.json"
        if not path.exists():
            raise HTTPException(409, "战术回放尚未完成")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.post("/api/admin/team-groups/{group}/publish")
    def publish_group(group: str, user=Depends(administrator)):
        with store.connect(write=True) as db:
            rows = db.execute("SELECT * FROM jobs WHERE rotation_group=?", (group,)).fetchall()
            if not rows or any(r["state"] != "completed" for r in rows):
                raise ModeConflict("本组全部完成后才能发布")
            db.execute("UPDATE jobs SET published=1 WHERE rotation_group=?", (group,))
        return {"ok": True}

    @app.get("/api/team-leaderboard")
    def board(user=Depends(actor)):
        rows = store.all(
            "SELECT * FROM jobs WHERE rules_version='2.4' AND kind='official' AND duration=360 AND published=1 AND state='completed'"
        )
        groups = {}
        for row in rows:
            groups.setdefault(row["rotation_group"], []).append(row)
        table = {}
        for group, jobs in groups.items():
            if len(jobs) != 4 or {j["spawn_rotation"] for j in jobs} != {0, 1, 2, 3}:
                continue
            for job in jobs:
                result = json.loads(job["result"])
                for slot, p in enumerate(participants(store, job)):
                    item = table.setdefault(
                        p["user_id"],
                        {
                            "team": p["team_name"],
                            "score": 0.0,
                            "matches": 0,
                            "saved": 0,
                            "contribution": 0.0,
                        },
                    )
                    item["score"] += result["scores"][slot]
                    item["matches"] += 1
                    item["saved"] += int(result["city"]["saved"])
                    item["contribution"] += result["teams"][slot]["recovery_contribution"]
        result = sorted(table.values(), key=lambda x: (-x["score"], x["team"]))
        for i, item in enumerate(result):
            item["rank"] = (
                i + 1
                if i == 0 or item["score"] != result[i - 1]["score"]
                else result[i - 1]["rank"]
            )
        return result

    @app.get("/api/rules/2.4/download")
    def download(user=Depends(actor)):
        return FileResponse(DOCS_ROOT / "RULES_V24.md", filename="NEON-ARENA-RULES-2.4.md")
