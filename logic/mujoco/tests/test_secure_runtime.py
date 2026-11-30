"""New runtime identity and compatibility with immutable legacy submissions."""

import io
import json
import zipfile

from embodied_arena.config import DOCKER_ROOT
from embodied_arena.platform.environments import PROFILES, initialize
from embodied_arena.platform.packages import inspect_package, template_zip
from embodied_arena.platform.settings import Settings
from embodied_arena.platform.store import Store


def test_new_install_uses_fixed_new_runtime_identity(tmp_path):
    settings = Settings(data=tmp_path)
    assert settings.environment == "arena-python-v2" and settings.image == "thuai10-mujoco-policy:2"
    assert PROFILES[settings.environment]["dockerfile"] == "Dockerfile.secure"
    text = (DOCKER_ROOT / "Dockerfile.secure").read_text(encoding="utf-8")
    assert "@sha256:" in text and "FROM scratch" in text
    assert "pip uninstall -y pip" in text


def test_environment_override_selects_matching_image(monkeypatch):
    monkeypatch.delenv("ARENA_POLICY_IMAGE", raising=False)
    monkeypatch.setenv("ARENA_ENVIRONMENT", "arena-python-v1")
    assert Settings.from_env().image == "thuai10-mujoco-policy:1"
    monkeypatch.setenv("ARENA_ENVIRONMENT", "arena-python-v2")
    assert Settings.from_env().image == "thuai10-mujoco-policy:2"
    monkeypatch.setenv("ARENA_POLICY_IMAGE", "sha256:operator-pinned")
    assert Settings.from_env().image == "sha256:operator-pinned"


def test_registering_v2_keeps_old_fixed_environment_and_submissions(tmp_path):
    store = Store(tmp_path)
    old = Settings(data=tmp_path, environment="arena-python-v1", image="thuai10-mujoco-policy:1")
    initialize(store, old)
    store.execute(
        "UPDATE environments SET image_id=? WHERE id=?", ("sha256:legacy", "arena-python-v1")
    )
    store.execute("INSERT INTO settings VALUES (?,?)", ("image:arena-python-v1", "sha256:legacy"))
    initialize(store, Settings(data=tmp_path))
    assert (
        store.one("SELECT image_id FROM environments WHERE id='arena-python-v1'")["image_id"]
        == "sha256:legacy"
    )
    assert store.setting("image:arena-python-v1") == "sha256:legacy"
    assert (
        store.one("SELECT image FROM environments WHERE id='arena-python-v2'")["image"]
        == "thuai10-mujoco-policy:2"
    )


def test_v2_template_is_accepted_without_rewriting_v1(tmp_path):
    archive = tmp_path / "v2.zip"
    archive.write_bytes(template_zip("arena-python-v2"))
    manifest, _ = inspect_package(archive, tmp_path / "submission", Settings(data=tmp_path))
    assert manifest["environment"] == "arena-python-v2"
    with zipfile.ZipFile(io.BytesIO(template_zip("arena-python-v1"))) as legacy:
        assert json.loads(legacy.read("submission.json"))["environment"] == "arena-python-v1"
