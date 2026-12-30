# SPDX-License-Identifier: Apache-2.0
"""Optional interval first fit using a caller-supplied HoldFast evaluator."""

from bisect import insort
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from . import _search
from .core import (
    Instance,
    Placement,
    PlannerError,
    UnsupportedError,
    _check_placement,
    _snapshot,
)

type Evaluator = Callable[[bytes, str, Literal["Nat", "bool"]], Any]


class NoFit(PlannerError):
    """First fit ran out of space. Another order may still fit."""


class HoldFastCandidate:
    """Pass toolchain.evaluate from a trusted HoldFast environment."""

    def __init__(self, evaluate: Evaluator) -> None:
        self._evaluate = evaluate
        self._source = (Path(__file__).parent / "native/first_fit.hf").read_bytes()

    @property
    def source(self) -> bytes:
        """The exact HoldFast bytes supplied to the evaluator."""
        return self._source

    def __call__(self, instance: Instance) -> Placement:
        instance = _snapshot(instance)
        if not _search._simple_intervals(instance) or not 1 <= len(instance.buffers) <= 64:
            raise UnsupportedError("HoldFast requires 1–64 simple interval buffers in one pool")
        pool, = instance.pools
        placed: list[tuple[int, int, int, int]] = []
        offsets: dict[str, int] = {}
        for b in sorted(instance.buffers, key=lambda b: -b.size):
            start, end = b.intervals[0]
            offset = 0
            for left, right, other_start, other_end in placed:
                # Only validated naturals enter the expression. Names stay in Python.
                call = (f"Advance({offset}, {b.size}, {b.alignment}, {start}, {end}, "
                        f"{left}, {right}, {other_start}, {other_end})")
                offset = self._evaluate(self._source, call, "Nat").value
                if type(offset) is not int or offset < 0:
                    raise PlannerError("HoldFast returned an invalid offset")
            call = f"Fits({offset}, {b.size}, {b.alignment}, {pool.capacity})"
            fits = self._evaluate(self._source, call, "bool").value
            if type(fits) is not bool:
                raise PlannerError("HoldFast returned an invalid fit decision")
            if not fits:
                raise NoFit(f"HoldFast first fit exhausted capacity at {b.id}")
            insort(placed, (offset, offset + b.size, start, end))
            offsets[b.id] = offset

        rows = [{"id": b.id, "pool": pool.id, "offset": offsets[b.id]} for b in instance.buffers]
        if findings := _check_placement(instance, rows):
            raise PlannerError("HoldFast placement refused: " + "; ".join(findings))
        return rows
