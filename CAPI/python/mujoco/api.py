"""Public observation and action contracts for solo (v1) and team (v2) policies."""

from typing import Literal, TypedDict

import numpy as np
from numpy.typing import NDArray


class Proprioception(TypedDict):
    joint_names: list[str]
    q: NDArray[np.float64]
    dq: NDArray[np.float64]
    base_quat: NDArray[np.float64]
    gyro: NDArray[np.float64]
    foot_contacts: list[int]


class VisualObservation(TypedDict):
    time: float
    rgb: NDArray[np.uint8]
    depth: NDArray[np.float32]
    fovy_degrees: float
    depth_unit: str


class TaskObservation(TypedDict):
    id: str
    kind: Literal["public", "private"]
    text: str
    reference_rgb: NDArray[np.uint8]


class GameState(TypedDict):
    health: float
    score: float
    alive: bool
    stun_remaining: float
    cooldown_remaining: float
    remaining: float


class Observation(TypedDict):
    schema_version: int
    time: float
    player: int
    reset_count: int
    proprio: Proprioception
    visual: VisualObservation | None
    tasks: list[TaskObservation]
    game: GameState


class Action(TypedDict):
    joint_targets: NDArray[np.float64] | list[float]
    fire: bool


Interaction = Literal["scan", "pickup", "transfer", "accept", "drop", "upload", "control"]


class RobotAction(Action, total=False):
    shield: bool
    interact: Interaction | None


class RobotState(TypedDict):
    health: float
    shield: float
    shield_active: bool
    shield_ready_in: float
    alive: bool
    cooldown_remaining: float
    protection_remaining: float
    cargo: str | None


class RobotObservation(TypedDict):
    robot: int
    reset_count: int
    proprio: Proprioception
    visual: VisualObservation | None
    game: RobotState


class TeamAction(TypedDict):
    robots: list[RobotAction | None]
    choice: int | None


class TeamObservation(TypedDict):
    schema_version: int
    rules_version: str
    team: int
    time: float
    remaining: float
    robots: list[RobotObservation]
    mission: dict
    public_tasks: list[dict]
