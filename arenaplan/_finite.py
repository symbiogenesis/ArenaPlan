# SPDX-License-Identifier: Apache-2.0
"""Bounded first-feasible search of small placement domains with arc consistency."""

from bisect import bisect_left
from collections import deque
from collections.abc import Iterator
from itertools import islice

from ._search import _blocked, _Edges, _Family, _gaps, _Location, _placement, _reserved
from .core import Instance, Placement, Pool

_WIDTH = 256
_TOTAL = 4096
_MAX_RANGES = 160_000
_MAX_SUPPORTS = 2_000_000


def _bits(mask: int) -> Iterator[int]:
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def _allowed(target: list[_Location], source: _Location, blocked: list[tuple[int, int]]) -> int:
    """Bit positions in the sorted target domain compatible with one source choice."""
    pool, base = source
    conflict = 0
    for left, right in blocked:
        first = bisect_left(target, (pool, base + left))
        stop = bisect_left(target, (pool, base + right), first)
        conflict |= (1 << stop) - (1 << first)
    return ((1 << len(target)) - 1) ^ conflict


def propose(instance: Instance, limits: dict[str, int], families: dict[str, _Family],
            pools: dict[str, Pool], edges: _Edges, budget: int) -> tuple[Placement | None, int]:
    """Return a first fit or no proposal. Exhaustion never certifies infeasibility."""
    if (budget < 1 or not families or len(families) > 64 or len(instance.buffers) > 96
            or len(pools) > 8 or sum(len(b.intervals) for b in instance.buffers) > 512
            or any(len(p.reserved) > 64 or p.reserved and p.reserved[-1][1] > limits[p.id]
                   for p in pools.values())):
        return None, 0

    groups = list(families.values())
    locations: list[list[_Location]] = []
    total = 0
    for family in groups:
        options = []
        for pool, domain in sorted(family.domains.items()):
            legal = _gaps(domain, _reserved(pools[pool], family.root.size))
            # A zero-size family cannot obstruct any other assignment.
            width = _WIDTH if family.root.size else 1
            options.extend((pool, x) for x in islice(legal, width + 1 - len(options)))
            if not family.root.size and options:
                break
            if len(options) > _WIDTH:
                return None, 0
        total += len(options)
        if not options or total > _TOTAL:
            return None, 0
        locations.append(options)

    domains = [(1 << len(options)) - 1 for options in locations]
    arcs: list[dict[int, list[int]]] = [{} for _ in groups]
    ranges = 0
    for i, source in enumerate(groups):
        for j, target in enumerate(groups):
            if i == j or source.domains.keys().isdisjoint(target.domains):
                continue
            # Each forbidden interval translates by the source root's base.
            blocked = list(_blocked(target, source, 0, edges))
            if not blocked:
                continue
            ranges += len(locations[i]) * len(blocked)
            if ranges > _MAX_RANGES:
                return None, 0
            allowed = [_allowed(locations[j], option, blocked) for option in locations[i]]
            if any(mask != domains[j] for mask in allowed):
                arcs[i][j] = allowed

    remaining = _MAX_SUPPORTS

    def propagate(state: list[int], queue: deque[int]) -> bool:
        nonlocal remaining
        pending = set(queue)
        while queue:
            i = queue.popleft()
            pending.remove(i)
            for j, allowed in arcs[i].items():
                unsupported = state[j]
                for bit in _bits(state[i]):
                    remaining -= 1
                    if remaining < 0:
                        return False
                    unsupported &= ~allowed[bit]
                    if not unsupported:
                        break
                if unsupported:
                    state[j] ^= unsupported
                    if not state[j]:
                        return False
                    if j not in pending:
                        queue.append(j)
                        pending.add(j)
        return True

    work = 1

    def compact(state: list[int]) -> Placement:
        """Shift low addresses first, retaining a complete solution throughout."""
        nonlocal work
        for i in sorted(range(len(groups)), key=lambda k: locations[k][state[k].bit_length() - 1]):
            if work >= budget:
                break
            bit = state[i].bit_length() - 1
            pool = locations[i][bit][0]
            first = bisect_left(locations[i], (pool, 0))
            lower = domains[i] & ((1 << bit) - (1 << first))
            if not lower:
                continue
            work += 1
            for j in arcs[i]:
                lower &= arcs[j][i][state[j].bit_length() - 1]
            if lower:
                state[i] = lower & -lower
        placed = {f.root.id: options[mask.bit_length() - 1]
                  for f, options, mask in zip(groups, locations, state, strict=True)}
        return _placement(instance, placed)

    def visit(state: list[int]) -> Placement | None:
        nonlocal work, remaining
        # Fewest remaining locations first. A high unresolved degree breaks ties.
        i = min((k for k, mask in enumerate(state) if mask.bit_count() > 1),
                key=lambda k: (state[k].bit_count(), -sum(state[j].bit_count() > 1 for j in arcs[k]),
                               -groups[k].root.size), default=None)
        if i is None:
            return compact(state)
        neighbors = [(state[j], state[j].bit_count(), allowed) for j, allowed in arcs[i].items()
                     if state[j].bit_count() > 1]
        remaining -= len(neighbors) * state[i].bit_count()
        if work >= budget or remaining < 0:
            return None

        def priority(bit: int) -> tuple[int, int, int]:
            # Maximize the options left for the most constrained neighbor.
            # Prefer the high end on ties to complement the earlier first fits.
            if not neighbors:
                return 0, 0, locations[i][bit][1]
            fewest, loss = _WIDTH, 0
            for mask, count, allowed in neighbors:
                left = (mask & allowed[bit]).bit_count()
                fewest = min(fewest, left)
                loss += 256 * (count - left) // count
            return -fewest, loss, -locations[i][bit][1]

        for bit in sorted(_bits(state[i]), key=priority):
            if work >= budget or remaining < 0:
                break
            work += 1
            child = state.copy()
            child[i] = 1 << bit
            if propagate(child, deque([i])):
                answer = visit(child)
                if answer is not None:
                    return answer
        return None

    if not propagate(domains, deque(range(len(groups)))):
        return None, work
    return visit(domains), work
