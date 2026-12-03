"""Versioned 2.4 map objects; no hidden positions are sent to policies."""

import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageDraw

from .city import VENUES, hiding_spots
from .objects import SHAPES

TEAM_NAMES = ("织光", "渡星", "铸火", "归潮")
TEAM_COLORS = ((0.10, 0.85, 1, 1), (1, 0.35, 0.65, 1), (1, 0.72, 0.12, 1), (0.35, 1, 0.55, 1))
BASES = ((-28, -4.3, 0.79), (28, -4.3, 0.79), (-28, 36.0, 0.79), (28, 36.0, 0.79))


def spawn_position(pid, rotation=0, candidate=0):
    base = BASES[(pid // 2 + rotation) % 4]
    return (base[0], base[1] + (pid % 2 * 1.3 - 0.65) + candidate * 1.5, base[2])


def objects(seed, rotation=0):
    rng = np.random.default_rng(seed)
    spots = hiding_spots()
    rng.shuffle(spots)
    result = []

    def add(identifier, kind, owner=None, round_=None, appearance=None):
        spot = spots[len(result)]
        attrs = appearance or {
            "color": ("red", "blue", "green", "yellow")[int(rng.integers(4))],
            "shape": SHAPES[int(rng.integers(5))],
            "mark": int(rng.integers(3)),
            "stripe": int(rng.integers(2)),
        }
        item = {
            **spot,
            **attrs,
            "id": identifier,
            "kind": kind,
            "owner": owner,
            "round": round_,
            "text": spot["zone_title"],
        }
        result.append(item)
        return item

    for pack in range(4):
        team = (pack - rotation) % 4
        for round_ in range(3):
            target = add(f"cargo-{team}-{round_}", "private", team, round_)
            add(
                f"fake-{team}-{round_}",
                "fake",
                appearance={k: target[k] for k in ("color", "shape", "mark", "stripe")}
                | {"mark": (target["mark"] + 1) % 3},
            )
    for i in range(8):
        target = add(f"public-{i}", "public")
        add(
            f"decoy-{i}",
            "fake",
            appearance={k: target[k] for k in ("color", "shape", "mark", "stripe")}
            | {"stripe": 1 - target["stripe"]},
        )
    for i, venue in enumerate(VENUES):
        add(
            f"clue-{i}",
            "clue",
            appearance={"color": "yellow", "shape": "box", "mark": i % 3, "stripe": i % 2},
        )
        result[-1]["text"] = result[-1]["zone_title"] + "离线认证"
    for i in range(5):
        add(
            f"terminal-{i}",
            "terminal",
            appearance={"color": "green", "shape": "can", "mark": i % 3, "stripe": i % 2},
        )
    return result


def decorate_object(body, item):
    # Real geometric marks, rendered in RGB and included in depth/ray occlusion.
    name = item["id"]
    if item["mark"] == 0:
        ET.SubElement(
            body,
            "geom",
            name=name + "/mark",
            type="sphere",
            pos="-.102 0 .025",
            size=".026",
            rgba="1 1 1 1",
        )
    elif item["mark"] == 1:
        ET.SubElement(
            body,
            "geom",
            name=name + "/mark",
            type="box",
            pos="-.102 0 .025",
            size=".008 .026 .026",
            rgba="1 1 1 1",
        )
    else:
        for i in (-1, 1):
            ET.SubElement(
                body,
                "geom",
                name=name + f"/mark{i}",
                type="capsule",
                fromto=f"-.108 0 .055 -.108 {i * 0.027} .005",
                size=".009",
                rgba="1 1 1 1",
            )
    if item["stripe"]:
        ET.SubElement(
            body,
            "geom",
            name=name + "/stripe",
            type="cylinder",
            pos="0 0 -.055",
            size=".104 .012",
            rgba=".15 .15 .15 1",
        )


def reference(item):
    from .engine import reference_image

    image = Image.fromarray(reference_image(item["color"], item["shape"]))
    draw = ImageDraw.Draw(image)
    if item["mark"] == 0:
        draw.ellipse((41, 42, 55, 56), fill="white")
    elif item["mark"] == 1:
        draw.rectangle((41, 42, 55, 56), fill="white")
    else:
        draw.polygon([(48, 39), (39, 56), (57, 56)], fill="white")
    if item["stripe"]:
        draw.line((29, 66, 66, 66), fill="#222222", width=4)
    return np.asarray(image)


def decorate_robot(robot, pid):
    torso = next(b for b in robot.iter("body") if b.get("name") == f"p{pid}/torso_link")
    rgba = " ".join(str(v) for v in TEAM_COLORS[pid // 2])
    for side in (-1, 1):
        ET.SubElement(
            torso,
            "geom",
            name=f"p{pid}/team-sign{side}",
            type="box",
            pos=f"{side * 0.15} 0 .15",
            size=".008 .075 .055",
            rgba=rgba,
            contype="0",
            conaffinity="0",
            group="4",
        )
        for k in range(pid // 2 + 1):
            ET.SubElement(
                torso,
                "geom",
                name=f"p{pid}/team-symbol{side}-{k}",
                type="sphere",
                pos=f"{side * 0.16} {-0.05 + k * 0.033} .16",
                size=".01",
                rgba="1 1 1 1",
                contype="0",
                conaffinity="0",
                group="4",
            )
        ET.SubElement(
            torso,
            "geom",
            name=f"p{pid}/machine-symbol{side}",
            type="box",
            pos=f"{side * 0.16} 0 .12",
            size=f".005 {(0.02 if pid % 2 == 0 else 0.045)} .006",
            rgba="1 1 1 1",
            contype="0",
            conaffinity="0",
            group="4",
        )


def fixtures(world, rotation):
    for team in range(4):
        x, y, _ = BASES[(team + rotation) % 4]
        ET.SubElement(
            world,
            "geom",
            name=f"dock-{team}",
            type="cylinder",
            pos=f"{x} {y} .025",
            size="1.3 .02",
            rgba=" ".join(map(str, TEAM_COLORS[team])),
            contype="0",
            conaffinity="0",
            group="3",
        )
    for i, x in enumerate((-16.7, 15.6)):
        body = ET.SubElement(
            world, "body", name=f"maintenance-{i}", mocap="true", pos=f"{x} 15 -20"
        )
        ET.SubElement(
            body,
            "geom",
            name=f"maintenance-{i}/barrier",
            type="box",
            size="2.2 .12 .8",
            rgba="1 .65 .05 1",
        )
    for i, y in enumerate((0, 30)):
        ET.SubElement(
            world,
            "geom",
            name=f"signal-{i}",
            type="sphere",
            pos=f"0 {y + 3.4} 2",
            size=".15",
            rgba="1 0 0 1",
            contype="0",
            conaffinity="0",
            group="3",
        )
