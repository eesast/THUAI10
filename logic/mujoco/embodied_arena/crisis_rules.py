"""Official 2.4 deterministic referee. Geometry evidence is supplied only by MuJoCo."""

import copy
from dataclasses import dataclass, field

from .crisis_world import TEAM_NAMES

VERSION = "2.4"
CATEGORIES = {"mission": 45.0, "cargo": 30.0, "combat": 10.0, "control": 15.0}


@dataclass
class Machine:
    health: float = 100.0
    score: float = 0.0
    shield: float = 40.0
    shielding: bool = False
    shield_until: float = 0.0
    shield_ready: float = 0.0
    last_hit: float = -12.0
    next_shot: float = 0.0
    disabled_until: float = 0.0
    respawn_at: float | None = None
    protection: float = 0.0
    down_since: float | None = None
    upright_since: float | None = None
    bag: str | None = None
    scan_ready: float = 0.0
    hold: tuple | None = None
    held_since: float = 0.0
    damage: list = field(default_factory=list)


class CrisisReferee:
    def __init__(self, items, seed=7, duration=360.0, rotation=0):
        self.duration = duration
        self.seed = seed
        self.rotation = rotation
        self.players = [Machine() for _ in range(8)]
        self.teams = [
            {
                "id": i,
                "name": TEAM_NAMES[i],
                "breakdown": dict.fromkeys(CATEGORIES, 0.0),
                "contribution": 0.0,
                "selected": {},
                "stages": {},
                "known": [],
            }
            for i in range(4)
        ]
        self.items = {
            t["id"]: {
                **copy.deepcopy(t),
                "state": "ground",
                "carrier": None,
                "certified": [],
                "delivered": False,
            }
            for t in items
        }
        self.events = []
        self.recovery = 0
        self.saved = False
        self.finalized = False
        self.victim_points = [[0.0] * 4 for _ in range(4)]
        self.traffic_last = {}
        self.last_control = None
        self.now = 0.0

    def event(self, now, kind, **fields):
        self.events.append(
            {"id": len(self.events) + 1, "time": round(now, 6), "type": kind, **fields}
        )

    def award(self, team, category, points, now, **fields):
        remaining = CATEGORIES[category] - self.teams[team]["breakdown"][category]
        value = round(max(0.0, min(points, remaining)), 6)
        if value:
            self.teams[team]["breakdown"][category] = round(
                self.teams[team]["breakdown"][category] + value, 6
            )
            self.event(now, "score", team=team, category=category, points=value, **fields)
        return value

    def progress(self, team, now, item):
        if item["delivered"]:
            return False
        item["delivered"] = True
        item["state"] = "delivered"
        item["carrier"] = None
        self.recovery += 5
        self.teams[team]["contribution"] += 5
        self.event(now, "recovery", team=team, item=item["id"], points=5, total=self.recovery)
        if self.recovery >= 60 and not self.saved:
            self.saved = True
            self.event(now, "city_saved", recovery=self.recovery)
        return True

    def cards(self, team, round_):
        pack = (team + self.rotation) % 4
        target = self.items[f"cargo-{team}-{round_}"]
        clues = [x for x in self.items.values() if x["kind"] == "clue"]
        terminals = [x for x in self.items.values() if x["kind"] == "terminal"]
        cards = []
        for choice in range(3):
            clue = clues[(pack * 3 + round_ * 5 + choice * 7 + self.seed) % len(clues)]
            terminal = terminals[(pack + round_ + choice + self.seed) % len(terminals)]
            cards.append(
                {
                    "choice": choice,
                    "route": ("搜索", "线索", "递送")[choice],
                    "clue": clue["id"],
                    "clue_venue": clue["text"],
                    "delivery": terminal["id"],
                    "delivery_venue": terminal["text"],
                    "features": {k: target[k] for k in ("color", "shape", "mark", "stripe")},
                    "deadline": 120 * (round_ + 1),
                    "points": 15,
                }
            )
        return cards

    def select(self, team, now, choice):
        round_ = int(now // 120)
        if round_ > 2 or round_ in self.teams[team]["selected"] or now >= round_ * 120 + 15:
            return False
        self.teams[team]["selected"][round_] = choice
        self.event(now, "mission_selected", team=team, round=round_, choice=choice)
        return True

    def drop(self, pid, now, reason):
        player = self.players[pid]
        if player.bag:
            item = self.items[player.bag]
            item.update(state="ground", carrier=None)
            self.event(now, "cargo_drop", player=pid, team=pid // 2, item=player.bag, reason=reason)
            player.bag = None

    def damage(self, pid, amount, now, cause, attackers=None):
        p = self.players[pid]
        if p.respawn_at is not None or p.health <= 0:
            return
        actual = min(p.health, amount)
        p.health = round(p.health - actual, 6)
        if attackers:
            total = sum(attackers.values())
            for team, value in attackers.items():
                p.damage.append((now, team, actual * value / total))
        self.event(
            now,
            "damage",
            player=pid,
            team=pid // 2,
            amount=actual,
            cause=cause,
            health=p.health,
            attackers={str(k): actual * v / sum(attackers.values()) for k, v in attackers.items()}
            if attackers
            else {},
        )
        if p.health <= 0:
            self.drop(pid, now, "damage")
            p.respawn_at = now + 6
            p.shielding = False
            p.hold = None
            self.event(now, "death", player=pid, team=pid // 2, cause=cause)
            if attackers:
                weights = {
                    team: sum(v for t, k, v in p.damage if k == team and t >= now - 8)
                    for team in range(4)
                    if team != pid // 2
                }
                weights = {k: v for k, v in weights.items() if v > 0}
                total = sum(weights.values())
                # Integer micro-points; exact 2-point budget before team caps.
                units = {k: int(2_000_000 * v / total) for k, v in weights.items()}
                order = sorted(
                    weights,
                    key=lambda k: (
                        -(2_000_000 * weights[k] / total - units[k]),
                        (k - len(self.events)) % 4,
                    ),
                )
                for k in order[: 2_000_000 - sum(units.values())]:
                    units[k] += 1
                for team, value in units.items():
                    points = min(value / 1e6, 4 - self.victim_points[team][pid // 2])
                    awarded = self.award(team, "combat", points, now, victim=pid)
                    self.victim_points[team][pid // 2] += awarded

    def shoot(self, now, hits):
        damages = {}
        for pid, victim in sorted(hits.items()):
            p = self.players[pid]
            if p.health <= 0 or p.respawn_at is not None or p.shielding or now < p.next_shot:
                continue
            p.next_shot = now + 0.8
            self.event(now, "shot", player=pid, team=pid // 2, victim=victim)
            if victim is None or victim // 2 == pid // 2:
                continue
            other = self.players[victim]
            if other.respawn_at is not None or other.health <= 0 or now < other.protection:
                continue
            damages.setdefault(victim, {})[pid // 2] = (
                damages.setdefault(victim, {}).get(pid // 2, 0) + 20
            )
        for victim, by in damages.items():
            p = self.players[victim]
            p.last_hit = now
            total = sum(by.values())
            absorbed = min(p.shield, total) if p.shielding else 0
            if absorbed:
                p.shield -= absorbed
                self.event(now, "shield_hit", player=victim, amount=absorbed, remaining=p.shield)
            if total > absorbed:
                self.damage(victim, total - absorbed, now, "laser", by)

    def shield(self, pid, now, enabled):
        p = self.players[pid]
        if p.respawn_at is not None:
            return
        if enabled and p.shield > 0 and now >= p.shield_ready and not p.shielding:
            p.shielding = True
            p.shield_until = now + 3
            p.last_hit = now
            p.hold = None
            self.event(now, "shield_on", player=pid, team=pid // 2)
        if p.shielding and (not enabled or now >= p.shield_until or p.shield <= 0):
            p.shielding = False
            p.shield_ready = now + 8
            p.last_hit = now
            self.event(now, "shield_off", player=pid, team=pid // 2)

    def interact(self, pid, now, op, identifier, dt=0.02, recipient=None):
        """Caller verifies ray, distance and posture; never callable by contestant."""
        p = self.players[pid]
        team = pid // 2
        if p.respawn_at is not None or p.health <= 0 or p.shielding or now < p.protection:
            return
        token = (op, identifier, recipient)
        if p.hold != token:
            p.hold = token
            p.held_since = now
        required = {"scan": 0.6, "pickup": 1.0, "transfer": 1.0, "upload": 2.0, "drop": 0.0}.get(op)
        if required is None or now - p.held_since + dt < required - 1e-8:
            return
        completed = round(now + dt, 6)
        private_item = self.items.get(identifier)
        carried = self.items.get(p.bag)
        if (
            completed >= self.duration
            or (
                private_item
                and private_item["kind"] == "private"
                and completed >= 120 * (private_item["round"] + 1)
            )
            or (
                op == "upload"
                and carried
                and carried["kind"] == "private"
                and completed >= 120 * (carried["round"] + 1)
            )
        ):
            p.hold = None
            return
        p.hold = None
        item = self.items.get(identifier)
        if op == "drop":
            self.drop(pid, now, "manual")
            return
        if op == "transfer":
            if recipient not in (team * 2, team * 2 + 1) or recipient == pid or not p.bag:
                return
            other = self.players[recipient]
            if other.bag or other.health <= 0 or other.respawn_at is not None or other.shielding:
                return
            other.bag = p.bag
            self.items[p.bag]["carrier"] = recipient
            self.event(
                now, "cargo_transfer", player=pid, team=team, item=p.bag, recipient=recipient
            )
            p.bag = None
            return
        if op == "upload":
            if not p.bag:
                return
            cargo = self.items[p.bag]
            if cargo["kind"] == "public" and identifier == f"dock-{team}":
                if self.progress(team, now, cargo):
                    self.award(team, "cargo", 7.5, now, item=cargo["id"])
            elif cargo["kind"] == "private" and cargo["owner"] == team:
                round_ = cargo["round"]
                if now >= 120 * (round_ + 1):
                    return
                card = self.cards(team, round_)[self.teams[team]["selected"].get(round_, 0)]
                if identifier != card["delivery"]:
                    return
                if self.progress(team, now, cargo):
                    self.award(team, "mission", 8, now, item=cargo["id"], round=round_)
                    self.teams[team]["stages"][round_] = 3
            else:
                return
            if cargo["delivered"]:
                self.event(now, "cargo_delivered", player=pid, team=team, item=p.bag)
                p.bag = None
            return
        if not item or item["state"] != "ground":
            return
        if op == "scan":
            if now < p.scan_ready:
                return
            p.scan_ready = now + 2
            if identifier not in self.teams[team]["known"]:
                self.teams[team]["known"].append(identifier)
            if item["kind"] == "public":
                if team not in item["certified"]:
                    item["certified"].append(team)
                    self.event(now, "certified", team=team, player=pid, item=identifier)
                self.event(now, "scan", team=team, player=pid, item=identifier, valid=True)
                return
            if item["kind"] == "fake":
                self.event(now, "scan", team=team, player=pid, item=identifier, valid=False)
                return
            if item["kind"] in ("fake", "private") and item["owner"] not in (None, team):
                return
            round_ = int(now // 120)
            if round_ > 2:
                return
            choice = self.teams[team]["selected"].get(round_)
            if choice is None:
                return
            card = self.cards(team, round_)[choice]
            stage = self.teams[team]["stages"].get(round_, 0)
            if identifier == card["clue"] and stage == 0:
                self.teams[team]["stages"][round_] = 1
                self.award(team, "mission", 3, now, round=round_)
                self.event(now, "clue", team=team, player=pid, round=round_)
            if item["kind"] == "public" or (identifier == f"cargo-{team}-{round_}" and stage == 1):
                if team not in item["certified"]:
                    item["certified"].append(team)
                    self.event(now, "certified", team=team, player=pid, item=identifier)
                    if item["kind"] == "private":
                        self.teams[team]["stages"][round_] = 2
                        self.award(team, "mission", 4, now, round=round_)
            self.event(
                now, "scan", team=team, player=pid, item=identifier, valid=item["kind"] != "fake"
            )
        elif (
            op == "pickup"
            and not p.bag
            and team in item["certified"]
            and item["kind"] in ("public", "private")
        ):
            if item["owner"] not in (None, team):
                return
            p.bag = identifier
            item.update(state="carried", carrier=pid)
            self.event(now, "cargo_pickup", team=team, player=pid, item=identifier)

    def tick(self, now, dt=0.02):
        self.now = now
        for team in range(4):
            round_ = int(now // 120)
            if (
                round_ < 3
                and now >= round_ * 120 + 15
                and round_ not in self.teams[team]["selected"]
            ):
                self.teams[team]["selected"][round_] = 0
                self.event(
                    now, "mission_selected", team=team, round=round_, choice=0, automatic=True
                )
        for item in self.items.values():
            if (
                item["kind"] == "private"
                and now >= 120 * (item["round"] + 1)
                and item["state"] not in ("delivered", "expired")
            ):
                if item["carrier"] is not None:
                    self.players[item["carrier"]].bag = None
                item.update(state="expired", carrier=None)
                self.event(now, "cargo_expired", item=item["id"], team=item["owner"])
        for pid, p in enumerate(self.players):
            if p.shielding and (now >= p.shield_until or p.shield <= 0):
                self.shield(pid, now, False)
            if not p.shielding and p.respawn_at is None and now - p.last_hit >= 12:
                p.shield = min(40.0, p.shield + 4 * dt)
            p.damage = [entry for entry in p.damage if entry[0] >= now - 8]
        if now + 1e-9 >= self.duration and not self.finalized:
            self.finalized = True
            if not self.saved:
                for team in range(4):
                    self.event(now, "city_penalty", team=team, points=-30)
            self.event(now, "match_finished", city_saved=self.saved, recovery=self.recovery)

    def control(self, now, participants, dt=0.02):
        window = next(
            (i for i, start in enumerate((60, 120, 180, 240, 300)) if start <= now < start + 10),
            None,
        )
        teams = set(participants)
        self.last_control = {"window": window, "teams": sorted(teams)}
        if window is not None and len(teams) == 1:
            self.award(next(iter(teams)), "control", 0.3 * dt, now, window=window)

    def result(self):
        teams = []
        for t in self.teams:
            base = round(sum(t["breakdown"].values()), 6)
            penalty = 30 if self.finalized and not self.saved else 0
            teams.append(
                {
                    "team": t["id"],
                    "name": t["name"],
                    "breakdown": dict(t["breakdown"]),
                    "base_score": base,
                    "penalty": penalty,
                    "score": round(base - penalty, 6),
                    "recovery_contribution": t["contribution"],
                }
            )
        scores = [t["score"] for t in teams]
        return {
            "schema_version": 2,
            "rules_version": VERSION,
            "scores": scores,
            "teams": teams,
            "city": {
                "recovery": self.recovery,
                "target": 60,
                "saved": self.saved,
                "finalized": self.finalized,
                "takeover": self.finalized and not self.saved,
            },
            "winners": [i for i, x in enumerate(scores) if x == max(scores)],
            "health": [p.health for p in self.players],
        }

    def observation(self, team, now):
        t = self.teams[team]
        round_ = min(2, int(now // 120))
        cards = self.cards(team, round_)
        stage = t["stages"].get(round_, 0)
        # Physical carrier's venue is unlocked only after the clue is acquired.
        if stage:
            target = self.items[f"cargo-{team}-{round_}"]
            for card in cards:
                card["target_venue"] = target["text"]
        return {
            "cards": cards,
            "selected": t["selected"].get(round_),
            "stage": stage,
            "known": [
                {
                    "id": k,
                    "kind": self.items[k]["kind"],
                    "features": {f: self.items[k][f] for f in ("color", "shape", "mark", "stripe")},
                }
                for k in t["known"]
            ],
        }
