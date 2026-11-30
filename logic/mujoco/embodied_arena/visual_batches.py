"""Batch opaque, non-colliding static boxes without changing their triangles."""

import xml.etree.ElementTree as ET
from collections import defaultdict

import numpy as np


def batch_static_boxes(root):
    from .city_meshes import Mesh

    world, assets = root.find("worldbody"), root.find("asset")
    materials = {m.get("name"): m for m in assets.findall("material")}
    groups = defaultdict(list)
    allowed = {
        "name",
        "type",
        "pos",
        "size",
        "material",
        "rgba",
        "group",
        "contype",
        "conaffinity",
        "mass",
    }
    for geom in world.findall("geom"):
        if set(geom.attrib) - allowed or geom.get("type") != "box" or geom.get("group") != "3":
            continue
        if geom.get("contype") != "0" or geom.get("conaffinity") != "0" or geom.get("mass") != "0":
            continue
        material = materials.get(geom.get("material"))
        if material is None or material.get("texture"):
            continue
        color = np.fromstring(geom.get("rgba", material.get("rgba", "1 1 1 1")), sep=" ")
        if len(color) != 4 or color[3] != 1:
            continue
        center = np.fromstring(geom.get("pos", "0 0 0"), sep=" ")
        half = np.fromstring(geom.get("size", ""), sep=" ")
        if len(center) != 3 or len(half) != 3:
            continue
        # Small spatial buckets avoid creating a single city-wide mesh bound.
        bucket = tuple(np.floor(center / 8).astype(int))
        groups[(geom.get("material"), geom.get("rgba"), bucket)].append((geom, center, half))
    removed = 0
    for index, ((material, rgba, _), boxes) in enumerate(groups.items()):
        if len(boxes) < 4:
            continue
        mesh = Mesh()
        for geom, center, half in boxes:
            mesh.box(center, half)
            world.remove(geom)
        name = f"visual_batch_{index}"
        mesh.asset(assets, name)
        attributes = {
            "name": name,
            "type": "mesh",
            "mesh": name,
            "material": material,
            "group": "3",
            "contype": "0",
            "conaffinity": "0",
            "mass": "0",
        }
        if rgba:
            attributes["rgba"] = rgba
        ET.SubElement(world, "geom", **attributes)
        removed += len(boxes) - 1
    return removed
