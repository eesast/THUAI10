"""Build messages locally; the server independently validates every submission."""

from typing import get_args

import numpy as np
from numpy.typing import ArrayLike

if __package__:
    from .api import Action, Interaction, RobotAction, TeamAction
else:
    from api import Action, Interaction, RobotAction, TeamAction


def action(joint_targets: ArrayLike, *, fire: bool = False) -> Action:
    """Copy 29 finite joint positions in radians into an API 1 action."""
    q = np.asarray(joint_targets)
    if q.shape != (29,) or q.dtype.kind not in "fiu":
        raise ValueError("joint_targets must be a real vector of shape (29,)")
    with np.errstate(over="ignore"):
        targets = q.astype(np.float64)
    if not np.isfinite(targets).all():
        raise ValueError("joint_targets must be finite float64 values")
    if type(fire) is not bool:
        raise ValueError("fire must be a bool")
    return {"joint_targets": targets, "fire": fire}


def robot_action(
    joint_targets: ArrayLike,
    *,
    fire: bool = False,
    shield: bool = False,
    interact: Interaction | None = None,
) -> RobotAction:
    """Build one robot's command for API 2."""
    if type(shield) is not bool:
        raise ValueError("shield must be a bool")
    if interact is not None and (
        not isinstance(interact, str) or interact not in get_args(Interaction)
    ):
        raise ValueError("invalid interact request")
    return {**action(joint_targets, fire=fire), "shield": shield, "interact": interact}


def team_action(
    first: RobotAction | None, second: RobotAction | None, *, choice: int | None = None
) -> TeamAction:
    """Assemble slots 0 and 1, including manually constructed robot dictionaries."""
    if choice is not None and (type(choice) is not int or choice not in (0, 1, 2)):
        raise ValueError("choice must be 0, 1, 2 or None")
    robots: list[RobotAction | None] = []
    for index, item in enumerate((first, second)):
        if item is None:
            robots.append(None)
            continue
        if (
            not isinstance(item, dict)
            or "joint_targets" not in item
            or item.keys() - {"joint_targets", "fire", "shield", "interact"}
        ):
            raise ValueError(f"invalid fields for robots[{index}]")
        robots.append(robot_action(**item))
    return {"robots": robots, "choice": choice}
