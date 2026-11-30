"""Audit failures must never become zero-vulnerability approvals."""

import copy
import hashlib
import json
from datetime import datetime, timezone

import pytest
from embodied_arena.platform.runtime_rootfs import SOURCES
from embodied_arena.platform.security import SecurityAudit, analyze_scan, verify_provenance

from tests.test_platform import admin

IMAGE = "sha256:" + "a" * 64
NOW = datetime(2026, 11, 27, 6, tzinfo=timezone.utc).timestamp()


def report():
    return {
        "Metadata": {"ImageID": IMAGE},
        "Results": [
            {
                "Class": "os-pkgs",
                "Type": "debian",
                "Vulnerabilities": [
                    {"VulnerabilityID": "CVE-example", "PkgName": "libc6", "Severity": "MEDIUM"}
                ],
            },
            {"Class": "lang-pkgs", "Type": "python-pkg"},
        ],
    }


def version(updated="2026-11-26T06:00:00Z"):
    return {"Version": "0.76.2", "VulnerabilityDB": {"UpdatedAt": updated}}


def test_no_fix_records_are_retained_without_claiming_clean_scan():
    result = analyze_scan(report(), IMAGE, version(), NOW)
    assert result["verdict"] == "monitor" and result["vulnerabilities"]["MEDIUM"] == 1
    assert result["unfixed_records"] == 1 and result["fixable_records"] == 0
    assert result["database_age_hours"] == 24


@pytest.mark.parametrize("severity,fix", [("HIGH", None), ("CRITICAL", None), ("LOW", "2.0")])
def test_high_or_fixable_findings_require_action(severity, fix):
    data = report()
    data["Results"][0]["Vulnerabilities"][0].update(Severity=severity, FixedVersion=fix)
    assert analyze_scan(data, IMAGE, version(), NOW)["verdict"] == "action_required"


@pytest.mark.parametrize("classes", [[], ["os-pkgs"], ["lang-pkgs"]])
def test_missing_dependency_detection_is_rejected(classes):
    data = report()
    data["Results"] = [r for r in data["Results"] if r["Class"] in classes]
    with pytest.raises(RuntimeError, match="缺少"):
        analyze_scan(data, IMAGE, version(), NOW)


@pytest.mark.parametrize(
    "updated",
    [None, "invalid", "2026-11-26T06:00:00", "2026-11-20T06:00:00Z", "2026-12-01T06:00:00Z"],
)
def test_stale_or_unverifiable_database_is_rejected(updated):
    with pytest.raises(RuntimeError, match="漏洞库"):
        analyze_scan(report(), IMAGE, version(updated), NOW)


def test_scan_identity_and_unknown_severity():
    with pytest.raises(RuntimeError, match="身份"):
        analyze_scan(report(), "sha256:other", version(), NOW)
    data = report()
    data["Results"][0]["Vulnerabilities"][0]["Severity"] = "UNRECOGNIZED"
    assert analyze_scan(data, IMAGE, version(), NOW)["vulnerabilities"]["UNKNOWN"] == 1


def test_v2_provenance_cannot_be_omitted_or_modified():
    verify_provenance("arena-python-v2", {"provenance": {"custom_libraries": SOURCES}})
    verify_provenance("arena-python-v1", {"provenance": None})
    with pytest.raises(RuntimeError, match="来源"):
        verify_provenance("arena-python-v2", {"provenance": None})
    changed = copy.deepcopy(SOURCES)
    changed[0]["sha256"] = "tampered"
    with pytest.raises(RuntimeError, match="来源"):
        verify_provenance("arena-python-v2", {"provenance": {"custom_libraries": changed}})


def test_per_environment_reports_survive_restart_and_api_selection(portal):
    app, client = portal
    admin(client)
    settings = app.state.settings
    folder = settings.data / "security/summaries"
    for environment in ("arena-python-v1", "arena-python-v2"):
        key = hashlib.sha256(environment.encode()).hexdigest()
        data = {
            "state": "completed",
            "environment": environment,
            "database": version()["VulnerabilityDB"],
        }
        (folder / (key + ".json")).write_text(json.dumps(data), encoding="utf-8")
    loaded = SecurityAudit(app.state.store, settings)
    assert loaded.snapshot("arena-python-v1")["environment"] == "arena-python-v1"
    assert len(loaded.snapshot()["environments"]) == 2
    app.state.queue.security = loaded
    assert (
        client.get("/api/admin/security?environment=arena-python-v1").json()["environment"]
        == "arena-python-v1"
    )
    assert client.get("/api/admin/security?environment=unknown").status_code == 404


def test_corrupt_previous_report_does_not_prevent_service_start(portal):
    app, _ = portal
    (app.state.settings.data / "security/latest.json").write_text("invalid", encoding="utf-8")
    loaded = SecurityAudit(app.state.store, app.state.settings)
    assert loaded.state["state"] == "failed"


def test_failed_start_releases_scanner_lock(portal, monkeypatch):
    app, _ = portal
    app.state.store.execute("UPDATE environments SET image_id=?", (IMAGE,))
    audit = app.state.queue.security

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr("embodied_arena.platform.security.write_report", fail)
    with pytest.raises(OSError, match="disk full"):
        audit.start("arena-python-v1")
    assert not audit.lock.locked() and audit.state["state"] == "failed"
