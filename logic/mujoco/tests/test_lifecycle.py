"""Competition exclusivity, durable attempts and real subprocess supervision."""

import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from embodied_arena.platform.lifecycle import artifact_folder, claim, finish, recover
from embodied_arena.platform.store import Store

from tests.test_platform import admin, login, mark_ready, post, register, upload


def practice(app, client):
    submission = upload(client)
    mark_ready(app, submission)
    identifier = post(client, "/api/practices", {"submission_id": submission["id"]}).json()["id"]
    return submission, identifier


def mode(client, enabled):
    return post(client, "/api/admin/competition-mode", {"enabled": enabled})


def attempt(app):
    # Seeded ready image only tests scheduling; it never bypasses the real runner.
    return claim(
        app.state.store,
        {"arena-python-v1": "sha256:test"},
        app.state.queue.source_sha256,
        app.state.settings,
    )


def test_competition_cancels_running_and_waiting_tasks_and_gates_all_entries(portal):
    app, client = portal
    admin(client)
    submission, identifier = practice(app, client)
    job = attempt(app)  # The queued check is claimed first.
    response = mode(client, True)
    assert response.status_code == 200
    assert identifier in response.json()["cancelled_jobs"]
    assert (
        app.state.store.one("SELECT state FROM jobs WHERE id=?", (job["id"],))["state"]
        == "cancelled"
    )
    for url, body in (
        ("/api/practices", {"submission_id": submission["id"]}),
        (f"/api/submissions/{submission['id']}/recheck", {}),
        (f"/api/jobs/{identifier}/retry", {}),
        ("/api/admin/queue/toggle", {}),
        ("/api/admin/deploy", {}),
        ("/api/admin/runtimes", {"environment": "arena-torch-cpu-v1"}),
    ):
        assert post(client, url, body).status_code == 409, url
    assert post(client, "/api/submissions", raw=b"invalid zip").status_code == 409
    assert client.get("/api/jobs").status_code == 200
    finish(app.state.store, job["id"])
    assert mode(client, False).status_code == 200
    recover(app.state.store)
    assert (
        app.state.store.one("SELECT state FROM jobs WHERE id=?", (identifier,))["state"]
        == "cancelled"
    )
    assert not app.state.store.one(
        "SELECT id FROM jobs WHERE state IN ('queued','running','preparing')"
    )


def test_mode_survives_store_reload_and_only_admin_can_change_it(portal):
    app, client = portal
    admin(client)
    code = post(client, "/api/admin/invites").json()["code"]
    assert mode(client, True).status_code == 200
    assert Store(app.state.settings.data).setting("competition_mode") == "1"
    register(client, code, "readonly_player")
    assert mode(client, False).status_code == 403
    assert client.get("/api/admin/competition-mode/events").status_code == 403
    assert client.get("/api/environment").json()["competition_mode"]


def test_upload_crossing_mode_transition_is_discarded_even_after_mode_ends(portal, monkeypatch):
    app, client = portal
    admin(client)
    from embodied_arena.platform.lifecycle import set_mode
    from embodied_arena.platform.packages import inspect_package

    def during_upload(archive, target, settings, allowed):
        result = inspect_package(archive, target, settings)
        with app.state.store.connect(write=True) as db:
            set_mode(db, True, "test")
            set_mode(db, False, "test")
        return result

    monkeypatch.setattr("embodied_arena.platform.app.inspect_package", during_upload)
    from embodied_arena.platform.packages import template_zip

    response = post(client, "/api/submissions", raw=template_zip("arena-python-v1"))
    assert response.status_code == 409
    assert not app.state.store.one("SELECT id FROM submissions")
    assert not list((app.state.settings.data / "uploads").glob("*.zip"))
    assert not list((app.state.settings.data / "submissions").iterdir())


def test_claim_is_atomic_and_single_slot_under_parallel_requests(portal):
    app, client = portal
    admin(client)
    practice(app, client)
    barrier = threading.Barrier(2)

    def take():
        barrier.wait()
        return attempt(app)

    with ThreadPoolExecutor(2) as pool:
        jobs = list(pool.map(lambda _: take(), range(2)))
    assert sum(job is not None for job in jobs) == 1
    assert app.state.store.one("SELECT count(*) AS n FROM job_attempts")["n"] == 1
    assert mode(client, True).status_code == 200
    assert attempt(app) is None


def official(app, client):
    submission, identifier = practice(app, client)
    # Scheduling fixtures use one version twice; public APIs still require distinct players.
    app.state.store.execute("UPDATE jobs SET kind='official' WHERE id=?", (identifier,))
    assert mode(client, True).status_code == 200
    return identifier


def test_official_retry_keeps_each_attempt_and_caps_at_two_retries(portal):
    app, client = portal
    admin(client)
    identifier = official(app, client)
    snapshots = []
    folders = []
    for index in range(3):
        job = attempt(app)
        assert job["id"] == identifier
        folder = artifact_folder(app.state.store, identifier)
        folder.mkdir(parents=True)
        (folder / "executor.log").write_text(f"failure {index}")
        folders.append(folder)
        snapshots.append(
            app.state.store.one(
                "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
            )["snapshot"]
        )
        finish(app.state.store, identifier, "process_exit", -1)
    assert len(set(snapshots)) == 1
    assert len(set(folders)) == 3
    assert all(
        (folder / "executor.log").read_text() == f"failure {i}" for i, folder in enumerate(folders)
    )
    assert app.state.store.one("SELECT state,attempts FROM jobs WHERE id=?", (identifier,)) == {
        "state": "failed",
        "attempts": 2,
    }
    assert attempt(app) is None
    records = client.get(f"/api/jobs/{identifier}/attempts").json()["attempts"]
    assert [a["number"] for a in records] == [1, 2, 3]
    assert all(a["exit_code"] == -1 and a["finished"] for a in records)


def test_cancelled_official_is_not_retried_and_mode_needs_manual_exit(portal):
    app, client = portal
    admin(client)
    identifier = official(app, client)
    attempt(app)
    assert mode(client, False).status_code == 409
    assert post(client, f"/api/jobs/{identifier}/cancel").status_code == 200
    assert post(client, f"/api/jobs/{identifier}/retry").status_code == 409
    finish(app.state.store, identifier, "cancelled", 0)
    assert app.state.store.setting("competition_mode") == "1"
    assert attempt(app) is None
    assert mode(client, False).status_code == 200


def test_recovery_records_interruption_and_keeps_original_snapshot(portal):
    app, client = portal
    admin(client)
    official(app, client)
    first = attempt(app)
    recover(app.state.store)
    previous = app.state.store.one(
        "SELECT * FROM job_attempts WHERE id=?", (first["current_attempt"],)
    )
    assert previous["state"] == "interrupted" and previous["reason"] == "service_restart"
    second = attempt(app)
    assert second["current_attempt"] != first["current_attempt"]
    assert second["seed"] == first["seed"]
    assert app.state.store.setting("competition_mode") == "1"


def test_attempt_logs_and_hidden_configuration_obey_player_permissions(portal):
    app, client = portal
    admin(client)
    code = post(client, "/api/admin/invites", {"uses": 2}).json()["code"]
    register(client, code, "attempt_owner")
    submission, identifier = practice(app, client)
    # Finish the check fixture, then claim the practice.
    check = attempt(app)
    app.state.store.update_job(check["id"], state="completed")
    finish(app.state.store, check["id"])
    job = attempt(app)
    folder = artifact_folder(app.state.store, identifier)
    folder.mkdir(parents=True)
    (folder / "player-0.log").write_text("my-private-policy")
    records = client.get(f"/api/jobs/{identifier}/attempts").json()["attempts"]
    assert "snapshot" not in records[0] and "pid" not in records[0]
    url = f"/api/jobs/{identifier}/attempts/{job['current_attempt']}/logs/0"
    assert client.get(url).json()["text"] == "my-private-policy"
    assert (
        client.get(
            f"/api/admin/jobs/{identifier}/attempts/{job['current_attempt']}/executor-log"
        ).status_code
        == 403
    )
    register(client, code, "another_player")
    assert client.get(url).status_code == 404
    assert client.get(f"/api/jobs/{identifier}/attempts").status_code == 404
    login(client, "organizer")
    assert (
        "config" in client.get(f"/api/jobs/{identifier}/attempts").json()["attempts"][0]["snapshot"]
    )


def test_executor_spawn_failure_is_recorded_without_stopping_web(portal, monkeypatch):
    app, client = portal
    admin(client)
    official(app, client)
    job = attempt(app)
    # A stale source digest makes the real child fail before physics or Docker use.
    snapshot = json.loads(
        app.state.store.one(
            "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
        )["snapshot"]
    )
    snapshot["source_sha256"] = "stale"
    app.state.store.execute(
        "UPDATE job_attempts SET snapshot=? WHERE id=?",
        (json.dumps(snapshot), job["current_attempt"]),
    )
    # The child also verifies cleanup; fake only the external Docker command, not the child.
    # Use an invalid executable to exercise spawn failure independently of Docker.
    monkeypatch.setattr("embodied_arena.platform.queue.sys.executable", "missing-executor-for-test")
    monkeypatch.setattr(app.state.queue, "clean_containers", lambda: None)
    with pytest.raises(FileNotFoundError):
        app.state.queue.run(job, job["image_id"])
    assert client.get("/api/environment").status_code == 200
    row = app.state.store.one("SELECT * FROM job_attempts WHERE id=?", (job["current_attempt"],))
    assert row["state"] == "failed" and row["reason"] == "executor_start_failed"


def test_legacy_artifact_directory_remains_readable(portal):
    app, client = portal
    admin(client)
    submission, identifier = practice(app, client)
    folder = app.state.settings.data / "jobs" / identifier
    folder.mkdir(parents=True)
    (folder / "replay.json").write_text('{"fps":2,"frames":[{"time":0}]}')
    assert client.get(f"/api/jobs/{identifier}/replay").json()["frames"] == [{"time": 0}]


def test_cleanup_failure_blocks_next_attempt(portal, monkeypatch):
    app, client = portal
    admin(client)
    practice(app, client)
    monkeypatch.setattr(
        "embodied_arena.platform.queue.docker",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 1, "", "offline"),
    )
    app.state.queue.start()
    time.sleep(0.1)
    app.state.queue.close()
    assert app.state.queue.cleanup_pending
    assert app.state.store.one("SELECT count(*) AS n FROM job_attempts")["n"] == 0


def test_real_child_failure_is_contained_and_retains_its_exit_log(portal, monkeypatch):
    app, client = portal
    admin(client)
    identifier = official(app, client)
    job = attempt(app)
    snapshot = json.loads(
        app.state.store.one(
            "SELECT snapshot FROM job_attempts WHERE id=?", (job["current_attempt"],)
        )["snapshot"]
    )
    snapshot["source_sha256"] = "stale"
    app.state.store.execute(
        "UPDATE job_attempts SET snapshot=? WHERE id=?",
        (json.dumps(snapshot), job["current_attempt"]),
    )
    monkeypatch.setattr(app.state.queue, "clean_containers", lambda: None)
    app.state.queue.run(job, job["image_id"])
    row = app.state.store.one("SELECT * FROM job_attempts WHERE id=?", (job["current_attempt"],))
    assert row["pid"] != os.getpid() and row["exit_code"] != 0
    assert row["state"] == "failed"
    assert (artifact_folder(app.state.store, identifier) / "executor.log").stat().st_size > 0
    assert client.get("/api/environment").status_code == 200


def test_stale_worker_cannot_overwrite_recovered_or_cancelled_job(portal):
    app, client = portal
    admin(client)
    submission, identifier = practice(app, client)
    check = attempt(app)
    worker = Store(app.state.settings.data)
    worker.execution_attempt = check["current_attempt"]
    recover(app.state.store)
    worker.update_job(check["id"], state="completed", result={"wrong": True})
    assert (
        app.state.store.one("SELECT state FROM jobs WHERE id=?", (check["id"],))["state"]
        == "queued"
    )
    mode(client, True)
    worker.update_job(check["id"], state="completed")
    assert (
        app.state.store.one("SELECT state FROM jobs WHERE id=?", (check["id"],))["state"]
        == "cancelled"
    )
