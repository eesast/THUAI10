"""Real four-team Docker/MuJoCo/website integration against disposable data only."""

import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def main():
    from embodied_arena.platform.app import create_app
    from embodied_arena.platform.archives import restore
    from embodied_arena.platform.settings import Settings
    from embodied_arena.platform.team_api import team_template
    from fastapi.testclient import TestClient

    folder = ROOT / "artifacts/team_validation" / uuid.uuid4().hex
    app = create_app(Settings(data=folder, practice_duration=0.2))
    checks = []
    password = "team-validation-only"

    def check(condition, text):
        assert condition, text
        checks.append(text)
        print(text, flush=True)

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51001)) as client:

        def post(path, body=None, raw=None):
            r = (
                client.post("/api" + path, content=raw, headers={"content-type": "application/zip"})
                if raw is not None
                else client.post("/api" + path, json=body or {})
            )
            assert r.status_code == 200, r.text
            d = r.json()
            if "csrf" in d:
                client.headers["x-csrf-token"] = d["csrf"]
            return d

        def wait(path, predicate, seconds=300):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                r = client.get("/api" + path)
                assert r.status_code == 200, r.text
                value = r.json()
                if predicate(value):
                    return value
                time.sleep(0.5)
            raise TimeoutError(path)

        post("/setup", {"username": "team_admin", "password": password})
        node = wait("/environment", lambda d: d["node"].get("ready"))
        check(node["node"]["ready"], "Actual fixed Docker runtime is ready")
        code = post("/admin/invites", {"uses": 4})["code"]
        team_ids = []
        subs = []
        for i in range(4):
            post(
                "/register",
                {"username": f"validation_team_{i}", "password": password, "invite": code},
            )
            post("/teams", {"name": f"独立救援队 {i + 1}"})
            sub = post("/submissions", raw=team_template(app.state.settings.environment))
            result = wait(
                "/submissions",
                lambda rows: any(
                    r["id"] == sub["id"] and r["state"] in ("ready", "check_failed") for r in rows
                ),
            )
            row = next(r for r in result if r["id"] == sub["id"])
            check(
                row["state"] == "ready",
                f"Team {i + 1} passes real four-container joint observation/action checks: "
                + json.dumps(row["report"], ensure_ascii=True),
            )
            post("/entries", {"submission_id": sub["id"]})
            subs.append(sub["id"])
            team_ids.append(
                next(
                    t["id"]
                    for t in client.get("/api/teams").json()
                    if t["user_id"] == row["user_id"]
                )
            )
            post("/logout")
        post("/login", {"username": "validation_team_3", "password": password})
        practice = post("/team-practices", {"submission_id": subs[3], "duration": 0.2})["id"]
        result = wait("/jobs/" + practice, lambda r: r["state"] in ("completed", "failed"))
        check(
            result["state"] == "completed",
            "Actual eight-G1 practice completes: " + result["message"],
        )
        card = client.get(f"/api/jobs/{practice}/scorecard").json()
        check(
            card["verified"] and len(card["result"]["scores"]) == 4,
            "Score calculator independently validates four-team referee events",
        )
        check(
            card["result"]["scores"] == [-30] * 4,
            "Unfinished city objective deducts 30 from every team, retaining negatives",
        )
        replay = client.get(f"/api/jobs/{practice}/replay").json()
        check(
            len(replay["frames"]) >= 2
            and client.get(f"/api/jobs/{practice}/frames/0").status_code == 200,
            "Real multi-view eight-machine replay images are accessible",
        )
        tactics = client.get(f"/api/jobs/{practice}/tactics").json()
        check(
            len(tactics["routes"][0]["positions"]) == 8,
            "Route heatmap data contains all eight physical trajectories",
        )
        post("/login", {"username": "team_admin", "password": password})
        group = post(
            "/admin/team-matches", {"teams": team_ids, "rotations": True, "duration": 0.08}
        )
        for identifier in group["jobs"]:
            result = wait(
                "/jobs/" + identifier, lambda r: r["state"] in ("completed", "failed"), 600
            )
            check(
                result["state"] == "completed",
                "Four-way rotation completes with pinned team versions: " + result["message"],
            )
        wait("/environment", lambda r: not r["execution_busy"])
        post("/login", {"username": "validation_team_3", "password": password})
        check(
            client.get("/api/jobs/" + group["jobs"][0]).status_code == 200,
            "Third/fourth team participation is honored by website authorization",
        )
        check(
            client.get("/api/jobs/" + group["jobs"][0] + "/tactics").status_code == 409,
            "Private full-map tactics stay closed before group publication",
        )
        post("/login", {"username": "team_admin", "password": password})
        post("/admin/team-groups/" + group["group"] + "/publish")
        post("/admin/competition-mode", {"enabled": False})
        snapshot = post("/admin/backup")["snapshot"]
        restored = restore(folder / "backups" / snapshot, folder / "restored")
        check(
            restored["replays_restored"],
            "Complete backup restores new four-team records and actual simulation artifacts",
        )
        post("/login", {"username": "validation_team_3", "password": password})
        check(
            client.get("/api/jobs/" + group["jobs"][0] + "/scorecard").json()["verified"],
            "Published scorecard is available to fourth team",
        )
        check(
            client.get("/api/team-leaderboard").json() == [],
            "Short debug rotations never contaminate official cumulative scores",
        )
        check(
            client.get("/arena").status_code == 200
            and client.get("/api/rules/2.4").json()["version"] == "2.4",
            "Website workbench serves the formal rules and team integration",
        )
        import numpy as np
        from embodied_arena.platform.lifecycle import artifact_folder

        trace = np.load(artifact_folder(app.state.store, practice) / "trajectory.npz")
        check(
            trace["qpos"].shape[1] == 8 * 36,
            "Saved MuJoCo trajectory contains eight independent free-base G1 robots",
        )
    report = {
        "passed": len(checks),
        "checks": checks,
        "data": str(folder),
        "group": group,
        "practice": practice,
        "rules": "2.4",
        "production_data_modified": False,
    }
    target = ROOT / "artifacts/team_validation/latest.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": len(checks), "report": str(target)}), flush=True)


if __name__ == "__main__":
    main()
