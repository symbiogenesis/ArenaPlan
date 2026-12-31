# SPDX-License-Identifier: Apache-2.0
"""Discover alignment witnesses for a single pool. Replay lives in core."""

from collections.abc import Callable, Sequence
from math import gcd

from . import _decisions
from .core import Buffer, Pool

type _Set = tuple[int | None, list[Buffer]]
type _Witness = tuple[int, int | None, list[Buffer], str]


def _live_sets(roots: Sequence[Buffer]) -> list[_Set]:
    """Keep sets immediately before departures, after at least one arrival."""
    events = [(t, entering, i) for i, b in enumerate(roots) for s, e in b.intervals
              for t, entering in ((s, True), (e, False))]
    active: dict[int, Buffer] = {}
    sets = []
    tick = None
    remaining = 65536
    for t, entering, i in sorted(events):
        if entering:
            active[i] = roots[i]
            tick = t
        else:
            if tick is not None:
                sets.append((tick, list(active.values())))
                tick = None
                remaining -= len(active)
                if remaining <= 0:
                    break
            del active[i]
    return sets


def _subset(roots: list[Buffer], pool: Pool) -> int:
    """For every possible last item, extend the cheapest preceding prefix."""
    fixed = sorted([*pool.reserved, *((b.fixed_offset, b.fixed_offset + b.size)
                                      for b in roots if b.fixed_offset is not None)])
    free = [b for b in roots if b.fixed_offset is None]
    ends = [0]
    for mask in range(1, 1 << len(free)):
        candidates = []
        remaining = mask
        while remaining:
            bit = remaining & -remaining
            remaining ^= bit
            b = free[bit.bit_length() - 1]
            end = ends[mask ^ bit]
            base = _decisions.Grid(0, end, b.alignment)
            for left, right in fixed:
                if _decisions.Gap(base, b.size, left):
                    break
                base = _decisions.SkipBlock(base, b.size, b.alignment, left, right)
            candidates.append(base + b.size)
        ends.append(min(candidates))
    return max(ends[-1], max((end for _, end in fixed), default=0))


def discover(roots: Sequence[Buffer], pool: Pool, floor: int, *,
             subset: Callable[[list[Buffer], Pool], int] | None = None,
             clique: list[Buffer] | None = None, target: int | None = None) -> _Witness | None:
    """Look beyond the raw peak. A lighter live set can need more padding."""
    if not roots or (target is not None and floor >= target):
        return None
    groups = _live_sets(roots)
    if clique:
        groups.append((None, clique))
    groups.sort(key=lambda group: -sum(b.size for b in group[1]))
    best = None
    transitions = 160000
    for tick, group in groups:
        # A common grid forces trailing padding on all but one root.
        # A coarser grid on a subset can help when one root has alignment 1.
        common = gcd(*(b.alignment for b in group))
        grids = {common}
        if len(group) > 14:
            grids.update(sorted({b.alignment for b in group}, reverse=True)[:8])
        for grid in sorted(grids):
            if grid == 1:
                continue
            members = group if grid == common else [b for b in group if b.alignment % grid == 0]
            step = gcd(*(b.alignment for b in members))
            padding = [_decisions.Padding(b.size, step) for b in members]
            bound = _decisions.GridBound(sum(b.size for b in members), sum(padding), max(padding))
            if bound > floor:
                floor = bound
                best = bound, tick, members, "grid-v1"
        if target is not None and floor >= target:
            return best
        # With one alignment and no fixed obstacles the grid bound is exact.
        if len(group) > 14 or len(pool.reserved) > 16 or (
                not pool.reserved and all(b.alignment == common and b.fixed_offset is None for b in group)):
            continue
        free = sum(b.fixed_offset is None for b in group)
        cost = _decisions.SubsetCost(free, 1 << free, len(pool.reserved) + len(group) - free)
        if cost > transitions:
            continue
        transitions -= cost
        bound = (subset or _subset)(group, pool)
        if bound > floor:
            floor = bound
            best = bound, tick, group, "subset-v1"
            if target is not None and floor >= target:
                break
    return best
