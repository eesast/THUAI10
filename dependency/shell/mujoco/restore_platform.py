"""Restore a verified snapshot into a fresh data directory."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def restore(snapshot, destination):
    from embodied_arena.platform.archives import restore as restore_verified

    return restore_verified(snapshot, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(restore(args.snapshot, args.destination), ensure_ascii=False))
