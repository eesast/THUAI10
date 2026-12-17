import io
import queue
import subprocess
import sys
import zipfile
from unittest.mock import Mock

import numpy as np
import pytest
from embodied_arena.config import CAPI_ROOT
from embodied_arena.platform import isolation, starter
from embodied_arena.platform.packages import inspect_package, template_zip
from embodied_arena.platform.protocol import dumps, loads, validate_action, validate_team_action
from embodied_arena.platform.robot_contract import descriptor
from embodied_arena.platform.settings import Settings
from embodied_arena.platform.team_api import team_template

from CAPI.python.mujoco.actions import action, robot_action, team_action
from CAPI.python.mujoco.joints import JointMap
from CAPI.python.mujoco.policy import gravity, walk_command


def test_solo_and_team_round_trip():
    q = np.arange(29, dtype=np.float32)
    solo = action(q, fire=True)
    q[:] = 0
    received = validate_action(loads(dumps(solo)))
    np.testing.assert_array_equal(received["joint_targets"], np.arange(29))
    assert received["fire"] is True
    for request in ("scan", "pickup", "transfer", "accept", "drop", "upload", "control", None):
        pair = team_action(robot_action(q, interact=request, shield=True), None, choice=2)
        result = validate_team_action(loads(dumps(pair)), [q, q + 1])
        first, second = result["robots"]
        assert result["choice"] == 2 and first["shield"] and first["interact"] == request
        np.testing.assert_array_equal(second["joint_targets"], q + 1)


@pytest.mark.parametrize(
    "bad", [np.zeros(28), np.zeros((29, 1)), [True] * 29, ["0"] * 29, [np.inf] * 29, [np.nan] * 29]
)
def test_bad_targets(bad):
    with pytest.raises(ValueError, match="joint_targets"):
        action(bad)


def test_bad_controls():
    q = np.zeros(29)
    for kwargs in ({"fire": 1}, {"shield": "False"}, {"interact": "run"}):
        with pytest.raises(ValueError):
            robot_action(q, **kwargs)
    for choice in (True, -1, 3):
        with pytest.raises(ValueError):
            team_action(None, None, choice=choice)
    with pytest.raises(ValueError):
        team_action({"joint_targets": q, "unexpected": 0}, None)


def test_joint_permutation():
    names = descriptor()["joint_names"]
    rotated = names[1:] + names[:1]
    mapping = JointMap(names, rotated)
    q = np.arange(29)
    assert mapping.matches(names) and not mapping.matches(rotated)
    np.testing.assert_array_equal(mapping.to_controller(q), np.roll(q, -1))
    np.testing.assert_array_equal(mapping.to_observation(mapping.to_controller(q)), q)
    for other in (names[:-1], names[:-1] + names[:1], names[:-1] + ["unknown"]):
        with pytest.raises(ValueError):
            JointMap(names, other)
    with pytest.raises(ValueError):
        mapping.to_controller(q[:-1])


def test_team_fallback_is_not_reordered_twice(monkeypatch):
    agent = Mock(responses=queue.Queue())
    monkeypatch.setattr(isolation, "Agent", Mock(return_value=agent))
    names = descriptor()["joint_names"]
    q = np.arange(29, dtype=float)
    agent.receive.side_effect = [
        {"id": 0, "ok": True},
        {"id": 1, "action": team_action(robot_action(q, fire=True), None)},
        {"id": 2, "action": team_action(None, robot_action(q))},
    ]
    pool = isolation.IsolatedPool(
        ["team"],
        "image",
        Settings(),
        "installation",
        "job",
        {"rules_version": "2.4"},
        [q, q],
        joint_orders=[names[::-1]],
    )
    obs = [{"robots": [{"proprio": {"joint_names": names}}] * 2}]
    first = pool.act(obs, strict=True)[0]["robots"]
    second = pool.act(obs, strict=True)[0]["robots"]
    np.testing.assert_array_equal(first[1]["joint_targets"], q)
    for robot in second:
        np.testing.assert_array_equal(robot["joint_targets"], q[::-1])
        assert not robot["fire"]


def test_walking_commands_without_inference_runtime():
    assert gravity([1, 0, 0, 0]) == [0, 0, -1]
    obs = {"game": {"alive": True}, "visual": None}
    np.testing.assert_array_equal(walk_command(obs, 2), np.zeros(3))
    np.testing.assert_array_equal(walk_command(obs, 3, speed=1), [0.25, 0, 0])
    obs["visual"] = {"depth": np.ones((6, 6))}
    np.testing.assert_array_equal(walk_command(obs, 3), [0, 0, 0.25])
    np.testing.assert_array_equal(walk_command(obs, 3, avoid_obstacles=False), [0.15, 0, 0])
    obs["game"]["alive"] = False
    np.testing.assert_array_equal(walk_command(obs, 3), np.zeros(3))


@pytest.mark.parametrize("build", [template_zip, team_template, starter.walking_zip])
def test_download_runs_from_its_own_files(build, tmp_path, monkeypatch):
    if build is starter.walking_zip:
        monkeypatch.setattr(starter, "ROOT", tmp_path)
        weights = tmp_path / "third_party/holosoma"
        weights.mkdir(parents=True)
        (weights / "fastsac_g1_29dof.onnx").write_bytes(b"test fixture")
        (weights / "LICENSE").write_text("test fixture")
    settings = Settings()
    payload = build(settings.environment)
    with zipfile.ZipFile(io.BytesIO(payload)) as package:
        for name in ("api.py", "actions.py", "joints.py", "API.md"):
            assert package.read(name) == (CAPI_ROOT / name).read_bytes()
    folder = tmp_path / "download"
    inspect_package(io.BytesIO(payload), folder, settings)
    # Only run the repository's own generated templates, never uploaded policies.
    script = """
import json
import sys
from types import SimpleNamespace
import numpy as np
from policy import Policy
from pathlib import Path

if Path("starter.json").exists():
    def run(_, inputs):
        assert inputs["actor_obs"].shape == (1, 100)
        return [np.zeros(29)]
    sys.modules["onnxruntime"] = SimpleNamespace(
        SessionOptions=SimpleNamespace,
        InferenceSession=lambda *args, **kwargs: SimpleNamespace(run=run),
    )
robot = json.loads(Path("robot.json").read_text(encoding="utf-8"))
p = dict(q=np.zeros(29), dq=np.zeros(29), gyro=np.zeros(3), base_quat=[1,0,0,0],
         joint_names=robot["joint_names"][::-1])
obs = dict(proprio=p, time=0, reset_count=0, visual=None, game={"alive": True})
policy = Policy(player_id=0, config={})
if json.loads(Path("submission.json").read_text(encoding="utf-8"))["api_version"] == 2:
    result = policy.act(dict(robots=[obs, obs], mission={"selected": None}))
    assert result["choice"] == 0 and len(result["robots"]) == 2
    for item in result["robots"]:
        np.testing.assert_array_equal(item["joint_targets"], p["q"])
else:
    result = policy.act(obs)
    expected = robot["home"][::-1] if Path("starter.json").exists() else p["q"]
    np.testing.assert_array_equal(result["joint_targets"], expected)
"""
    subprocess.run([sys.executable, "-B", "-c", script], cwd=folder, check=True, timeout=30)
