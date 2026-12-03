"""Lossless transport cache: images stay at 10 Hz while joint control stays at 50 Hz."""


class ObservationCache:
    def __init__(self):
        self.visual_time = None
        self.tasks = None

    def prepare(self, message):
        if message.get("op") != "act":
            return message, (self.visual_time, self.tasks)
        original = message["observation"]
        observation = dict(original)
        packet = {**message, "observation": observation}
        if "robots" in original:
            stamps = tuple(
                r.get("visual", {}).get("time") if r.get("visual") else None
                for r in original["robots"]
            )
            reference_key = (
                tuple(c["deadline"] for c in original["mission"]["cards"]),
                tuple(t["id"] for t in original.get("public_tasks", [])),
            )
            observation["robots"] = [dict(r) for r in original["robots"]]
            reuse = []
            for i, r in enumerate(observation["robots"]):
                cached = (
                    isinstance(self.visual_time, tuple)
                    and self.visual_time[i] == stamps[i]
                    and stamps[i] is not None
                )
                reuse.append(cached)
                if cached:
                    r.pop("visual", None)
            packet["reuse_robot_visual"] = reuse
            if self.tasks == reference_key:
                packet["reuse_team_references"] = True
                observation["mission"] = {
                    **original["mission"],
                    "cards": [
                        {k: v for k, v in c.items() if k != "reference_rgb"}
                        for c in original["mission"]["cards"]
                    ],
                }
                observation["public_tasks"] = [
                    {k: v for k, v in t.items() if k != "reference_rgb"}
                    for t in original.get("public_tasks", [])
                ]
            return packet, (stamps, reference_key)
        visual = original.get("visual")
        stamp = visual["time"] if visual is not None else None
        tasks = tuple(t["id"] for t in original.get("tasks", []))
        if visual is not None and self.visual_time == stamp:
            packet["reuse_visual"] = True
            observation.pop("visual", None)
        if self.tasks == tasks:
            packet["reuse_tasks"] = True
            observation.pop("tasks", None)
        return packet, (stamp, tasks)

    def commit(self, state):
        self.visual_time, self.tasks = state
