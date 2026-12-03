"""Measured tactical summaries. Never infer a policy's private intentions."""

import math


def summarize(events, routes):
    output = []
    for team in range(4):
        relevant = [e for e in events if e.get("team") == team or e.get("player", -1) // 2 == team]
        selected = {e["round"]: e["time"] for e in relevant if e["type"] == "mission_selected"}
        missions = []
        for round_, start in selected.items():
            completion = next(
                (
                    e["time"]
                    for e in relevant
                    if e["type"] == "score"
                    and e.get("category") == "mission"
                    and e.get("round") == round_
                    and e.get("points") == 8
                ),
                None,
            )
            missions.append(
                {
                    "round": round_,
                    "selected_at": start,
                    "completed_at": completion,
                    "elapsed": round(completion - start, 3) if completion is not None else None,
                }
            )
        machines = []
        for pid in (team * 2, team * 2 + 1):
            distance = 0.0
            cargo_seconds = 0.0
            stationary_seconds = 0.0
            for a, b in zip(routes, routes[1:]):
                dt = b["time"] - a["time"]
                d = math.dist(a["positions"][pid][:2], b["positions"][pid][:2])
                if d < 1 and a["machines"][pid].get("reset_count") == b["machines"][pid].get(
                    "reset_count"
                ):
                    distance += d
                if a["machines"][pid]["cargo"]:
                    cargo_seconds += dt
                if d < 0.001 and a["machines"][pid].get("alive", True):
                    stationary_seconds += dt
            damage = {}
            sources = {}
            for e in events:
                if e.get("player") == pid and e["type"] == "damage":
                    damage[e["cause"]] = damage.get(e["cause"], 0) + e["amount"]
                    for source, value in e.get("attackers", {}).items():
                        sources[source] = sources.get(source, 0) + value
            machines.append(
                {
                    "robot": pid % 2,
                    "path_meters": round(distance, 3),
                    "carrying_seconds": round(cargo_seconds, 3),
                    "stationary_seconds": round(stationary_seconds, 3),
                    "damage_by_cause": damage,
                    "enemy_damage_by_team": sources,
                    "shield_absorbed": sum(
                        e["amount"]
                        for e in events
                        if e["type"] == "shield_hit" and e.get("player") == pid
                    ),
                    "drops": sum(
                        e["type"] == "cargo_drop" and e.get("player") == pid for e in events
                    ),
                }
            )
        output.append(
            {
                "team": team,
                "missions": missions,
                "robots": machines,
                "control_seconds": round(
                    sum(
                        e["points"] / 0.3
                        for e in relevant
                        if e["type"] == "score" and e.get("category") == "control"
                    ),
                    3,
                ),
                "recovery_contribution": sum(
                    e["points"] for e in relevant if e["type"] == "recovery"
                ),
            }
        )
    return output
