# SPDX-License-Identifier: Apache-2.0
"""Replayable bounds for summed heights when roots may move between pools.

The inputs are validated snapshots and limits. Discovery chooses ticks.
Replay reconstructs their live roots from the original intervals, independently
of search, its domain reductions and any hinted pool assignments.
"""

from collections import defaultdict
from collections.abc import Iterator
from functools import cache
from itertools import product
from math import prod
from operator import or_

from .core import MAX_INTEGER, Buffer, Instance

TICKS = "independent-pool-ticks-v1"
DP = "independent-pool-dp-v1"
DEFAULT_BUDGET = 1_000_000
_MAX_TICKS = 256
_MAX_STATES = 32768

type _Roots = list[Buffer]
type _Masks = tuple[int, ...]
type _State = tuple[tuple[int, ...], int]  # Heights and optional assignment bits.


class _Cutoff(Exception):
    pass


def _prepare(instance: Instance) -> tuple[_Roots, list[tuple[int, ...]]] | None:
    if not 2 <= len(instance.pools) <= 8 or len(instance.buffers) > 512:
        return None
    roots = [b for b in instance.buffers if b.alias_of is None and b.size and b.intervals]
    if (not roots or sum(len(b.intervals) for b in roots) > 1024
            or any(len(p.reserved) > 64 for p in instance.pools)):
        return None
    roots.sort(key=lambda b: b.alignment)
    # Ignoring view restrictions enlarges the feasible set. A live view alone
    # may protect only part of a backing buffer, so never charge it as a root.
    index = {p.id: i for i, p in enumerate(instance.pools)}
    options = [(index[b.fixed_pool],) if b.fixed_pool is not None
               else tuple(index[p] for p in b.allowed_pools) for b in roots]
    return roots, options


def _snapshots(roots: _Roots) -> list[tuple[int, int]]:
    """Keep the last start before each release, removing contained live sets."""
    changes: dict[int, int] = defaultdict(int)
    for i, root in enumerate(roots):
        for start, end in root.intervals:
            changes[start] |= 1 << i
            changes[end] |= 1 << i
    active = 0
    starts = []
    for tick, bits in sorted(changes.items()):
        entering = bits & ~active
        active ^= bits  # Intervals of one root are disjoint and nonadjacent.
        if entering:
            if starts and starts[-1][1] & active == starts[-1][1]:
                starts.pop()
            starts.append((tick, active))
    return starts


def _ticks(roots: _Roots, options: list[tuple[int, ...]], snapshots: list[tuple[int, int]],
           pools: int, budget: int) -> tuple[list[int], int]:
    """Maximize the sum of roots live at every one of their eligible ticks."""
    forced = [0] * pools
    eligible = [0] * pools
    for i, choices in enumerate(options):
        for pool in choices:
            eligible[pool] |= 1 << i
            if len(choices) == 1:
                forced[pool] |= 1 << i

    @cache
    def weight(mask: int) -> int:
        total = 0
        while mask:
            bit = mask & -mask
            total += roots[bit.bit_length() - 1].size
            mask ^= bit
        return total

    if pools == 2 and len(snapshots) ** 2 * len(roots) <= budget:
        # Check every pair when affordable. The flexible part is an
        # intersection, so a root can never be charged to both pools.
        movable = eligible[0] & eligible[1]
        value, a, b = max((weight(x & forced[0]) + weight(y & forced[1]) + weight(x & y & movable), a, b)
                          for a, x in snapshots for b, y in snapshots)
        return [a, b], value

    # For larger products improve one pool at a time. Every partial result
    # is already a complete witness, regardless of the optimization order.
    seed = max(snapshots, key=lambda s: weight(s[1]))
    chosen = [seed] * pools
    best = weight(seed[1])
    rounds = min(3, (budget // (len(snapshots) * len(roots)) - 1) // pools)
    for _ in range(rounds):
        before = best
        for i in range(pools):
            remaining = (1 << len(roots)) - 1
            for j, (_, live) in enumerate(chosen):
                if i != j:
                    remaining &= live | ~eligible[j]
            value, tick, live = max((weight(remaining & (live | ~eligible[i])), tick, live)
                                    for tick, live in snapshots)
            chosen[i] = tick, live
            best = value
        if best == before:
            break
    return [t for t, _ in chosen], best


def _partitions(free: int, options: list[tuple[int, ...]], count: int) -> Iterator[_Masks]:
    if count == 2:
        left = free
        while True:
            yield left, free ^ left
            if not left:
                return
            left = (left - 1) & free
    indices = [i for i in range(len(options)) if free & (1 << i)]
    for choices in product(*(options[i] for i in indices)):
        parts = [0] * count
        for i, p in zip(indices, choices, strict=True):
            parts[p] |= 1 << i
        yield tuple(parts)


def _repack(instance: Instance, roots: _Roots, options: list[tuple[int, ...]],
            live_sets: list[int], limits: dict[str, int] | None, budget: int,
            assignment: dict[str, str] | None = None) -> int:
    """Allow fresh offsets for each sampled set of simultaneously live roots.

    Every static layout gives a path in this dynamic program. Retain the
    same pool even across gaps between sampled uses of a movable root.
    """
    pools = instance.pools
    count = len(pools)
    caps = tuple(p.capacity if limits is None else limits[p.id] for p in pools)
    overflow = sum(caps) + 1
    floors = tuple(p.reserved[-1][1] if p.reserved else 0 for p in pools)
    if any(floor > cap for floor, cap in zip(floors, caps, strict=True)):
        return overflow
    forced = [0] * count
    movable = 0
    possible = [0] * count
    for i, choices in enumerate(options):
        for p in choices:
            possible[p] |= 1 << i
        if len(choices) == 1:
            forced[choices[0]] |= 1 << i
        else:
            movable |= 1 << i

    def charge(units: int) -> None:
        nonlocal budget
        budget -= units
        if budget < 0:
            raise _Cutoff

    sizes = tuple(b.size for b in roots)
    aligns = tuple(b.alignment for b in roots)
    fixed_offsets = tuple(b.fixed_offset for b in roots)
    reserved_bytes = tuple(sum(hi - lo for lo, hi in p.reserved) for p in pools)
    n_roots = len(roots)

    bit_plain: dict[int, tuple[int, int, int]] = {}
    bit_ext: dict[int, tuple[int, int, int | None, int]] = {}
    seen_p: dict[tuple[int, int], int] = {}
    seen_e: dict[tuple[int, int, int | None], int] = {}
    has_dup_plain = False
    has_dup_ext = False
    for i in range(n_roots):
        bit = 1 << i
        s, a, fx = sizes[i], aligns[i], fixed_offsets[i]
        prev_p = seen_p.get((s, a), 0)
        if prev_p:
            has_dup_plain = True
        seen_p[(s, a)] = prev_p | bit
        bit_plain[bit] = (s, a, prev_p)

        prev_e = seen_e.get((s, a, fx), 0)
        if prev_e:
            has_dup_ext = True
        seen_e[(s, a, fx)] = prev_e | bit
        bit_ext[bit] = (s, a, fx, prev_e)

    bit_size = {1 << i: sizes[i] for i in range(n_roots)}
    can_overflow = tuple(
        reserved_bytes[p] + sum(sizes[i] for i in range(n_roots) if possible[p] & (1 << i)) > caps[p]
        for p in range(count)
    )

    @cache
    def raw_sum(mask: int) -> int:
        if not mask:
            return 0
        bit = mask & -mask
        return bit_size[bit] + raw_sum(mask ^ bit)

    if has_dup_plain:
        @cache
        def plain(mask: int) -> tuple[int, int]:
            # With neither pins nor holes the exact extent is independent of
            # the pool. Return the byte sum too. Trying less aligned roots last
            # often reaches that sum without exploring the other orders.
            if not mask:
                return 0, 0
            charge(mask.bit_count())
            bit = mask & -mask
            s, a, _ = bit_plain[bit]
            remaining = mask ^ bit
            start, size = plain(remaining)
            size += s
            best = start + (-start % a) + s
            while remaining and best > size:
                bit = remaining & -remaining
                remaining ^= bit
                s, a, prev_p = bit_plain[bit]
                if mask & prev_p:
                    continue
                # Even a gapless prefix must round up before appending b.
                if size + (s - size) % a >= best:
                    continue
                start = plain(mask ^ bit)[0]
                cand = start + (-start % a) + s
                if cand < best:
                    best = cand
            return best, size
    else:
        @cache
        def plain(mask: int) -> tuple[int, int]:
            if not mask:
                return 0, 0
            charge(mask.bit_count())
            bit = mask & -mask
            s, a, _ = bit_plain[bit]
            remaining = mask ^ bit
            start, size = plain(remaining)
            size += s
            best = start + (-start % a) + s
            while remaining and best > size:
                bit = remaining & -remaining
                remaining ^= bit
                s, a, _ = bit_plain[bit]
                if size + (s - size) % a >= best:
                    continue
                start = plain(mask ^ bit)[0]
                cand = start + (-start % a) + s
                if cand < best:
                    best = cand
            return best, size

    simple = not any(floors) and all(fixed is None for fixed in fixed_offsets)

    @cache
    def extent(pool: int, mask: int) -> int:
        # Choose the last root. For that order, a shorter prefix can never
        # delay its earliest aligned, reservation-free start, even for pins.
        if not mask:
            return 0
        reserved = pools[pool].reserved
        charge(mask.bit_count() * (1 + len(reserved)))
        best = overflow
        remaining = mask
        while remaining:
            bit = remaining & -remaining
            remaining ^= bit
            s, a, fixed, prev_e = bit_ext[bit]
            if has_dup_ext and (mask & prev_e):
                continue
            start = extent(pool, mask ^ bit)
            if start + s >= best:
                continue
            if fixed is not None and fixed > start:
                start = fixed
            start += -start % a
            for lo, hi in reserved:
                if start + s <= lo:
                    break
                if start < hi:
                    start = hi + (-hi % a)
            if fixed is None or start == fixed:
                cand = start + s
                if cand < best:
                    best = cand
        return best

    # Dominance is valid only for equal continuing assignments. Sorting by
    # the first coordinate reduces two-pool dominance to one running minimum.
    def pareto(rows: list[_State]) -> list[_State]:
        if len(rows) <= 1:
            return rows
        result = []
        for row in sorted(rows):
            if count == 2:
                if result and result[-1][0][1] <= row[0][1]:
                    continue
            else:
                charge(count * len(result))
                if any(all(x <= y for x, y in zip(prev, row[0], strict=True)) for prev, _ in result):
                    continue
            result.append(row)
        return result

    future = [0] * (len(live_sets) + 1)
    for i in reversed(range(len(live_sets))):
        future[i] = future[i + 1] | (live_sets[i] & movable)
    carried = 0
    previous = {(0,) * count: [(floors, 0)]}
    try:
        for i, live in enumerate(live_sets):
            free = carried | (live & movable)
            keep = free & future[i + 1]
            if (any((live & m).bit_count() > 18 for m in possible)
                    or prod(len(o) for j, o in enumerate(options) if free & (1 << j)) > _MAX_STATES):
                raise _Cutoff
            following = defaultdict(list)
            nrows = 0
            entering = (live & movable) & ~carried
            entering_rows = [
                (part, tuple(x & keep for x in part),
                 sum(x << (p * n_roots) for p, x in enumerate(part)) if assignment is not None else 0)
                for part in _partitions(entering, options, count)
            ]
            live_forced = [forced[p] & live for p in range(count)]
            for prev_key, prior in previous.items():
                prev_live = tuple(x & live for x in prev_key)
                prev_keep = tuple(x & keep for x in prev_key)
                prev_bits = (sum(x << (p * n_roots) for p, x in enumerate(prev_key))
                             if assignment is not None else 0)
                for enter_part, e_keep, e_bits in entering_rows:
                    charge(count)
                    needs_list: list[int] = []
                    for p in range(count):
                        pool_mask = live_forced[p] | prev_live[p] | enter_part[p]
                        if can_overflow[p] and pool_mask and raw_sum(pool_mask) + reserved_bytes[p] > caps[p]:
                            break
                        h = plain(pool_mask)[0] if simple else extent(p, pool_mask)
                        if h > caps[p]:
                            break
                        needs_list.append(h)
                    else:
                        needs = tuple(needs_list)
                        nrows += len(prior)
                        if nrows > _MAX_STATES:
                            raise _Cutoff
                        charge(count * len(prior))
                        dest = following[(prev_keep[0] | e_keep[0], prev_keep[1] | e_keep[1])
                                         if count == 2 else tuple(map(or_, prev_keep, e_keep))]
                        bits = prev_bits | e_bits
                        for heights, choices in prior:
                            dest.append((tuple(map(max, heights, needs)), choices | bits))
            if not following:
                return overflow
            previous = {key: pareto(rows) for key, rows in following.items()}
            carried = keep
        heights, chosen = min(previous[(0,) * count], key=lambda row: sum(row[0]))
        if assignment is not None:
            for p, pool in enumerate(pools):
                mask = forced[p] | (chosen >> (p * n_roots))
                for i, root in enumerate(roots):
                    if mask & (1 << i):
                        assignment[root.id] = pool.id
        return sum(heights)
    finally:
        raw_sum.cache_clear()
        plain.cache_clear()
        extent.cache_clear()


def lower_bound(instance: Instance, *, limits: dict[str, int] | None = None, minimum: int = 0,
                target: int | None = None, work_budget: int = DEFAULT_BUDGET,
                assignment: dict[str, str] | None = None) -> dict | None:
    """Return a witness improving minimum and optionally suggest pools to search."""
    if work_budget <= 0 or len(instance.pools) < 2:
        return None
    problem = _prepare(instance)
    if problem is None:
        return None
    roots, options = problem
    snapshots = _snapshots(roots)
    budget = min(work_budget, DEFAULT_BUDGET)
    if len(snapshots) > _MAX_TICKS or len(snapshots) * len(roots) > budget:
        return None
    ticks, value = _ticks(roots, options, snapshots, len(instance.pools), budget)
    value += sum(hi - lo for p in instance.pools for lo, hi in p.reserved)
    witness = {"method": TICKS, "ticks": ticks, "lower_bound": value} if value > minimum else None
    if target is not None and value >= target:
        return witness
    try:
        bound = _repack(instance, roots, options, [m for _, m in snapshots], limits, budget, assignment)
    except _Cutoff:
        return witness
    if bound > max(minimum, value):
        return {"method": DP, "ticks": [t for t, _ in snapshots], "lower_bound": bound}
    return witness


def verify_bound(instance: Instance, witness: object, *, limits: dict[str, int] | None = None) -> int | None:
    """Check the supplied ticks directly without repeating tick discovery."""
    if (type(witness) is not dict or witness.keys() != {"method", "ticks", "lower_bound"}
            or type(witness["method"]) is not str or witness["method"] not in (TICKS, DP)
            or type(witness["lower_bound"]) is not int):
        return None
    ticks = witness["ticks"]
    if (type(ticks) is not list or not 1 <= len(ticks) <= _MAX_TICKS
            or any(type(t) is not int or not 0 <= t <= MAX_INTEGER for t in ticks)):
        return None
    problem = _prepare(instance)
    if problem is None:
        return None
    roots, options = problem

    def live(b: Buffer, t: int) -> bool:
        return any(start <= t < end for start, end in b.intervals)

    if witness["method"] == TICKS:
        if len(ticks) != len(instance.pools):
            return None
        value = sum(hi - lo for p in instance.pools for lo, hi in p.reserved)
        for b, allowed in zip(roots, options, strict=True):
            if all(live(b, ticks[p]) for p in allowed):
                value += b.size
    else:
        if ticks != sorted(set(ticks)):
            return None
        masks = [sum(1 << i for i, b in enumerate(roots) if live(b, t)) for t in ticks]
        try:
            value = _repack(instance, roots, options, masks, limits, DEFAULT_BUDGET)
        except _Cutoff:
            return None
    return value if witness["lower_bound"] == value else None
