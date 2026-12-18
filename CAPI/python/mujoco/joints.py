"""Reusable permutations between observation and controller joint orders."""

from collections.abc import Sequence

import numpy as np
from numpy.typing import ArrayLike, NDArray


class JointMap:
    def __init__(self, observed: Sequence[str], controller: Sequence[str]):
        self._observed = tuple(observed)
        names = tuple(controller)
        if (
            not names
            or len(names) != len(self._observed)
            or not all(isinstance(name, str) and name for name in self._observed + names)
        ):
            raise ValueError("joint orders must contain equally many non-empty names")
        indices = {name: i for i, name in enumerate(self._observed)}
        if len(indices) != len(names) or indices.keys() != set(names):
            raise ValueError("joint orders must contain the same unique names")
        self._forward = np.array([indices[name] for name in names])
        self._inverse = np.argsort(self._forward)

    def matches(self, observed: Sequence[str]) -> bool:
        """Return whether the cached permutation still matches the observation."""
        return tuple(observed) == self._observed

    def _apply(self, values: ArrayLike, order: NDArray) -> NDArray:
        vector = np.asarray(values)
        if vector.shape != order.shape:
            raise ValueError(f"expected joint vector of shape {order.shape}")
        return vector[order]

    def to_controller(self, values: ArrayLike) -> NDArray:
        return self._apply(values, self._forward)

    def to_observation(self, values: ArrayLike) -> NDArray:
        return self._apply(values, self._inverse)
