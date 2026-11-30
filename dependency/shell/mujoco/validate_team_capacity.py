"""Resume disposable integration data for sustained eight-machine transport checks."""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def main():
    from embodied_arena.platform.app import create_app
    from embodied_arena.platform.lifecycle import artifact_folder
    from embodied_arena.platform.settings import Settings
    from fastapi.testclient import TestClient

    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=float, default=10)
    args = parser.parse_args()
    latest = json.loads(
        (ROOT / "artifacts/team_validation/latest.json").read_text(encoding="utf-8")
    )
    data = Path(latest["data"]).resolve()
    assert data.is_relative_to((ROOT / "artifacts/team_validation").resolve()) and data.is_dir()
    app = create_app(Settings(data=data))
    started = time.monotonic()
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51515)) as client:
        login = client.post(
            "/api/login", json={"username": "validation_team_3", "password": "team-validation-only"}
        )
        assert login.status_code == 200, login.text
        client.headers["x-csrf-token"] = login.json()["csrf"]
        rows = client.get("/api/submissions").json()
        sub = next(s for s in rows if s["api_version"] == 2 and s["state"] == "ready")
        r = client.post(
            "/api/team-practices", json={"submission_id": sub["id"], "duration": args.duration}
        )
        assert r.status_code == 200, r.text
        identifier = r.json()["id"]
        last_print = 0
        while time.monotonic() - started < 7300:
            response = client.get("/api/jobs/" + identifier)
            assert response.status_code == 200
            job = response.json()
            if time.monotonic() - last_print >= 30:
                print(
                    json.dumps(
                        {
                            "state": job["state"],
                            "progress": job["progress"],
                            "message": job["message"],
                            "wall": round(time.monotonic() - started),
                        },
                        ensure_ascii=True,
                    ),
                    flush=True,
                )
                last_print = time.monotonic()
            if job["state"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(1)
        assert job["state"] == "completed", job
        score = client.get(f"/api/jobs/{identifier}/scorecard").json()
        assert score["verified"]
        folder = artifact_folder(app.state.store, identifier)
        diagnostics = json.loads((folder / "diagnostics.json").read_text(encoding="utf-8"))
        assert all(
            p["transport"]["visual_cache_hits"] > 0 and p["transport"]["task_cache_hits"] > 0
            for p in diagnostics["players"]
        ), diagnostics["players"]
        assert len(diagnostics["players"]) == 4
        report = {
            "job": identifier,
            "data": str(data),
            "duration": args.duration,
            "wall_seconds": round(time.monotonic() - started, 2),
            "scorecard_verified": True,
            "diagnostics": diagnostics,
            "result": score["result"],
            "scope": "real four containers, eight G1, cached joint RGB-D transport; interface baseline, not a navigation benchmark",
        }
        target = ROOT / "artifacts/team_validation" / f"capacity-{args.duration:g}.json"
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            json.dumps({"report": str(target), "wall_seconds": report["wall_seconds"]}), flush=True
        )


if __name__ == "__main__":
    main()
