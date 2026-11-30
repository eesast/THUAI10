"""2.4 scoring and gameplay boundaries, independent of participants' strategies."""

import copy
import io
import json
import zipfile

import numpy as np
import pytest
from embodied_arena.config import MatchConfig
from embodied_arena.crisis_rules import CrisisReferee
from embodied_arena.crisis_world import objects
from embodied_arena.platform.packages import inspect_package
from embodied_arena.platform.protocol import validate_team_action
from embodied_arena.platform.team_api import team_template
from embodied_arena.platform.team_scoring import verify_scorecard

from tests.test_platform import admin, login, mark_ready, post, register


def referee():
    return CrisisReferee(objects(7))


def hold(r, pid, time, op, key, seconds, recipient=None):
    for step in range(round(seconds / 0.02)):
        r.interact(pid, time + step * 0.02, op, key, 0.02, recipient)


def complete(r, team, round_, time):
    r.select(team, time, 0)
    card = r.cards(team, round_)[0]
    hold(r, team * 2, time, "scan", card["clue"], 0.6)
    key = f"cargo-{team}-{round_}"
    hold(r, team * 2, time + 3, "scan", key, 0.6)
    hold(r, team * 2, time + 4, "pickup", key, 1)
    hold(r, team * 2, time + 6, "upload", card["delivery"], 2)


def test_mission_stages_deliver_once_and_keep_shared_progress():
    r = referee()
    complete(r, 0, 0, 0)
    assert r.teams[0]["breakdown"]["mission"] == 15
    assert r.recovery == 5 and r.players[0].bag is None
    hold(r, 0, 10, "upload", r.cards(0, 0)[0]["delivery"], 2)
    assert r.recovery == 5
    r.tick(360)
    card = verify_scorecard(r.events, r.result())
    assert card["verified"] and r.result()["scores"] == [-15, -30, -30, -30]


def test_shared_objective_and_personal_cap_do_not_block_rescue():
    r = referee()
    for round_ in range(3):
        for team in range(4):
            complete(r, team, round_, round_ * 120)
    assert r.saved and r.recovery == 60
    for index in range(8):
        cargo = r.items[f"public-{index}"]
        cargo["certified"].append(0)
        hold(r, 0, 310 + index * 4, "pickup", cargo["id"], 1)
        hold(r, 0, 311 + index * 4, "upload", "dock-0", 2)
    assert r.recovery == 100 and r.teams[0]["breakdown"]["cargo"] == 30
    r.tick(360)
    verify_scorecard(r.events, r.result())
    assert all(t["penalty"] == 0 for t in r.result()["teams"])


def test_fake_and_wrong_phase_cannot_generate_reward():
    r = referee()
    r.select(0, 0, 0)
    hold(r, 0, 0, "scan", "cargo-0-0", 0.6)
    hold(r, 0, 3, "pickup", "cargo-0-0", 1)
    hold(r, 0, 5, "scan", "fake-0-0", 0.6)
    assert r.recovery == 0 and r.players[0].bag is None
    assert sum(r.teams[0]["breakdown"].values()) == 0


def test_rotation_rotates_task_packs_as_well_as_spawns():
    first = {i["id"]: i for i in objects(7, 0)}
    for rotation in range(4):
        later = {i["id"]: i for i in objects(7, rotation)}
        r = CrisisReferee(list(later.values()), 7, 360, rotation)
        for pack in range(4):
            team = (pack - rotation) % 4
            for round_ in range(3):
                assert (
                    first[f"cargo-{pack}-{round_}"]["position"]
                    == later[f"cargo-{team}-{round_}"]["position"]
                )
                assert (
                    r.cards(team, round_)[0]["clue"]
                    == CrisisReferee(list(first.values())).cards(pack, round_)[0]["clue"]
                )


def test_mission_expiry_and_public_theft():
    r = referee()
    r.items["cargo-0-0"]["carrier"] = 0
    r.items["cargo-0-0"]["state"] = "carried"
    r.players[0].bag = "cargo-0-0"
    r.tick(120)
    assert r.players[0].bag is None and r.items["cargo-0-0"]["state"] == "expired"
    r.items["public-0"]["certified"] = [0, 1]
    hold(r, 0, 121, "pickup", "public-0", 1)
    r.damage(0, 100, 123, "traffic")
    assert r.items["public-0"]["state"] == "ground"
    hold(r, 2, 124, "pickup", "public-0", 1)
    hold(r, 2, 126, "upload", "dock-1", 2)
    assert r.recovery == 5 and r.teams[1]["breakdown"]["cargo"] == 7.5
    assert all(t["breakdown"]["combat"] == 0 for t in r.teams)


def test_multi_team_damage_credits_shield_and_friendly_fire():
    r = referee()
    r.shield(6, 0, True)
    r.shoot(0, {0: 6, 2: 6})
    assert r.players[6].health == 100 and r.players[6].shield == 0
    r.shield(6, 0.02, False)
    r.shoot(1, {0: 6, 2: 6})
    r.shoot(2, {0: 6, 2: 6})
    r.shoot(3, {0: 6})
    assert r.players[6].health == 0
    assert r.teams[0]["breakdown"]["combat"] == 1.2
    assert r.teams[1]["breakdown"]["combat"] == 0.8
    r.shoot(4, {0: 1})
    assert r.players[1].health == 100


def test_same_frame_mutual_destruction_and_penalty_idempotence():
    r = referee()
    r.players[0].health = r.players[2].health = 20
    r.shoot(0, {0: 2, 2: 0})
    assert r.players[0].health == r.players[2].health == 0
    r.tick(360)
    count = len(r.events)
    r.tick(360)
    assert len(r.events) == count
    verify_scorecard(r.events, r.result())


def test_control_team_not_robot_count_and_contested_pause():
    r = referee()
    for step in range(500):
        r.control(60 + step * 0.02, [0, 0], 0.02)
    assert r.teams[0]["breakdown"]["control"] == 3
    r.control(120, [0, 1], 0.02)
    assert r.teams[0]["breakdown"]["control"] == 3


def test_scorecard_rejects_result_tampering_and_duplicate_credit():
    r = referee()
    r.tick(360)
    result = r.result()
    changed = copy.deepcopy(result)
    changed["scores"][0] = 99
    with pytest.raises(ValueError, match="ledger"):
        verify_scorecard(r.events, changed)
    with pytest.raises(ValueError, match="Duplicate"):
        verify_scorecard(r.events + [r.events[0]], result)


def test_team_wire_contract_rejects_bad_shape_and_clears_missing_robot():
    valid = {"robots": [{"joint_targets": np.zeros(29), "fire": False}, None]}
    action = validate_team_action(valid, [np.ones(29), np.ones(29)])
    assert np.array_equal(action["robots"][1]["joint_targets"], np.ones(29))
    with pytest.raises(ValueError):
        validate_team_action({"robots": [{}, {}]})
    with pytest.raises(ValueError):
        validate_team_action(valid | {"choice": True}, [np.ones(29)] * 2)


def test_public_scan_independent_of_private_choice_and_deadline_is_exclusive():
    r = referee()
    hold(r, 0, 0, "scan", "public-0", 0.6)
    assert 0 in r.items["public-0"]["certified"]
    r.select(0, 0, 0)
    r.teams[0]["stages"][0] = 2
    r.players[0].bag = "cargo-0-0"
    r.items["cargo-0-0"].update(state="carried", carrier=0)
    hold(r, 0, 118, "upload", r.cards(0, 0)[0]["delivery"], 2)
    assert r.recovery == 0


def test_joint_cache_preserves_dynamic_cards_and_resends_changed_reference_set():
    from embodied_arena.platform.wirecache import ObservationCache

    cache = ObservationCache()
    obs = {
        "robots": [
            {"visual": {"time": 0.0, "rgb": np.ones((2, 2, 3), dtype=np.uint8)}} for _ in range(2)
        ],
        "mission": {
            "cards": [
                {"deadline": 120, "reference_rgb": np.ones((2, 2, 3), dtype=np.uint8), "choice": 0}
            ],
            "stage": 0,
        },
        "public_tasks": [{"id": "public-0", "reference_rgb": np.ones((2, 2, 3), dtype=np.uint8)}],
    }
    first, state = cache.prepare({"op": "act", "observation": obs})
    cache.commit(state)
    obs["mission"]["stage"] = 1
    second, state = cache.prepare({"op": "act", "observation": obs})
    assert second["reuse_robot_visual"] == [True, True] and second["reuse_team_references"]
    assert second["observation"]["mission"]["stage"] == 1
    assert "reference_rgb" in obs["mission"]["cards"][0]
    assert "reference_rgb" not in second["observation"]["mission"]["cards"][0]
    obs["public_tasks"] = []
    fresh, _ = cache.prepare({"op": "act", "observation": obs})
    assert not fresh.get("reuse_team_references")


def test_team_package_and_four_way_schedule_permissions(portal, tmp_path):
    app, client = portal
    admin(client)
    code = post(client, "/api/admin/invites", {"uses": 4}).json()["code"]
    users = []
    ids = []
    for i in range(4):
        user = register(client, code, f"team_user_{i}")
        users.append(user["id"])
        archive = team_template("arena-python-v1")
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            assert json.loads(z.read("submission.json"))["api_version"] == 2
        path = tmp_path / f"team-{i}.zip"
        path.write_bytes(archive)
        inspect_package(path, tmp_path / f"out-{i}", app.state.settings)
        sub = post(client, "/api/submissions", raw=archive).json()
        mark_ready(app, sub)
        assert post(client, "/api/teams", {"name": f"救援队{i}"}).status_code == 200
        assert post(client, "/api/entries", {"submission_id": sub["id"]}).status_code == 200
        ids.append(client.get("/api/teams").json()[-1]["id"])
    assert post(client, "/api/admin/team-matches", {"teams": ids}).status_code == 403
    login(client, "organizer")
    response = post(client, "/api/admin/team-matches", {"teams": ids})
    assert response.status_code == 200, response.text
    jobs = response.json()["jobs"]
    assert len(jobs) == 4
    assert {
        r["spawn_rotation"]
        for r in app.state.store.all(
            "SELECT * FROM jobs WHERE rules_version='2.4' AND kind='official'"
        )
    } == {0, 1, 2, 3}
    for name in ("team_user_2", "team_user_3"):
        login(client, name)
        assert client.get("/api/jobs/" + jobs[0]).status_code == 200
        assert client.get("/api/jobs/" + jobs[0] + "/scorecard").status_code == 409
        assert client.get("/api/jobs/" + jobs[0] + "/frames/0").status_code == 409
    assert client.get("/arena").status_code == 200


@pytest.mark.parametrize("rotation", range(4))
def test_eight_robot_physics_and_joint_observation_no_truth(tmp_path, rotation):
    from embodied_arena.crisis_engine import CrisisArena

    arena = CrisisArena(
        MatchConfig(
            rules_version="2.4", duration=0.04, spawn_rotation=rotation, render_shadows=False
        ),
        cameras=False,
    )
    try:
        assert len(arena.robots) == 8 and arena.model.nu == 232
        observation = arena.observation(3)
        assert len(observation["robots"]) == 2 and "position" not in observation
        actions = [
            {
                "robots": [
                    {"joint_targets": r.home, "fire": False}
                    for r in arena.robots[i * 2 : i * 2 + 2]
                ]
            }
            for i in range(4)
        ]
        arena.step(actions)
        arena.step(actions)
        result = arena.save(tmp_path)
        assert len(result["scores"]) == 4 and result["city"]["takeover"]
        verify_scorecard(arena.referee.events, result)
        assert (tmp_path / "tactics.json").exists()
    finally:
        arena.close()


def test_transfer_cannot_accept_while_firing_and_fall_drop_stays_at_origin():
    import mujoco
    from embodied_arena.city import hiding_spots
    from embodied_arena.crisis_engine import CrisisArena

    arena = CrisisArena(MatchConfig(rules_version="2.4", duration=1), cameras=False)
    try:
        actions = [
            {"robots": [{"joint_targets": r.home, "fire": False} for r in arena.robots[i : i + 2]]}
            for i in range(0, 8, 2)
        ]
        p = arena.referee.players[0]
        item = arena.referee.items["public-0"]
        p.bag = item["id"]
        item.update(state="carried", carrier=0)
        p.hold = ("transfer", item["id"], 1)
        p.held_since = -2
        first, second = arena.robots[:2]
        arena.data.qpos[second.root_q : second.root_q + 3] = arena.data.qpos[
            first.root_q : first.root_q + 3
        ] + [0, 0.8, 0]
        mujoco.mj_forward(arena.model, arena.data)
        actions[0]["robots"][0]["interact"] = "transfer"
        actions[0]["robots"][1].update(interact="accept", fire=True)
        arena.step(actions)
        assert p.bag == item["id"] and arena.referee.players[1].bag is None

        origin = np.array([*hiding_spots()[0]["search_position"][:2], 0.3])
        arena.data.qpos[first.root_q : first.root_q + 3] = origin
        arena.data.qvel[first.root_v : first.root_v + 6] = 0
        p.down_since = -11
        actions[0]["robots"][0].pop("interact")
        actions[0]["robots"][1].update(interact=None, fire=False)
        mujoco.mj_forward(arena.model, arena.data)
        arena.step(actions)
        event = next(e for e in arena.referee.events if e["type"] == "cargo_drop")
        assert arena.reset_counts[0] == 1 and p.bag is None
        assert np.linalg.norm(np.array(event["origin"]) - origin) < 1
        assert np.linalg.norm(np.array(item["position"]) - origin) < 2
        assert np.linalg.norm(arena.positions()[0] - origin) > 3
    finally:
        arena.close()
