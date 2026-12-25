# SPDX-License-Identifier: Apache-2.0
"""Optional weighted byte reuse under checked pool ceilings.

Soft pairs affect proposal ranking only. Hard placement constraints and
the independently checked byte objective are unchanged.
"""

from collections.abc import Iterator
from typing import Any

from . import _search
from .core import (
    Buffer,
    Instance,
    Placement,
    PlannerError,
    _check_placement,
    _checked_rows,
    _extents,
    _key,
    _number,
    _sequence,
    _snapshot,
    _text,
)

type _Penalties = tuple[tuple[str, str, int], ...]
type _Layout = dict[str, tuple[str, int]]


def _penalties(instance: Instance, raw: object) -> _Penalties:
    """Detach the supplied weights before invoking any callbacks."""
    if raw is None:
        return ()
    roots = {b.id: b.alias_of or b.id for b in instance.buffers}
    pairs = {}
    for item in _sequence(raw, "reuse_penalties"):
        edge = _sequence(item, "reuse penalty")
        if len(edge) != 3:
            raise PlannerError("reuse penalty requires two buffer IDs and a positive integer cost")
        a, b = sorted((_text(edge[0], "reuse penalty"), _text(edge[1], "reuse penalty")))
        if a not in roots or b not in roots or roots[a] == roots[b]:
            raise PlannerError("reuse penalties must join known buffers with distinct roots")
        if (a, b) in pairs:
            raise PlannerError("duplicate reuse penalty")
        pairs[a, b] = _number(edge[2], "reuse cost", 1)
    return tuple((a, b, w) for (a, b), w in sorted(pairs.items()))


def _active(buffers: dict[str, Buffer], rows: Placement, penalties: _Penalties) -> Iterator[tuple[str, str, int]]:
    """Measure supplied member spans directly, independently of search domains."""
    spans = {r["id"]: (r["pool"], r["offset"], r["offset"] + buffers[r["id"]].size) for r in rows}
    for a, b, cost in penalties:
        pool_a, start_a, end_a = spans[a]
        pool_b, start_b, end_b = spans[b]
        if pool_a == pool_b and max(start_a, start_b) < min(end_a, end_b):
            yield a, b, cost


def reuse_cost(instance: Instance, placement: object, reuse_penalties: object) -> int:
    """Check a placement and sum the weights of same-pool overlapping byte ranges."""
    instance = _snapshot(instance)
    penalties = _penalties(instance, reuse_penalties)
    rows, _ = _checked_rows(instance, placement)
    return sum(w for _, _, w in _active({b.id: b for b in instance.buffers}, rows, penalties))


def _best_start(domain: range, hard: list[tuple[int, int]],
                soft: list[tuple[int, int, int]]) -> tuple[int, int] | None:
    """Minimum (cost, base) on a progression with forbidden and weighted intervals.

    Round both ends of every half-open interval up to the progression.
    The accumulated cost is constant until the next such endpoint.
    """
    if domain.start >= domain.stop:
        return None
    changes = {domain.start: 0}

    def add(start: int, end: int, weight: int) -> None:
        if end <= domain.start or start >= domain.stop:
            return
        left = max(start, domain.start)
        left += (domain.start - left) % domain.step
        right = end + (domain.start - end) % domain.step
        if left < min(right, domain.stop):
            changes[left] = changes.get(left, 0) + weight
            if right < domain.stop:
                changes[right] = changes.get(right, 0) - weight

    # One forbidden overlap outweighs all the soft edges together.
    barrier = 1 + sum(w for _, _, w in soft)
    for left, right in hard:
        add(left, right, barrier)
    for left, right, cost in soft:
        add(left, right, cost)
    best = None
    weight = 0
    for base, delta in sorted(changes.items()):
        weight += delta
        if weight < barrier and (best is None or weight < best[0]):
            best = weight, base
            if weight == 0:
                break
    return best


def _refine(instance: Instance, placement: Placement, penalties: _Penalties,
            limits: dict[str, int], budget: int) -> tuple[Placement, dict[str, Any]]:
    """Improve a checked incumbent, charging one step per family insertion."""
    buffers = {b.id: b for b in instance.buffers}
    roots = {b.id: b.alias_of or b.id for b in instance.buffers}
    heights = _extents(instance, placement)
    initial = sum(w for _, _, w in _active(buffers, placement, penalties))
    info = {"initial_cost": initial, "cost": initial, "pair_count": len(penalties),
            "initial_pool_heights": heights, "pool_heights": heights, "pool_limits": dict(limits),
            "work": 0, "budget": budget}
    if not budget or not initial:
        return placement, info
    pools = {p.id: p for p in instance.pools}
    families = _search._families(instance, pools, limits)
    conflicts = set(instance.conflicts)
    obstacles = _search._obstacles(families, conflicts) if len(instance.buffers) <= 128 else None
    neighbors: dict[str, list[tuple[Buffer, Buffer, int]]] = {}
    for a, b, cost in penalties:
        if buffers[a].size and buffers[b].size:
            neighbors.setdefault(roots[a], []).append((buffers[a], buffers[b], cost))
            neighbors.setdefault(roots[b], []).append((buffers[b], buffers[a], cost))

    def insert(name: str, partial: _Layout) -> bool:
        """Optimize this whole family against all currently placed families."""
        info["work"] += 1
        family = families[name]
        size = family.root.size
        choices = []
        pool_highs = {p: pools[p].reserved[-1][1] if pools[p].reserved else 0 for p in family.domains}
        for other, (space, base) in partial.items():
            if space in pool_highs:
                block_size = families[other].root.size
                if block_size and base + block_size > pool_highs[space]:
                    pool_highs[space] = base + block_size
        name_obstacles = obstacles[name] if obstacles is not None else None
        for pool, domain in family.domains.items():
            high = pool_highs[pool]
            hard = _search._reserved(pools[pool], size)
            if name_obstacles is not None:
                for other, lo, hi in name_obstacles:
                    if (loc := partial.get(other)) is not None and loc[0] == pool:
                        hard.append((lo + loc[1], hi + loc[1]))
            else:
                for other, (space, base) in partial.items():
                    if space == pool:
                        hard.extend(_search._blocked(family, families[other], base, conflicts))
            soft = []
            for left, right, weight in neighbors.get(name, ()):
                partner = partial.get(roots[right.id])
                if partner is not None and partner[0] == pool:
                    relative = partner[1] + right.alias_offset - left.alias_offset
                    soft.append((relative - left.size + 1, relative + right.size, weight))
            result = _best_start(domain, hard, soft)
            if result is not None:
                cost, base = result
                growth = max(0, base + size - high) if size else 0
                choices.append((cost, growth, pool, base))
        if not choices:
            return False
        _, _, pool, base = min(choices)
        partial[name] = pool, base
        return True

    best = placement
    rank = initial, _key(placement, heights)
    placed = {r["id"]: (r["pool"], r["offset"]) for r in placement if r["id"] in families}

    def repair(order: list[str]) -> bool:
        nonlocal best, rank, placed
        if info["work"] + len(order) > budget:
            return False
        trial = placed.copy()
        for name in order:
            del trial[name]
        if not all(insert(name, trial) for name in order) or trial == placed:
            return False
        rows = _search._placement(instance, trial)
        cost = sum(w for _, _, w in _active(buffers, rows, penalties))
        extents = _extents(instance, rows)
        key = cost, _key(rows, extents)
        if (key >= rank or any(h > limits[p] for p, h in extents.items())
                or _check_placement(instance, rows)):
            return False
        best, rank, placed = rows, key, trial
        info.update(cost=cost, pool_heights=extents)
        return True

    # Improve individual placements, then reconsider groups together. A tight
    # ceiling can require moving a hard blocker with no penalties of its own.
    participants = [name for name in families if name in neighbors]
    weighted = sorted(participants, key=lambda k: -sum(w for _, _, w in neighbors[k]))
    by_size = sorted(families, key=lambda k: (_search._priority(families[k]), -families[k].root.size))
    while info["work"] < budget and info["cost"]:
        improved = False
        for name in participants:
            if info["work"] == budget or not info["cost"]:
                return best, info
            improved |= repair([name])
        if improved:
            continue
        if any(repair(order) for order in (weighted, weighted[::-1], by_size, by_size[::-1])):
            continue
        active = sorted(_active(buffers, best, penalties), key=lambda edge: -edge[2])
        focus = dict.fromkeys(roots[b] for a, b, _ in active for b in (a, b))
        for left in focus:
            for right in by_size:
                if info["work"] + 2 > budget:
                    return best, info
                if left == right or placed[right][0] not in families[left].domains:
                    continue
                if repair([left, right]) or repair([right, left]):
                    improved = True
                    break
            if improved:
                break
        if not improved:
            break
    return best, info
