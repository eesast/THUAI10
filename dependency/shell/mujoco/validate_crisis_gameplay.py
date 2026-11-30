"""Trusted state fixtures exercise real MuJoCo geometry and official game actions.

Robots/objects are positioned by this developer-only harness, never by participants.
This validates adjudication, not autonomous navigation quality.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def main():
    import mujoco
    from embodied_arena.config import MatchConfig
    from embodied_arena.crisis_engine import CrisisArena
    from embodied_arena.platform.protocol import validate_team_action
    from embodied_arena.platform.team_scoring import verify_scorecard

    a = CrisisArena(
        MatchConfig(rules_version="2.4", duration=360, seed=7, render_shadows=False), cameras=True
    )
    checks = []
    original_positions = {key: list(item["position"]) for key, item in a.referee.items.items()}

    def check(condition, text):
        assert condition, text
        checks.append(text)
        print(text, flush=True)

    def stand(pid=0):
        a.robots[pid].reset(a.model, a.data)
        mujoco.mj_forward(a.model, a.data)

    def action(op=None, shield=False, fire=False):
        return [
            validate_team_action(
                {
                    "choice": 0,
                    "robots": [
                        {
                            "joint_targets": r.home,
                            "fire": fire if r.pid == 0 else False,
                            "shield": shield if r.pid == 0 else False,
                            "interact": op if r.pid == 0 else None,
                        }
                        for r in a.robots[t * 2 : t * 2 + 2]
                    ],
                }
            )
            for t in range(4)
        ]

    def aim_item(key):
        for other, item in a.referee.items.items():
            if other != key:
                item["position"] = original_positions[other].copy()
        stand()
        r = a.robots[0]
        point = a.data.site_xpos[r.muzzle] + a.data.site_xmat[r.muzzle].reshape(3, 3)[:, 0] * 0.65
        a.referee.items[key]["position"] = point.tolist()
        a.move_items()
        mujoco.mj_forward(a.model, a.data)
        return point

    def act_hold(op, key, steps):
        for _ in range(steps):
            aim_item(key)
            a.step(action(op))

    try:
        check(
            all(a.nav_reached[a.nav_index(r.spawn[:3])] for r in a.robots),
            "All eight actual spawn positions are clear and connected",
        )
        a.referee.select(0, 0, 0)
        clue = a.referee.cards(0, 0)[0]["clue"]
        aim_item(clue)
        check(a.ray(0, 2) == clue, "Real wrist ray reaches a near authentication object")
        image = a.observation(0)["robots"][0]["visual"]["rgb"]
        check(image.shape == (120, 160, 3), "Actual team RGB camera renders real scene")
        act_hold("scan", clue, 32)
        check(
            a.referee.teams[0]["stages"][0] == 1,
            "Sustained real scan resolves the first clue and awards 3 points",
        )
        # Advance game time for the explicit scanner cooldown; physics remains real.
        a.frame = 150
        a.data.time = 3
        act_hold("scan", "cargo-0-0", 32)
        check(
            a.referee.teams[0]["stages"][0] == 2,
            "Correct physical multi-feature carrier authenticates after the clue",
        )
        act_hold("pickup", "cargo-0-0", 52)
        check(
            a.referee.players[0].bag == "cargo-0-0",
            "Real proximity/ray pickup puts one carrier into the robot bag",
        )
        terminal = a.referee.cards(0, 0)[0]["delivery"]
        act_hold("upload", terminal, 102)
        check(
            a.referee.teams[0]["breakdown"]["mission"] == 15 and a.referee.recovery == 5,
            "Real terminal upload scores 15 mission points and five shared recovery points",
        )
        # Ray occlusion: put a neutral solid barrier between muzzle and target.
        point = aim_item("public-0")
        r = a.robots[0]
        start = a.data.site_xpos[r.muzzle].copy()
        mid = int(a.model.body_mocapid[a.model.body("maintenance-0").id])
        barrier_geom = a.model.geom("maintenance-0/barrier").id
        barrier_size = a.model.geom_size[barrier_geom].copy()
        a.model.geom_size[barrier_geom] = [0.08, 0.08, 0.08]
        a.data.mocap_pos[mid] = (start + point) / 2
        mujoco.mj_forward(a.model, a.data)
        check(
            a.ray(0, 2) != "public-0",
            "Physical road-maintenance barrier blocks the authentication ray",
        )
        a.model.geom_size[barrier_geom] = barrier_size
        a.data.mocap_pos[mid] = [-16.7, 15, -20]
        mujoco.mj_forward(a.model, a.data)
        p = a.referee.players[0]
        a.referee.shield(0, a.time, True)
        before = p.health
        a.referee.shoot(a.time, {2: 0, 4: 0})
        check(
            p.health == before and p.shield == 0,
            "Two enemy-team hits consume the real robot shield before health",
        )
        a.referee.shield(0, a.time, False)
        a.referee.items["public-0"]["certified"].append(0)
        a.referee.items["public-0"].update(state="carried", carrier=0)
        p.bag = "public-0"
        a.referee.damage(0, 100, a.time, "traffic")
        check(
            a.referee.items["public-0"]["state"] == "ground" and p.bag is None,
            "Damage drops actual carried cargo without inventing combat credit",
        )
        a.frame = 5000
        a.data.time = 100
        a.actors()
        check(
            a.maintenance.get("0") == "closed",
            "Scheduled road maintenance creates a real blocking body",
        )
        a.frame = 6000
        a.data.time = 120
        a.actors()
        check(
            a.maintenance.get("0") == "opened",
            "Maintenance body is removed when the planned window ends",
        )
        a.frame = 18000
        a.data.time = 360
        a.referee.tick(360)
        folder = ROOT / "artifacts/team_validation/gameplay"
        result = a.save(folder)
        verify_scorecard(a.referee.events, result)
        check(
            result["city"]["takeover"] and result["scores"][0] == -15,
            "Final common failure is reflected consistently in simulator and score ledger",
        )
        (folder / "verification.json").write_text(
            json.dumps(
                {
                    "passed": len(checks),
                    "checks": checks,
                    "scope": "trusted state fixtures + real MuJoCo rays/physics; not autonomous navigation",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        a.close()


if __name__ == "__main__":
    main()
