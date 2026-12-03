"""Recompute results from trusted event ledger; never accept player supplied scores."""

from embodied_arena.crisis_rules import CATEGORIES


def verify_scorecard(events, result):
    if result.get("rules_version") != "2.4" or not result.get("city", {}).get("finalized"):
        raise ValueError("Only finalized 2.4 results can be verified")
    totals = [dict.fromkeys(CATEGORIES, 0.0) for _ in range(4)]
    penalties = [0] * 4
    progress = [0] * 4
    ids = set()
    delivered = set()
    for event in events:
        if event["id"] in ids:
            raise ValueError("Duplicate referee event")
        ids.add(event["id"])
        team = event.get("team")
        if event["type"] == "score":
            if team not in range(4) or event["category"] not in CATEGORIES or event["points"] < 0:
                raise ValueError("Invalid scoring event")
            totals[team][event["category"]] += event["points"]
        elif event["type"] == "recovery":
            if event["item"] in delivered or event["points"] != 5:
                raise ValueError("Duplicate recovery credit")
            delivered.add(event["item"])
            progress[team] += 5
        elif event["type"] == "city_penalty":
            if penalties[team] or event["points"] != -30:
                raise ValueError("Invalid common penalty")
            penalties[team] = 30
    city = sum(progress)
    for team in range(4):
        if any(totals[team][k] > cap + 1e-6 for k, cap in CATEGORIES.items()):
            raise ValueError("Category cap exceeded")
        expected = 30 if city < 60 else 0
        if penalties[team] != expected:
            raise ValueError("Common objective settlement mismatch")
        if abs(sum(totals[team].values()) - penalties[team] - result["scores"][team]) > 1e-5:
            raise ValueError("Score ledger differs from simulator")
        if progress[team] != result["teams"][team]["recovery_contribution"]:
            raise ValueError("Recovery ledger mismatch")
        saved = result["teams"][team]
        if (
            any(abs(saved["breakdown"][k] - totals[team][k]) > 1e-5 for k in CATEGORIES)
            or saved["penalty"] != penalties[team]
            or abs(saved["base_score"] - sum(totals[team].values())) > 1e-5
            or saved["score"] != result["scores"][team]
        ):
            raise ValueError("Scorecard breakdown mismatch")
    if result["city"]["recovery"] != city or result["city"]["saved"] != (city >= 60):
        raise ValueError("City outcome mismatch")
    return {
        "verified": True,
        "rules_version": "2.4",
        "source": "trusted-referee-events",
        "event_count": len(events),
        "result": result,
        "ledger": [
            e
            for e in events
            if e["type"] in ("score", "recovery", "city_penalty", "city_saved", "match_finished")
        ],
    }
