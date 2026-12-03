"""Real fixed-image vulnerability scan and isolated-container checks, outside live data."""

import argparse
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
sys.path.insert(0, str(ROOT))


def main():
    from embodied_arena.platform.app import create_app
    from embodied_arena.platform.isolation import probe
    from embodied_arena.platform.settings import Settings

    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    folder = ROOT / "artifacts/security_validation" / uuid.uuid4().hex
    app = create_app(
        Settings(
            data=folder,
            workers=False,
            **(
                {"environment": "arena-python-v1", "image": "thuai10-mujoco-policy:1"}
                if args.legacy
                else {}
            ),
        )
    )
    node = probe(app.state.settings)
    if not node["ready"]:
        raise RuntimeError(node["message"])
    app.state.store.execute(
        "UPDATE environments SET image_id=? WHERE id=?",
        (node["image_id"], app.state.settings.environment),
    )
    audit = app.state.queue.security
    audit.start(app.state.settings.environment)
    while audit.thread.is_alive():
        audit.thread.join(timeout=15)
        if audit.thread.is_alive():
            print("Security scan running", flush=True)
    report = ROOT / "artifacts/security_validation/latest.json"
    report.write_text(
        json.dumps({"data": str(folder), "report": audit.state}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        json.dumps({k: v for k, v in audit.state.items() if k != "findings"}, ensure_ascii=True),
        flush=True,
    )
    if not args.legacy and any(
        audit.state.get("vulnerabilities", {}).get(k, 0) for k in ("HIGH", "CRITICAL")
    ):
        raise RuntimeError("新运行环境仍含高危或严重漏洞，禁止验收")
    if audit.state["state"] != "completed":
        raise RuntimeError(audit.state["message"])


if __name__ == "__main__":
    main()
