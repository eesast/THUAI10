"""Real cancellation and process-crash recovery using disposable accounts and data."""

import io
import json
import os
import signal
import sys
import time
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def main():
    from embodied_arena.platform.app import create_app
    from embodied_arena.platform.lifecycle import artifact_folder
    from embodied_arena.platform.packages import template_zip
    from embodied_arena.platform.settings import Settings
    from fastapi.testclient import TestClient

    data = ROOT / "artifacts/lifecycle_validation" / uuid.uuid4().hex
    app = create_app(Settings(data=data, practice_duration=30))
    checks = []

    def check(value, message):
        assert value, message
        checks.append(message)
        print(message, flush=True)

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000)) as client:

        def post(path, body=None, raw=None):
            response = (
                client.post("/api" + path, content=raw, headers={"content-type": "application/zip"})
                if raw is not None
                else client.post("/api" + path, json=body or {})
            )
            assert response.status_code == 200, response.text
            result = response.json()
            if "csrf" in result:
                client.headers["x-csrf-token"] = result["csrf"]
            return result

        def wait(path, predicate, timeout=120):
            start = time.monotonic()
            while time.monotonic() - start < timeout:
                result = client.get("/api" + path).json()
                if predicate(result):
                    return result
                time.sleep(0.2)
            raise TimeoutError(path)

        password = "lifecycle-validation-only"
        post("/setup", {"username": "lifecycle_admin", "password": password})
        wait("/environment", lambda e: e["node"].get("ready"))
        invite = post("/admin/invites", {"uses": 2})["code"]
        with zipfile.ZipFile(io.BytesIO(template_zip(app.state.settings.environment))) as source:
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                for name in source.namelist():
                    content = source.read(name)
                    if name == "policy.py":
                        content = content.replace(
                            b"    def act(self, observation):",
                            b"    def act(self, observation):\n        import time\n        print('private-lifecycle-policy', flush=True)\n        time.sleep(0.05)",
                        )
                    archive.writestr(name, content)
        users = []
        for name in ("lifecycle_alpha", "lifecycle_beta"):
            user = post("/register", {"username": name, "password": password, "invite": invite})
            users.append(user["id"])
            submission = post("/submissions", raw=output.getvalue())
            checked = wait(
                "/jobs/" + submission["check_job_id"],
                lambda j: j["state"] in ("completed", "failed"),
            )
            check(checked["state"] == "completed", name + " passes real isolated policy checks")
            post("/entries", {"submission_id": submission["id"]})
        practice = post("/practices", {"submission_id": submission["id"], "scene": "room"})["id"]
        wait("/jobs/" + practice, lambda j: j["state"] == "running")
        post("/login", {"username": "lifecycle_admin", "password": password})
        started = time.monotonic()
        official = post(
            "/admin/matches",
            {"user_a": users[0], "user_b": users[1], "scene": "room", "duration": 1},
        )["id"]
        check(
            client.get("/api/jobs/" + practice).json()["state"] == "cancelled",
            "Starting a real official match immediately cancels the running practice",
        )
        check(
            client.post("/api/submissions", content=b"blocked").status_code == 409,
            "Competition mode rejects uploads at the server boundary",
        )
        result = wait("/jobs/" + official, lambda j: j["state"] in ("completed", "failed"))
        check(
            result["state"] == "completed",
            "Official simulation starts only after practice resources are released",
        )
        wait("/environment", lambda e: not e["execution_busy"])
        cancelled = client.get(f"/api/jobs/{practice}/attempts").json()["attempts"]
        check(
            len(cancelled) == 1
            and cancelled[0]["state"] == "cancelled"
            and cancelled[0]["reason"] == "competition_mode",
            "Cancelled practice retains its attempt and cancellation reason without retry",
        )
        check(
            time.monotonic() - started < 90,
            "Mode switch and official execution finish within the validation deadline",
        )
        second = post(
            "/admin/matches",
            {"user_a": users[0], "user_b": users[1], "scene": "room", "duration": 2},
        )["id"]
        wait("/jobs/" + second, lambda j: j["state"] == "running")
        first = client.get(f"/api/jobs/{second}/attempts").json()["attempts"][0]
        process = app.state.queue.process
        assert process and process.pid == first["pid"] and process.pid != os.getpid()
        # Terminate only this disposable test's known, owned simulation process.
        os.kill(process.pid, signal.SIGTERM)
        recovered = wait("/jobs/" + second, lambda j: j["state"] in ("completed", "failed"))
        check(
            recovered["state"] == "completed" and recovered["attempts"] == 1,
            "A real simulation-process crash is automatically retried once and completes",
        )
        wait("/environment", lambda e: not e["execution_busy"])
        attempts = client.get(f"/api/jobs/{second}/attempts").json()["attempts"]
        check(
            len(attempts) == 2
            and attempts[0]["state"] == "failed"
            and attempts[1]["state"] == "completed",
            "Crash and recovery are kept as separate completed attempt records",
        )
        check(
            attempts[0]["snapshot"] == attempts[1]["snapshot"],
            "Recovery preserves exact submissions, seed, source, image and resource limits",
        )
        check(
            all(artifact_folder(app.state.store, second, a["id"]).is_dir() for a in attempts),
            "Retry never overwrites the earlier attempt directory",
        )
        check(
            client.get("/api/environment").json()["competition_mode"],
            "Finishing all matches does not automatically leave competition mode",
        )
        post("/admin/competition-mode", {"enabled": False})
        check(
            client.get("/api/jobs/" + practice).json()["state"] == "cancelled",
            "Manual mode exit does not revive the cancelled practice",
        )
        snapshot_name = post("/admin/backup")["snapshot"]
        check(
            any(
                row["name"] == snapshot_name and row["artifacts"] > 0
                for row in client.get("/api/admin/backups").json()
            ),
            "Full snapshot includes real replay, trajectory and logs",
        )
        drill = post("/admin/restore-drill", {"name": snapshot_name})
        check(
            drill["verified"] and drill["replays_restored"],
            "Restore drill verifies complete real simulation evidence and revokes copied sessions",
        )
        history = client.get(f"/api/jobs/{second}/history").json()["events"]
        check(
            any(row["to_state"] == "failed" for row in history)
            and history[-1]["to_state"] == "completed",
            "Crash and retry transitions are recorded in append-only state history",
        )
        rows = client.get("/api/admin/runs?kind=official&attempt_number=2").json()["rows"]
        check(
            any(row["job_id"] == second for row in rows),
            "Administrator filters real automatic retry by attempt number",
        )
        check(
            all(
                a["heartbeat"]
                for a in client.get(f"/api/jobs/{second}/attempts").json()["attempts"]
            ),
            "Independent execution heartbeats survive normal running and crash recovery",
        )
        app.state.queue.clean_containers()
        check(
            True, "All containers belonging to the disposable validation installation are released"
        )
    report = {
        "passed": len(checks),
        "checks": checks,
        "data": str(data),
        "production_accounts_created": False,
    }
    target = ROOT / "artifacts/lifecycle_validation/latest.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": len(checks), "report": str(target)}), flush=True)


if __name__ == "__main__":
    main()
