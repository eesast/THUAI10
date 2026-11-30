"""Compare renderer/physics overhead without changing the policy or world inputs."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source-root", type=Path, default=Path(__file__).resolve().parents[3] / "logic/mujoco"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--seconds", type=float, default=2)
    parser.add_argument("--spectator", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source_root.resolve()))
    from embodied_arena.config import MatchConfig
    from embodied_arena.display import composite
    from embodied_arena.engine import Arena

    config = MatchConfig(
        scene="cyber_city", duration=args.seconds, seed=7, task_set="mixed-v1", render_shadows=False
    )
    phases = {"physics": 0.0, "observation": 0.0, "replay": 0.0}
    started = time.perf_counter()
    arena = Arena(config, cameras=True)
    setup = time.perf_counter() - started
    captures = 0
    started = time.perf_counter()
    try:
        last_capture = -100.0
        for _ in range(round(config.duration / config.control_dt)):
            tick = time.perf_counter()
            observations = [arena.observation(p) for p in (0, 1)]
            phases["observation"] += time.perf_counter() - tick
            if arena.time - last_capture >= (0.5 if args.legacy else 1.0) - 1e-8:
                tick = time.perf_counter()
                image = (
                    composite(arena) if args.legacy else composite(arena, spectator=args.spectator)
                )
                # Include actual JPEG encoding, matching the platform path.
                import io

                image.save(io.BytesIO(), format="JPEG", quality=82 if args.legacy else 76)
                phases["replay"] += time.perf_counter() - tick
                last_capture = arena.time
                captures += 1
            tick = time.perf_counter()
            arena.step([{"joint_targets": r.home.copy(), "fire": False} for r in arena.robots])
            phases["physics"] += time.perf_counter() - tick
            assert all(obs["schema_version"] == 1 for obs in observations)
        wall = time.perf_counter() - started
        report = {
            "legacy": args.legacy,
            "spectator": args.spectator,
            "simulated_seconds": arena.time,
            "wall_seconds": wall,
            "setup_seconds": setup,
            "phases": phases,
            "captures": captures,
            "real_time_factor": arena.time / wall,
            "qpos_sha256": hashlib.sha256(
                b"".join(row[1].tobytes() for row in arena.traces)
            ).hexdigest(),
            "scores": [p.score for p in arena.referee.players],
            "ngeom": arena.model.ngeom,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report), flush=True)
    finally:
        arena.close()


if __name__ == "__main__":
    main()
