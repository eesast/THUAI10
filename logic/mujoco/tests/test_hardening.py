"""Backup integrity, lifecycle invariants, monitoring and performance contracts."""

import json
import sqlite3
import time
from dataclasses import replace

import pytest
from embodied_arena.platform.archives import restore, sha256, verify_snapshot
from embodied_arena.platform.lifecycle import artifact_folder, claim, finish
from embodied_arena.platform.packages import PackageError, inspect_package, template_zip
from embodied_arena.platform.security import runtime_flags

from tests.test_platform import admin, login, mark_ready, post, register, upload


def ready_job(app, client):
    submission = upload(client)
    mark_ready(app, submission)
    identifier = post(client, "/api/practices", {"submission_id": submission["id"]}).json()["id"]
    return identifier


def complete_job(app, identifier):
    app.state.store.update_job(identifier, state="preparing")
    app.state.store.update_job(identifier, state="running")
    app.state.store.update_job(
        identifier, state="completed", result={"scores": [0, 0]}, finished=time.time()
    )
    folder = artifact_folder(app.state.store, identifier)
    folder.mkdir(parents=True)
    (folder / "replay.json").write_text('{"fps":1,"frames":[{"time":0}]}')
    (folder / "trajectory.npz").write_bytes(b"test-trajectory")
    (folder / "player-0.log").write_text("private-evidence")
    return folder


def test_complete_backup_roundtrip_restores_replay_trace_and_logs(portal, tmp_path):
    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    original = complete_job(app, identifier)
    name = post(client, "/api/admin/backup").json()["snapshot"]
    snapshot = app.state.settings.data / "backups" / name
    manifest = verify_snapshot(snapshot)
    assert manifest["schema_version"] == 2 and len(manifest["artifacts"]) == 3
    target = tmp_path / "fresh-restored"
    restored = restore(snapshot, target)
    assert restored["replays_restored"] and restored["artifacts"] == 3
    for path in original.iterdir():
        assert sha256(path) == sha256(target / "jobs" / identifier / path.name)
    with sqlite3.connect(target / "arena.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        assert (
            db.execute("SELECT artifacts_expired FROM jobs WHERE id=?", (identifier,)).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("file", ["manifest.json", "arena.sqlite3", "artifact"])
def test_corrupted_snapshot_is_rejected_before_creating_destination(portal, tmp_path, file):
    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    complete_job(app, identifier)
    name = post(client, "/api/admin/backup").json()["snapshot"]
    snapshot = app.state.settings.data / "backups" / name
    target = (
        snapshot / file if file != "artifact" else snapshot / "jobs" / identifier / "trajectory.npz"
    )
    target.write_bytes(target.read_bytes() + b"corruption")
    with pytest.raises(ValueError):
        restore(snapshot, tmp_path / "should-not-exist")
    assert not (tmp_path / "should-not-exist").exists()


def test_restore_retries_transient_windows_directory_lock(portal, tmp_path, monkeypatch):
    from pathlib import Path

    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    complete_job(app, identifier)
    name = post(client, "/api/admin/backup").json()["snapshot"]
    target = tmp_path / "restored-after-lock"
    original = Path.rename
    attempts = []

    def temporarily_locked(path, destination):
        if destination == target:
            attempts.append(path)
            if len(attempts) == 1:
                error = PermissionError("Transient Windows file lock")
                error.winerror = 32
                raise error
        return original(path, destination)

    monkeypatch.setattr(Path, "rename", temporarily_locked)
    monkeypatch.setattr("embodied_arena.platform.archives.time.sleep", lambda seconds: None)
    result = restore(app.state.settings.data / "backups" / name, target)
    assert len(attempts) == 2 and result["replays_restored"]
    assert (target / "jobs" / identifier / "trajectory.npz").read_bytes() == b"test-trajectory"


def test_restore_drill_checks_evidence_and_does_not_change_live_accounts(portal):
    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    complete_job(app, identifier)
    live_sessions = app.state.store.one("SELECT count(*) AS n FROM sessions")["n"]
    name = post(client, "/api/admin/backup").json()["snapshot"]
    response = post(client, "/api/admin/restore-drill", {"name": name})
    assert response.status_code == 200, response.text
    assert response.json()["verified"] and response.json()["artifacts"] == 3
    assert app.state.store.one("SELECT count(*) AS n FROM sessions")["n"] == live_sessions
    assert client.get("/api/admin/operations").json()["last_drill"]["verified"]
    assert not list((app.state.settings.data / "restore-drills").iterdir())
    assert post(client, "/api/admin/restore-drill", {"name": "../../live"}).status_code == 409


def test_database_rejects_illegal_terminal_transitions_and_audits_direct_sql(portal):
    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    with pytest.raises(sqlite3.IntegrityError, match="Invalid job state"):
        app.state.store.update_job(identifier, state="completed")
    complete_job(app, identifier)
    with pytest.raises(sqlite3.IntegrityError, match="Invalid job state"):
        app.state.store.execute("UPDATE jobs SET state='queued' WHERE id=?", (identifier,))
    events = client.get(f"/api/jobs/{identifier}/history").json()["events"]
    assert [row["to_state"] for row in events] == ["queued", "preparing", "running", "completed"]
    assert events[0]["from_state"] is None


def test_admin_can_filter_runs_and_terminate_without_automatic_retry(portal):
    app, client = portal
    admin(client)
    identifier = ready_job(app, client)
    app.state.store.execute("UPDATE jobs SET kind='official' WHERE id=?", (identifier,))
    post(client, "/api/admin/competition-mode", {"enabled": True})
    job = claim(
        app.state.store,
        {"arena-python-v1": "sha256:test"},
        app.state.queue.source_sha256,
        app.state.settings,
    )
    assert job["id"] == identifier
    filtered = client.get("/api/admin/runs?kind=official&attempt_number=1").json()
    assert filtered["total"] == 1 and filtered["rows"][0]["job_id"] == identifier
    assert client.get("/api/admin/runs?kind=%27%20OR%201%3D1--").json()["total"] == 0
    assert post(client, f"/api/admin/jobs/{identifier}/terminate").status_code == 200
    finish(app.state.store, identifier, "cancelled")
    assert app.state.store.one("SELECT state,attempts FROM jobs WHERE id=?", (identifier,)) == {
        "state": "cancelled",
        "attempts": 0,
    }
    assert client.get("/api/admin/runs?reason=cancelled").json()["total"] == 1


def test_heartbeat_and_backup_age_generate_durable_alerts_during_competition(portal):
    app, client = portal
    admin(client)
    ready_job(app, client)
    job = claim(
        app.state.store,
        {"arena-python-v1": "sha256:test"},
        app.state.queue.source_sha256,
        app.state.settings,
    )
    app.state.store.execute(
        "UPDATE job_attempts SET heartbeat=?,started=? WHERE id=?",
        (time.time() - 180, time.time() - 180, job["current_attempt"]),
    )
    app.state.store.execute(
        "INSERT INTO settings VALUES ('last_backup',?)",
        (str(time.time() - 3 * app.state.settings.backup_interval),),
    )
    app.state.ops.health_check()
    alerts = app.state.store.all("SELECT kind FROM alerts")
    assert {"heartbeat", "backup_stale", "orphan"} <= {row["kind"] for row in alerts}
    app.state.ops.health_check()
    assert len(app.state.store.all("SELECT * FROM alerts")) == len(alerts)


def test_performance_controls_are_validated_and_pinned_for_retry(portal):
    app, client = portal
    admin(client)
    ready_job(app, client)
    profile = {
        "practice_replay_fps": 0.4,
        "official_replay_fps": 0.2,
        "spectator_view": False,
        "jpeg_quality": 60,
    }
    assert post(client, "/api/admin/performance", profile).status_code == 200
    assert (
        post(client, "/api/admin/performance", {**profile, "official_replay_fps": 0}).status_code
        == 422
    )
    job = claim(
        app.state.store,
        {"arena-python-v1": "sha256:test"},
        app.state.queue.source_sha256,
        app.state.settings,
    )
    saved = json.loads(
        app.state.store.one(
            "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
        )["snapshot"]
    )
    assert saved["performance"] == profile
    assert (
        post(client, "/api/admin/performance", {**profile, "jpeg_quality": 80}).status_code == 409
    )


def test_container_flags_bound_memory_filesystem_and_namespace_resources(portal):
    app, _ = portal
    flags = runtime_flags(app.state.settings)
    assert flags[flags.index("--memory") : flags.index("--memory") + 2] == ["--memory", "1024m"]
    assert "core=0:0" in flags and "--read-only" in flags and "32m" in flags
    assert any("nodev" in value and "size=128m" in value for value in flags)
    assert "unconfined" not in flags and "--privileged" not in flags and "--pid" not in flags


def test_package_single_file_limit_is_checked_before_extraction(portal, tmp_path):
    app, _ = portal
    archive = tmp_path / "model.zip"
    archive.write_bytes(template_zip("arena-python-v1"))
    with pytest.raises(PackageError, match="单文件"):
        inspect_package(archive, tmp_path / "out", replace(app.state.settings, max_model_bytes=8))
    assert not (tmp_path / "out").exists()


def test_new_operations_and_security_endpoints_are_admin_only(portal):
    app, client = portal
    admin(client)
    code = post(client, "/api/admin/invites").json()["code"]
    register(client, code, "monitor_player")
    for url in (
        "/api/admin/runs",
        "/api/admin/security",
        "/api/admin/backups",
        "/api/admin/operations",
    ):
        assert client.get(url).status_code == 403
    assert (
        post(client, "/api/admin/security", {"environment": "arena-python-v1"}).status_code == 403
    )
    login(client, "organizer")
    assert post(client, "/api/admin/competition-mode", {"enabled": True}).status_code == 200
    assert (
        post(client, "/api/admin/security", {"environment": "arena-python-v1"}).status_code == 409
    )


def test_camera_contacts_and_static_batching_preserve_world_physics():
    import mujoco
    import numpy as np
    from embodied_arena.config import MatchConfig
    from embodied_arena.engine import Arena

    original = Arena(MatchConfig(scene="cyber_city", batch_decorations=False), cameras=False)
    batched = Arena(MatchConfig(scene="cyber_city", batch_decorations=True), cameras=False)
    try:
        assert batched.model.ngeom < original.model.ngeom
        np.testing.assert_array_equal(original.data.qpos, batched.data.qpos)
        for _ in range(5):
            for arena in (original, batched):
                arena.step([{"joint_targets": r.home, "fire": False} for r in arena.robots])
            np.testing.assert_array_equal(original.data.qpos, batched.data.qpos)
            for pid in (0, 1):
                expected = [0, 0]
                for contact in batched.data.contact:
                    for gid in (contact.geom1, contact.geom2):
                        name = batched.model.body(int(batched.model.geom_bodyid[gid])).name or ""
                        for side, index in (("left", 0), ("right", 1)):
                            if name.startswith(batched.robots[pid].prefix + side + "_ankle"):
                                expected[index] += 1
                assert batched.observation(pid)["proprio"]["foot_contacts"] == expected
        rng = np.random.default_rng(27)
        for _ in range(100):
            point = rng.uniform([-25, -10, 0.4], [25, 40, 3])
            direction = rng.normal(size=3)
            direction /= np.linalg.norm(direction)
            distances = []
            for arena in (original, batched):
                distances.append(
                    mujoco.mj_ray(
                        arena.model,
                        arena.data,
                        point,
                        direction,
                        np.array([1, 0, 0, 1, 1, 1], dtype=np.uint8),
                        1,
                        -1,
                        np.array([-1], dtype=np.int32),
                    )
                )
            assert distances[0] == pytest.approx(distances[1], abs=2e-5)
    finally:
        original.close()
        batched.close()


def test_terminating_a_check_allows_manual_recheck_and_keeps_history_immutable(portal):
    app, client = portal
    admin(client)
    submission = upload(client)
    job = claim(
        app.state.store,
        {"arena-python-v1": "sha256:test"},
        app.state.queue.source_sha256,
        app.state.settings,
    )
    assert post(client, f"/api/admin/jobs/{job['id']}/terminate").status_code == 200
    assert (
        app.state.store.one("SELECT state FROM submissions WHERE id=?", (submission["id"],))[
            "state"
        ]
        == "waiting_check"
    )
    finish(app.state.store, job["id"])
    assert post(client, f"/api/submissions/{submission['id']}/recheck").status_code == 200
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        app.state.store.execute("DELETE FROM job_state_events WHERE job_id=?", (job["id"],))
