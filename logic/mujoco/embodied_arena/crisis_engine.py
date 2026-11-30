"""Eight real G1 robots and a geometry-backed 2.4 game referee."""

import json
from pathlib import Path

import mujoco
import numpy as np

from .crisis_rules import CrisisReferee
from .crisis_world import BASES, reference, spawn_position
from .engine import Arena


class CrisisArena(Arena):
    def __init__(self, config, cameras=True):
        super().__init__(config, cameras)
        self.referee = CrisisReferee(
            self.targets, config.seed, config.duration, config.spawn_rotation
        )
        self.references = {t["id"]: reference(t) for t in self.targets}
        self.traces = []
        self.routes = []
        self.maintenance = {}
        self.traffic_state = "vehicle"
        self.actor_clocks = {}
        self.last_actor_time = 0.0
        self.drop_cursor = 0
        from .city_validation import navigation_grid

        self.nav_occupied, self.nav_reached, self.nav_index, _, _ = navigation_grid(
            self.model, self.data
        )
        if any(self.nav_occupied[self.nav_index(r.spawn[:3])] for r in self.robots):
            raise ValueError("2.4 出场点与静态障碍重叠")
        self.model.geom_group[:] = np.minimum(self.model.geom_group, 5)
        self.move_items()
        mujoco.mj_forward(self.model, self.data)
        self.record()

    def positions(self):
        return np.array([self.data.qpos[r.root_q : r.root_q + 3] for r in self.robots])

    def stable(self, pid):
        r = self.robots[pid]
        return (
            self.data.qpos[r.root_q + 2] > 0.6 and self.data.xmat[r.body].reshape(3, 3)[2, 2] > 0.7
        )

    def ray(self, pid, range_=10, record=False):
        r = self.robots[pid]
        start = self.data.site_xpos[r.muzzle].copy()
        axis = self.data.site_xmat[r.muzzle].reshape(3, 3)[:, 0].copy()
        gids = [g for g in self.robot_geom_players if self.robot_geom_players[g] == pid]
        original = self.model.geom_group[gids].copy()
        self.model.geom_group[gids] = 2
        gid = np.array([-1], dtype=np.int32)
        try:
            distance = mujoco.mj_ray(
                self.model,
                self.data,
                start,
                axis,
                np.array([1, 1, 0, 0, 0, 1], dtype=np.uint8),
                1,
                -1,
                gid,
            )
        finally:
            self.model.geom_group[gids] = original
        end = start + axis * (distance if 0 <= distance <= range_ else range_)
        if record:
            self.shot_traces.append(
                {"time": self.time, "player": pid, "start": start.tolist(), "end": end.tolist()}
            )
        if distance < 0 or distance > range_:
            return None
        if int(gid[0]) in self.robot_geom_players:
            return self.robot_geom_players[int(gid[0])]
        name = self.model.geom(int(gid[0])).name or ""
        return next((key for key in self.referee.items if name.startswith(key + "/")), None)

    def line_clear(self, pid, point, origin=None):
        start = (
            self.data.xpos[self.robots[pid].body] if origin is None else np.asarray(origin)
        ) + [0, 0, 0.3]
        point = np.asarray(point, dtype=float)
        delta = point - start
        length = np.linalg.norm(delta)
        if length < 1e-6:
            return True
        gids = [g for g in self.robot_geom_players if self.robot_geom_players[g] == pid]
        original = self.model.geom_group[gids].copy()
        self.model.geom_group[gids] = 2
        gid = np.array([-1], dtype=np.int32)
        try:
            distance = mujoco.mj_ray(
                self.model,
                self.data,
                start,
                delta / length,
                np.array([1, 1, 0, 0, 0, 1], dtype=np.uint8),
                1,
                -1,
                gid,
            )
        finally:
            self.model.geom_group[gids] = original
        return distance < 0 or distance >= length - 0.15

    def observation(self, team):
        robots = []
        for pid in (team * 2, team * 2 + 1):
            r = self.robots[pid]
            p = self.referee.players[pid]
            contacts = [0, 0]
            for contact in self.data.contact:
                for gid in (contact.geom1, contact.geom2):
                    foot = self.foot_geoms.get(int(gid))
                    if foot and foot[0] == pid:
                        contacts[foot[1]] += 1
            robots.append(
                {
                    "robot": pid % 2,
                    "reset_count": self.reset_counts[pid],
                    "proprio": {
                        "joint_names": r.names.copy(),
                        "q": self.data.qpos[r.q].copy(),
                        "dq": self.data.qvel[r.v].copy(),
                        "base_quat": self.data.qpos[r.root_q + 3 : r.root_q + 7].copy(),
                        "gyro": self.data.qvel[r.root_v + 3 : r.root_v + 6].copy(),
                        "foot_contacts": contacts,
                    },
                    "visual": self._camera_frame(pid) if self.cameras else None,
                    "game": {
                        "health": p.health,
                        "shield": p.shield,
                        "shield_active": p.shielding,
                        "shield_ready_in": max(0, p.shield_ready - self.time),
                        "alive": p.respawn_at is None,
                        "cooldown_remaining": max(0, p.next_shot - self.time),
                        "protection_remaining": max(0, p.protection - self.time),
                        "cargo": p.bag,
                    },
                }
            )
        private = self.referee.observation(team, self.time)
        private["public"] = {
            "scores": self.referee.result()["scores"],
            "city": self.referee.result()["city"],
            "contributions": [t["contribution"] for t in self.referee.teams],
            "control": self.referee.last_control,
            "control_schedule": [
                {
                    "start": s,
                    "end": s + 10,
                    "id": f"terminal-{(i + self.config.seed) % 5}",
                    "venue": self.referee.items[f"terminal-{(i + self.config.seed) % 5}"]["text"],
                }
                for i, s in enumerate((60, 120, 180, 240, 300))
                if s - 20 <= self.time < s + 10
            ],
            "traffic": self.traffic_state,
            "maintenance": dict(self.maintenance),
            "maintenance_plan": [
                {
                    "index": i,
                    "clearance": start,
                    "close": start + 10,
                    "end": start + 30,
                    "route": "west" if i == 0 else "east",
                }
                for i, start in enumerate((90, 210))
                if self.time >= start - 20
            ],
            "public_delivered": sum(
                i["kind"] == "public" and i["delivered"] for i in self.referee.items.values()
            ),
        }
        for card in private["cards"]:
            card["reference_rgb"] = self.references[
                f"cargo-{team}-{min(2, int(self.time // 120))}"
            ].copy()
        return {
            "schema_version": 2,
            "rules_version": "2.4",
            "team": team,
            "time": self.time,
            "remaining": max(0, self.config.duration - self.time),
            "robots": robots,
            "mission": private,
            "tasks": [],
            "public_tasks": [
                {
                    "id": item["id"],
                    "features": {k: item[k] for k in ("color", "shape", "mark", "stripe")},
                    "venue": item["text"],
                    "reference_rgb": self.references[item["id"]].copy(),
                }
                for item in self.referee.items.values()
                if item["kind"] == "public" and not item["delivered"]
            ],
        }

    def move_items(self):
        for item in self.referee.items.values():
            mid = int(self.model.body_mocapid[self.model.body(item["id"]).id])
            if item["state"] == "ground":
                unlocked = item["kind"] != "private" or (
                    item["round"] == int(self.time // 120)
                    and item["round"] in self.referee.teams[item["owner"]]["selected"]
                )
                self.data.mocap_pos[mid] = item["position"] if unlocked else [0, 0, -30]
            else:
                self.data.mocap_pos[mid] = [0, 0, -30]

    def actors(self):
        if not self.motion:
            return
        from .city_actors import PEDESTRIANS, VEHICLES, pedestrian_pose, vehicle_pose

        self.motion.update(self.data, self.time)
        dt = max(0, self.time - self.last_actor_time)
        self.last_actor_time = self.time
        positions = self.positions()
        phase = self.time % 30
        crossing = []
        for spec in VEHICLES:
            clock = self.actor_clocks.get(spec["name"], 0.0)
            pos, quat = vehicle_pose(spec, clock)
            near = abs(pos[0]) < 2.8
            crossing.append(near)
            stop = phase < 10 and -6 < pos[0] * spec["direction"] < -2.8
            if not stop:
                clock += dt
            self.actor_clocks[spec["name"]] = clock
            pos, quat = vehicle_pose(spec, clock)
            self.motion.set_pose(self.data, spec["name"], pos, quat)
        self.traffic_state = (
            "pedestrian"
            if phase < 10 and not any(crossing)
            else "clearance"
            if phase < 13
            else "vehicle"
        )
        for i in (0, 1):
            self.model.geom_rgba[self.model.geom(f"signal-{i}").id] = (
                [0, 1, 0, 1] if self.traffic_state == "pedestrian" else [1, 0.1, 0, 1]
            )
        for spec in PEDESTRIANS:
            key = spec["name"]
            clock = self.actor_clocks.get(key, 0.0)
            pos, _ = pedestrian_pose(spec, clock + dt)
            if np.min(np.linalg.norm(positions[:, :2] - pos[:2], axis=1)) > 0.9:
                clock += dt
            self.actor_clocks[key] = clock
            pos, quat = pedestrian_pose(spec, clock)
            root_mid = self.motion.ids[key]
            old = self.data.mocap_pos[root_mid].copy()
            offset = pos - old
            for name, mid in self.motion.ids.items():
                if name == key or name.startswith(key + "/"):
                    self.data.mocap_pos[mid] += offset
            self.motion.set_pose(self.data, key, pos, quat)
        for index, start in enumerate((90, 210)):
            barrier = index % 2
            x = (-16.7, 15.6)[barrier]
            status = self.maintenance.get(str(index), "pending")
            if self.time >= start + 10 and status == "pending":
                occupied = any(abs(p[0] - x) < 2.6 and abs(p[1] - 15) < 0.65 for p in positions)
                occupied |= any(
                    i["state"] == "ground"
                    and abs(i["position"][0] - x) < 2.6
                    and abs(i["position"][1] - 15) < 0.65
                    for i in self.referee.items.values()
                )
                status = "cancelled" if occupied else "closed"
                self.maintenance[str(index)] = status
                self.referee.event(self.time, "maintenance", index=index, state=status)
            if self.time >= start + 30 and status == "closed":
                status = "opened"
                self.maintenance[str(index)] = status
                self.referee.event(self.time, "maintenance", index=index, state=status)
            mid = int(self.model.body_mocapid[self.model.body(f"maintenance-{barrier}").id])
            self.data.mocap_pos[mid] = [x, 15, 0.8 if status == "closed" else -20]

    def step(self, team_actions):
        if len(team_actions) != 4:
            raise ValueError("Four team actions required")
        flat = [a for team in team_actions for a in team["robots"]]
        now = self.time
        hits = {}
        for pid, a in enumerate(flat):
            r = self.robots[pid]
            p = self.referee.players[pid]
            self.last_targets[pid] = np.clip(a["joint_targets"], r.limits[:, 0], r.limits[:, 1])
            self.data.ctrl[r.actuators] = self.last_targets[pid]
            if p.respawn_at is not None:
                continue
            if a.get("fire") or a.get("interact") or a.get("shield"):
                p.protection = 0
            self.referee.shield(pid, now, a.get("shield", False))
            if p.shielding:
                continue
            if a.get("fire"):
                if now >= p.next_shot:
                    target = self.ray(pid, record=True)
                    hits[pid] = target if isinstance(target, int) else None
                p.hold = None
        # Traffic occurs before laser damage as prescribed by the official rule.
        self.actors()
        contacts = {}
        for _ in range(round(self.config.control_dt / self.config.physics_dt)):
            mujoco.mj_step(self.model, self.data)
            if self.motion:
                force = np.zeros(6)
                for ci, c in enumerate(self.data.contact):
                    for vg, rg in ((c.geom1, c.geom2), (c.geom2, c.geom1)):
                        if vg in self.motion.vehicle_geoms and rg in self.robot_geom_players:
                            mujoco.mj_contactForce(self.model, self.data, ci, force)
                            key = (self.robot_geom_players[rg], self.motion.vehicle_geoms[vg])
                            contacts[key] = max(
                                contacts.get(key, 0), float(np.linalg.norm(force[:3]))
                            )
        for key, force in contacts.items():
            if force >= 5 and now - self.referee.traffic_last.get(key, -99) >= 2:
                self.referee.traffic_last[key] = now
                self.referee.damage(key[0], 15, now, "traffic")
        self.referee.shoot(now, hits)
        positions = self.positions()
        pending = []
        controllers = []
        active = next(
            (i for i, t in enumerate((60, 120, 180, 240, 300)) if t <= now < t + 10), None
        )
        control_id = f"terminal-{(active + self.config.seed) % 5}" if active is not None else None
        for team, action in enumerate(team_actions):
            if action.get("choice") is not None:
                self.referee.select(team, now, action["choice"])
        for pid, a in enumerate(flat):
            p = self.referee.players[pid]
            op = a.get("interact")
            if (
                not op
                or a.get("fire")
                or p.shielding
                or p.respawn_at is not None
                or p.health <= 0
                or now < p.protection
                or not self.stable(pid)
            ):
                p.hold = None
                continue
            hit = self.ray(pid, 2)
            if op == "control" and control_id:
                item = self.referee.items[control_id]
                if np.linalg.norm(
                    positions[pid, :2] - np.array(item["position"][:2])
                ) <= 1.5 and self.line_clear(pid, item["position"]):
                    controllers.append(pid // 2)
                continue
            recipient = pid // 2 * 2 + (1 - pid % 2)
            identifier = hit
            valid = isinstance(hit, str)
            if op == "drop":
                identifier = p.bag
                valid = True
            if op == "transfer":
                valid = (
                    flat[recipient].get("interact") == "accept"
                    and not flat[recipient].get("fire")
                    and self.stable(recipient)
                    and np.linalg.norm(positions[pid] - positions[recipient]) <= 1.2
                    and self.line_clear(pid, positions[recipient])
                )
                identifier = p.bag
            if op == "upload" and p.bag and self.referee.items[p.bag]["kind"] == "public":
                base = BASES[(pid // 2 + self.config.spawn_rotation) % 4]
                valid = np.linalg.norm(
                    positions[pid, :2] - np.array(base[:2])
                ) <= 1.3 and self.line_clear(pid, [*base[:2], 0.8])
                identifier = f"dock-{pid // 2}"
            if op == "pickup" and valid:
                valid = (
                    np.linalg.norm(positions[pid] - self.referee.items[identifier]["position"])
                    <= 1.2
                )
            if op == "upload" and p.last_hit >= p.held_since and p.hold is not None:
                p.hold = None
            if valid:
                pending.append(
                    (
                        float(
                            np.linalg.norm(
                                positions[pid] - self.referee.items[identifier]["position"]
                            )
                        )
                        if identifier in self.referee.items
                        else 0,
                        pid,
                        op,
                        identifier,
                        recipient,
                    )
                )
            else:
                p.hold = None
        # Nearest wins pickups; exact-distance ties remain unresolved.
        for distance, pid, op, key, recipient in sorted(pending):
            if op == "pickup" and any(
                other[2] == op
                and other[3] == key
                and other[1] != pid
                and abs(other[0] - distance) < 1e-9
                for other in pending
            ):
                continue
            self.referee.interact(pid, now, op, key, self.config.control_dt, recipient)
        self.referee.control(now, controllers, self.config.control_dt)
        drop_positions = positions.copy()
        for pid, p in enumerate(self.referee.players):
            r = self.robots[pid]
            height = self.data.qpos[r.root_q + 2]
            up = self.data.xmat[r.body].reshape(3, 3)[2, 2]
            down = height < 0.45 or up < 0.3
            if down and p.down_since is None:
                p.down_since = now
            if self.stable(pid):
                if p.upright_since is None:
                    p.upright_since = now
                if now - p.upright_since >= 0.3:
                    p.down_since = None
            else:
                p.upright_since = None
            if p.down_since is not None and now - p.down_since >= 10 and p.respawn_at is None:
                self.referee.drop(pid, now, "fall_reset")
                p.respawn_at = now
                self.referee.event(now, "fall_reset", player=pid, team=pid // 2)
            if p.respawn_at is not None and now >= p.respawn_at:
                candidates = [
                    spawn_position(pid, self.config.spawn_rotation, c) for c in (0, 1, -1)
                ]
                legal = [
                    v
                    for v in candidates
                    if not self.nav_occupied[self.nav_index(v)]
                    and all(
                        np.linalg.norm(np.array(v) - positions[j]) > 0.65
                        for j in range(8)
                        if j != pid
                    )
                ]
                if legal:
                    chosen = max(
                        legal,
                        key=lambda v: min(
                            np.linalg.norm(np.array(v) - positions[j])
                            for j in range(8)
                            if j // 2 != pid // 2
                        ),
                    )
                    self.robots[pid].spawn[:3] = chosen
                    self.robots[pid].reset(self.model, self.data)
                    p.health = 100
                    p.shield = 0
                    p.shielding = False
                    p.respawn_at = None
                    p.protection = now + 3
                    p.last_hit = now
                    p.damage = []
                    p.down_since = None
                    p.upright_since = None
                    self.reset_counts[pid] += 1
                    positions[pid] = chosen
                    self.data.qacc_warmstart[
                        self.robots[pid].root_v : self.robots[pid].root_v + 6
                    ] = 0
                    self.data.qacc_warmstart[self.robots[pid].v] = 0
                    self.last_targets[pid] = self.robots[pid].home.copy()
                    p.next_shot = now
                    p.hold = None
                    self.images.pop(pid, None)
                    self.referee.event(now, "respawn", player=pid, team=pid // 2)
        self.frame += 1
        self.referee.tick(self.time, self.config.control_dt)
        # Put dropped items at nearby validated search locations, not inside furniture.
        for event in self.referee.events[self.drop_cursor :]:
            if event["type"] == "cargo_drop" and not event.get("placed"):
                from .city import hiding_spots

                origin = drop_positions[event["player"]]
                event["origin"] = origin.tolist()
                options = [
                    s
                    for s in hiding_spots()
                    if self.nav_reached[self.nav_index(s["search_position"])]
                    and self.line_clear(
                        event["player"], [*s["search_position"][:2], 0.8], origin=origin
                    )
                ]
                if options:
                    spot = min(
                        options,
                        key=lambda s: np.linalg.norm(np.array(s["search_position"]) - origin),
                    )
                    self.referee.items[event["item"]]["position"] = [
                        *spot["search_position"][:2],
                        0.14,
                    ]
                else:
                    event["placement_reason"] = "original_task_region_fallback"
                event["position"] = self.referee.items[event["item"]]["position"].copy()
                event["placed"] = True
        self.drop_cursor = len(self.referee.events)
        self.move_items()
        mujoco.mj_forward(self.model, self.data)
        if not np.isfinite(self.data.qpos).all():
            raise RuntimeError("Invalid eight-robot physics")
        self.record()
        self.routes.append(
            {
                "time": round(self.time, 3),
                "positions": self.positions().tolist(),
                "scores": self.referee.result()["scores"],
                "recovery": self.referee.recovery,
                "machines": [
                    {
                        "health": p.health,
                        "shield": p.shield,
                        "cargo": p.bag,
                        "alive": p.respawn_at is None,
                        "reset_count": self.reset_counts[i],
                    }
                    for i, p in enumerate(self.referee.players)
                ],
            }
        )
        return self.time >= self.config.duration - 1e-9

    def save(self, path):
        from .crisis_review import summarize

        physical_result = super().save(path)
        path = Path(path)
        trace = path / "trajectory.npz"
        with np.load(trace, allow_pickle=False) as archive:
            values = {name: archive[name] for name in archive.files}
        values["team_scores"] = np.array([[0.0] * 4] + [r["scores"] for r in self.routes])
        values["shield"] = np.array(
            [[40.0] * 8] + [[m["shield"] for m in r["machines"]] for r in self.routes]
        )
        np.savez_compressed(trace, **values)
        result = self.referee.result() | {
            "scene": self.config.scene,
            "simulated_seconds": self.time,
            "tie": len(self.referee.result()["winners"]) > 1,
            "trajectory_sha256": physical_result["trajectory_sha256"],
            "events": physical_result["events"],
        }
        (path / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (path / "tactics.json").write_text(
            json.dumps(
                {
                    "rules_version": "2.4",
                    "summary": summarize(self.referee.events, self.routes),
                    "routes": self.routes,
                    "resource_flow": [
                        e
                        for e in self.referee.events
                        if e["type"].startswith("cargo_")
                        or e["type"]
                        in (
                            "recovery",
                            "damage",
                            "shield_hit",
                            "shield_on",
                            "shield_off",
                            "respawn",
                        )
                    ],
                    "highlights": [
                        {
                            "start": max(0, e["time"] - 5),
                            "end": min(self.time, e["time"] + 5),
                            "event": e,
                        }
                        for e in self.referee.events
                        if e["type"] in ("death", "city_saved", "cargo_drop")
                        or (e["type"] == "shield_hit" and e["remaining"] == 0)
                    ],
                    "score_timeline": [
                        e
                        for e in self.referee.events
                        if e["type"] in ("score", "city_penalty", "recovery")
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return result
