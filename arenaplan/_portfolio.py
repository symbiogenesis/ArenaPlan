# SPDX-License-Identifier: Apache-2.0
"""Additional aligned-gap orders and local repairs for automatic search."""

from collections.abc import Iterator

from . import _decisions
from ._search import (
    _blocked,
    _Edges,
    _Family,
    _fill,
    _Location,
    _Obstacles,
    _obstacles,
    _placement,
    _priority,
)
from .core import Instance, Placement, Pool
lazy from ._reorder import improve

type _Layout = dict[str, _Location]
type _Score = tuple[int, tuple[_Location, ...]]
ORDER_COUNT = 6


def _pressure_order(families: dict[str, _Family]) -> tuple[list[str], dict[str, int]]:
    """Rank by the heaviest live set during any use of a family.

    Count a live family's full size once, even with overlapping views.
    This deliberately conservative estimate is used for ordering only.
    Durations use original ticks. Never expand a sparse time coordinate.
    """
    events: dict[int, list[tuple[str, int]]] = {}
    for name, family in families.items():
        for b in family.members:
            if b.size:
                for start, end in b.intervals:
                    events.setdefault(start, []).append((name, 1))
                    events.setdefault(end, []).append((name, -1))
    peak = dict.fromkeys(families, 0)
    duration = dict.fromkeys(families, 0)
    first = {}
    counts = dict.fromkeys(families, 0)
    active = set()
    load = 0
    previous = 0
    for tick, changes in sorted(events.items()):
        for name in active:
            peak[name] = max(peak[name], load)
            duration[name] += tick - previous
        for name, delta in changes:
            counts[name] += delta
            if not counts[name]:
                active.remove(name)
                load -= families[name].root.size
            elif name not in active:
                first.setdefault(name, tick)
                active.add(name)
                load += families[name].root.size
        previous = tick
    order = sorted(families, key=lambda k: (_priority(families[k]), -peak[k], -duration[k],
                                            first.get(k, 0), -families[k].root.size))
    return order, peak


def _chain(start: str, placed: _Layout, families: dict[str, _Family], edges: _Edges,
           obstacles: _Obstacles | None = None) -> list[str]:
    """Follow earlier aligned gaps blocked by other roots or their views."""
    group = [start]
    for name in group:
        family = families[name]
        pool, offset = placed[name]
        blockers = []
        if obstacles is not None:
            for other, lo, hi in obstacles[name]:
                if other in group or (loc := placed.get(other)) is None:
                    continue
                space, base = loc
                if space not in family.domains:
                    continue
                domain = family.domains[space]
                stop = offset if space == pool else domain.stop
                # The last legal grid point below this obstruction's end.
                point = min(hi + base, stop) - 1
                point -= (point - domain.start) % domain.step
                if point >= max(lo + base, domain.start):
                    blockers.append((space != pool, -point, other))
        else:
            for other, (space, base) in placed.items():
                if other in group or space not in family.domains:
                    continue
                domain = family.domains[space]
                stop = offset if space == pool else domain.stop
                for left, right in _blocked(family, families[other], base, edges):
                    # The last legal grid point below this obstruction's end.
                    point = min(right, stop) - 1
                    point -= (point - domain.start) % domain.step
                    if point >= max(left, domain.start):
                        blockers.append((space != pool, -point, other))
        # Give upstream blockers a turn even if the first root is dense.
        added = 0
        for _, _, other in sorted(blockers):
            if other not in group:
                group.append(other)
                added += 1
                if len(group) == 8:
                    return group
                if added == 2:
                    break
    return group


def _moves(placed: _Layout, families: dict[str, _Family], edges: _Edges,
           obstacles: _Obstacles | None = None) -> Iterator[list[str]]:
    """Reconsider each pool's high end, keeping unrelated families fixed."""
    ends = {}
    for name, (pool, base) in placed.items():
        size = families[name].root.size
        if size:
            ends[pool] = max(ends.get(pool, 0), base + size)
    for name, (pool, base) in placed.items():
        if not families[name].root.size or base + families[name].root.size != ends[pool]:
            continue
        # Moving the root alone can change its pool or fill a lower gap.
        yield [name]
        group = _chain(name, placed, families, edges, obstacles)
        for count in range(2, len(group) + 1):
            yield group[:count]
        if len(group) > 1:
            yield group[::-1]
            yield sorted(group, key=lambda k: -families[k].root.size)
            for i in range(1, len(group)):
                yield [name, group[i], *group[1:i], *group[i + 1:]]
                yield [group[i], name, *group[1:i], *group[i + 1:]]


def propose(instance: Instance, families: dict[str, _Family], pools: dict[str, Pool],
            edges: _Edges, degree: dict[str, int], incumbent: Placement | None,
            target: int, budget: int, tie_limits: dict[str, int] | None,
            *, assignment: dict[str, str] | None = None, limits: dict[str, int] | None = None,
            obstacles: _Obstacles | None = None,
            ) -> Iterator[tuple[str, Placement | None, int]]:
    """Spend one unit per tried order, including failed or partial repairs."""
    seeds: dict[_Score, _Layout] = {}
    original = sum(tie_limits.values()) if tie_limits is not None else 0
    # Translation to a new base is the only part of a blocking interval
    # that changes on reinsertion. Cache the relative spans for small jobs.
    if obstacles is None and len(instance.buffers) <= 128 and budget >= 24:
        obstacles = _obstacles(families, edges)

    def score(placed: _Layout, heights: dict[str, int], *, ceiling: int | None = None) -> _Score | None:
        total = sum(heights.values())
        if ceiling is not None and total > ceiling:
            return None
        if tie_limits is not None and total >= original and any(
                h > tie_limits[p] for p, h in heights.items()):
            return None
        return total, tuple(placed[k] for k in families)

    def keep(placed: _Layout, heights: dict[str, int]) -> None:
        key = score(placed, heights)
        if key is not None:
            seeds.setdefault(key, placed)

    if incumbent is not None:
        seed = {r["id"]: (r["pool"], r["offset"]) for r in incumbent if r["id"] in families}
        keep(seed, _fill((), seed, families, pools, edges))

    failed: list[tuple[int, list[str]]] = []
    pressure, peak = _pressure_order(families)
    by_degree = sorted(families, key=lambda k: (_priority(families[k]), -degree[k], -families[k].root.size))
    # Sweep backward from each family's last use. Preserve input order
    # for simultaneous releases, independent of demand and object size.
    last = {k: max((b.intervals[-1][1] for b in f.members if b.intervals and b.size), default=0)
            for k, f in families.items()}
    by_release = sorted(families, key=lambda k: (_priority(families[k]), -last[k]))
    orders = [("greedy-pressure", pressure), ("greedy-conflicts", by_degree),
              ("greedy-last-use", by_release)]
    if len(families) >= 6:
        # Integer scores avoid floating point ties, even at the 63-bit limit.
        # Keep both policies. A flexible root can be more constrained by
        # alignment than another root that has only one eligible pool.
        weighted = {k: _decisions.Pressure(f.root.size, degree[k], peak[k]) for k, f in families.items()}
        by_pressure = sorted(families, key=lambda k: (_priority(families[k]), -weighted[k],
                                                       -families[k].root.size))

        def priority(k: str) -> int:
            root = families[k].root
            return _decisions.Weighted(root.size, root.alignment, degree[k], peak[k])

        by_alignment = sorted(families, key=priority, reverse=True)
        orders.extend([("weighted-pressure", by_pressure), ("weighted-alignment", by_alignment)])
        if assignment:
            orders.append(("pool-assignment", by_alignment))
    classic = set()
    for strategy, order in orders:
        if not budget:
            return
        if strategy == "weighted-pressure":
            classic = set(seeds)
        budget -= 1
        placed: _Layout = {}
        preferred = assignment if strategy == "pool-assignment" else None
        heights = _fill(order, placed, families, pools, edges, preferred=preferred, obstacles=obstacles)
        if len(placed) < len(order):
            failed.append((len(placed), order))
            yield strategy, None, 1
        else:
            keep(placed, heights)
            yield strategy, _placement(instance, placed), 1

    # A tight ceiling may defeat every seed. Promote the first unplaced
    # family in each failed order, giving it a turn ahead of its blockers.
    trials = 0
    seen = set()
    while not seeds and failed and trials < min(budget, 12):
        pos, order = failed.pop(0)
        if not pos:
            continue
        trial = [order[pos], *order[:pos], *order[pos + 1:]]
        if tuple(trial) in seen:
            continue
        seen.add(tuple(trial))
        placed = {}
        heights = _fill(trial, placed, families, pools, edges, obstacles=obstacles)
        trials += 1
        if len(placed) < len(order):
            failed.append((len(placed), trial))
        else:
            keep(placed, heights)

    if not seeds:
        if trials:
            yield "blocker-repair", None, trials
        return
    # Different seeds can have different local minima. Improve each
    # independently, starting with the cheapest, and keep the best overall.
    ranked = sorted(seeds)
    winner = ranked[0]
    improved = seeds[winner] if trials else None
    # Protect the original seeds' repair allowance. A better first fit
    # need not have a better local minimum.
    can_reorder = (limits is not None and 6 <= len(families) <= 128 and len(pools) <= 8
                   and not any(p.reserved for p in pools.values())
                   and all(b.size and b.alias_of is None and b.fixed_offset is None
                           for b in instance.buffers))
    spare = max(0, budget - min(512, 16384 // len(instance.buffers))) if can_reorder else 0
    budget -= spare
    for key in sorted(ranked, key=lambda k: k not in classic):
        current = seeds[key]
        while winner[0] > target and trials < budget:
            seen.clear()
            for group in _moves(current, families, edges, obstacles):
                if trials >= budget:
                    break
                if tuple(group) in seen:
                    continue
                seen.add(tuple(group))
                placed = current.copy()
                for name in group:
                    del placed[name]
                heights = _fill(group, placed, families, pools, edges, obstacles=obstacles)
                trials += 1
                rank = score(placed, heights, ceiling=key[0]) if len(placed) == len(families) else None
                if rank is not None and rank < key:
                    current, key = placed, rank
                    if rank < winner:
                        improved, winner = placed, rank
                    break  # Recompute the high ends and dependency chains.
            else:
                break
    if trials:
        yield "blocker-repair", _placement(instance, improved) if improved else None, trials
    remaining = spare + budget - trials
    if can_reorder and remaining > 0 and winner[0] > target:
        refined, used = improve(families, edges, limits, improved or seeds[winner], target, remaining, tie_limits)
        yield "rank-repair", _placement(instance, refined) if refined else None, used
