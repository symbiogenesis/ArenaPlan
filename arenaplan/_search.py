# SPDX-License-Identifier: Apache-2.0
"""Untrusted gap placement and bounded optimization on validated instances.

Only search uses this domain reduction. Independent replay enumerates the
original buffers (including views) and checks the original constraints.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from math import gcd

from .core import (
    MAX_INTEGER,
    Buffer,
    Instance,
    Placement,
    Pool,
    check_placement,
    pool_heights,
)

type _Location = tuple[str, int]
type _Edges = set[tuple[str, str]]


@dataclass
class _Family:
    root: Buffer
    members: list[Buffer]
    domains: dict[str, range]


def _alignment(members: list[Buffer]) -> tuple[int, int] | None:
    """Intersect base ≡ -view_offset (mod alignment) for each family member."""
    start, step = 0, 1
    for member in members:
        modulus = member.alignment
        delta = -member.alias_offset - start
        if delta % modulus == 0 and step % modulus == 0:
            continue
        if step > MAX_INTEGER:
            # Only start can be in range. Avoid an unbounded product of moduli.
            if delta % modulus:
                return None
            continue
        common = gcd(step, modulus)
        if delta % common:
            return None
        factor = modulus // common
        # Solve step * k ≡ delta, dividing out any common factor first.
        start += step * ((delta // common * pow(step // common, -1, factor)) % factor)
        step *= factor
    return start, step


def _gaps(domain: range, blocked: list[tuple[int, int]]) -> Iterator[int]:
    """Yield aligned starts outside a union of forbidden integer start ranges."""
    cursor = domain.start
    for left, right in sorted(blocked):
        if cursor >= domain.stop:
            return
        if cursor < left:
            yield from range(cursor, min(left, domain.stop), domain.step)
        if cursor < right:
            cursor = right + (domain.start - right) % domain.step
    yield from range(cursor, domain.stop, domain.step)


def _reserved(pool: Pool, size: int) -> list[tuple[int, int]]:
    return [(left - size + 1, right) for left, right in pool.reserved] if size else []


def _domains(root: Buffer, members: list[Buffer], pools: dict[str, Pool],
             limits: dict[str, int]) -> dict[str, range]:
    allowed = set(root.allowed_pools)
    fixed = set()
    for member in members:
        allowed.intersection_update(member.allowed_pools)
        if member.fixed_pool is not None:
            allowed.intersection_update([member.fixed_pool])
        if member.fixed_offset is not None:
            fixed.add(member.fixed_offset - member.alias_offset)
    aligned = _alignment(members)
    if aligned is None or len(fixed) > 1:
        return {}
    start, step = aligned
    if fixed:
        offset = fixed.pop()
        if offset < start or (offset - start) % step:
            return {}
        start = offset
        step = MAX_INTEGER + 1
    domains = {}
    for name in sorted(allowed):
        # Every view fits inside the root. An empty family still has an address.
        end = (limits[name] if root.size else pools[name].capacity) - root.size + 1
        domain = range(start, end, step)
        first = next(_gaps(domain, _reserved(pools[name], root.size)), None)
        if first is not None:
            domains[name] = range(first, end, step)
    return domains


def _families(instance: Instance, pools: dict[str, Pool], limits: dict[str, int]) -> dict[str, _Family]:
    roots = {b.id: b for b in instance.buffers if b.alias_of is None}
    groups: dict[str, list[Buffer]] = {}
    for b in instance.buffers:
        groups.setdefault(b.alias_of or b.id, []).append(b)
    return {name: _Family(roots[name], members, _domains(roots[name], members, pools, limits))
            for name, members in groups.items()}


def _conflict(left: Buffer, right: Buffer, edges: _Edges) -> bool:
    if not left.size or not right.size:
        return False
    if (left.id, right.id) in edges or (right.id, left.id) in edges:
        return True
    i = j = 0
    while i < len(left.intervals) and j < len(right.intervals):
        a, b = left.intervals[i]
        c, d = right.intervals[j]
        if b <= c:
            i += 1
        elif d <= a:
            j += 1
        else:
            return True
    return False


def _offsets(family: _Family, pool: Pool, placed: dict[str, _Location],
             families: dict[str, _Family], edges: _Edges) -> Iterator[int]:
    blocked = _reserved(pool, family.root.size)
    for name, (other_pool, base) in placed.items():
        if other_pool != pool.id:
            continue
        for left in family.members:
            for right in families[name].members:
                if _conflict(left, right, edges):
                    # Left's view must avoid right's view. Translate the forbidden
                    # starts back to the left root, preserving both exact endpoints.
                    relative = base + right.alias_offset - left.alias_offset
                    blocked.append((relative - left.size + 1, relative + right.size))
    return _gaps(family.domains[pool.id], blocked)


def _placement(instance: Instance, placed: dict[str, _Location]) -> Placement:
    result = []
    for b in instance.buffers:
        pool, base = placed[b.alias_of or b.id]
        result.append({"id": b.id, "pool": pool, "offset": base + b.alias_offset})
    return result


def _priority(family: _Family) -> tuple[bool, int]:
    return (all(b.fixed_offset is None for b in family.members), len(family.domains))


def greedy(instance: Instance, limits: dict[str, int]) -> Placement | None:
    """Propose one complete layout without scanning offsets. Caller checks it."""
    pools = {p.id: p for p in instance.pools}
    heights = {p.id: max((end for _, end in p.reserved), default=0) for p in instance.pools}
    if any(h > limits[p] for p, h in heights.items()):
        return None
    families = _families(instance, pools, limits)
    placed: dict[str, _Location] = {}
    edges = set(instance.conflicts)
    for family in sorted(families.values(), key=lambda f: (_priority(f), -f.root.size)):
        choices = []
        size = family.root.size
        for pool in family.domains:
            offset = next(_offsets(family, pools[pool], placed, families, edges), None)
            if offset is not None:
                growth = max(0, offset + size - heights[pool]) if size else 0
                choices.append((growth, pool, offset))
        if not choices:
            return None
        growth, pool, offset = min(choices)
        placed[family.root.id] = pool, offset
        heights[pool] += growth
    return _placement(instance, placed)


def _load(roots: list[Buffer], edges: _Edges) -> int:
    """Both a simultaneous peak and any pairwise conflict clique require disjoint bytes."""
    events: dict[int, int] = {}
    for root in roots:
        for start, end in root.intervals:
            events[start] = events.get(start, 0) + root.size
            events[end] = events.get(end, 0) - root.size
    live = peak = 0
    for tick in sorted(events):
        live += events[tick]
        peak = max(peak, live)
    if peak == sum(b.size for b in roots) or (not edges and all(len(b.intervals) == 1 for b in roots)):
        return peak
    clique: list[Buffer] = []
    for root in sorted(roots, key=lambda b: -b.size):
        if all(_conflict(root, other, edges) for other in clique):
            clique.append(root)
    from ._clique import improve

    lower = max(peak, sum(b.size for b in clique))
    ids = set(improve(roots, edges, lower))
    stronger = [b for b in roots if b.id in ids]
    if stronger and all(_conflict(a, b, edges) for a, b in combinations(stronger, 2)):
        lower = max(lower, sum(b.size for b in stronger))
    return lower


def _bounds(families: dict[str, _Family], pools: dict[str, Pool],
            edges: _Edges) -> tuple[dict[str, int], int]:
    forced: dict[str, list[Buffer]] = {pool: [] for pool in pools}
    heights = {p.id: max((end for _, end in p.reserved), default=0) for p in pools.values()}
    for family in families.values():
        if len(family.domains) == 1 and family.root.size:
            pool, domain = next(iter(family.domains.items()))
            forced[pool].append(family.root)
            heights[pool] = max(heights[pool], domain.start + family.root.size)
    reserved = 0
    for pool, roots in forced.items():
        size = sum(b - a for a, b in pools[pool].reserved)
        heights[pool] = max(heights[pool], size + _load(roots, edges))
        reserved += size
    total = sum(heights.values())
    if len(pools) > 1:
        total = max(total, reserved + _load([f.root for f in families.values()], edges))
    return heights, total


def _order(families: dict[str, _Family], edges: _Edges) -> list[_Family]:
    degree = dict.fromkeys(families, 0)
    for left, right in combinations(families.values(), 2):
        if any(_conflict(a, b, edges) for a in left.members for b in right.members):
            degree[left.root.id] += 1
            degree[right.root.id] += 1

    def starts(family: _Family) -> int:
        # Upper bound before exclusions. len(range(...)) can overflow for
        # a zero-byte object at a pool's signed-64 capacity endpoint.
        return sum(1 + (d.stop - 1 - d.start) // d.step for d in family.domains.values())

    # Large alignment differences can make trying the largest object first
    # require millions of offsets before its first legal neighbor fits.
    mixed = len({d.step for f in families.values() for d in f.domains.values()}) > 1
    return sorted(families.values(), key=lambda f: (
        _priority(f), starts(f) if mixed else 0, -degree[f.root.id], -f.root.size))


@dataclass
class SearchResult:
    placement: Placement | None
    work: int
    complete: bool
    at_bound: bool = False
    contour_work: int = 0
    from_contour: bool = False


def exact(instance: Instance, limits: dict[str, int], incumbent: Placement | None,
          budget: int, *, stop_at_bound: bool = False,
          tie_limits: dict[str, int] | None = None) -> SearchResult:
    """Depth-first branch and bound. Exhaustion is diagnostic, never a certificate.

    Automatic mode also tries interval packing at the lower bound. It may
    stop at that cost without resolving lexicographic ties. In total-only
    mode tie_limits protects the baseline when the total is unchanged.
    """
    pools = {p.id: p for p in instance.pools}
    families = _families(instance, pools, limits)
    edges = set(instance.conflicts)
    if any(not f.domains for f in families.values()):
        return SearchResult(incumbent, 0, True)
    heights, minimum = _bounds(families, pools, edges)
    if minimum > sum(limits.values()) or any(h > limits[p] for p, h in heights.items()):
        return SearchResult(incumbent, 0, True)
    if not families:
        if incumbent is not None or not budget:
            return SearchResult(incumbent, 0, incumbent is not None)
        return SearchResult([] if not check_placement(instance, []) else None, 1, True)

    placed: dict[str, _Location] = {}
    # Families are in first appearance order. A view adds the same constant to
    # both offsets, hence the root coordinates alone preserve lexicographic ties.
    first = {}
    for name, family in families.items():
        pool, domain = next(iter(family.domains.items()))
        first[name] = pool, domain.start
    best = None
    if incumbent is not None:
        by_id = {r["id"]: (r["pool"], r["offset"]) for r in incumbent}
        best = (sum(pool_heights(instance, incumbent).values()), tuple(by_id[k] for k in families))
        if best == (minimum, tuple(first.values())):
            return SearchResult(incumbent, 0, True)
        if stop_at_bound and best[0] == minimum:
            return SearchResult(incumbent, 0, False, at_bound=True)
    if not budget:
        return SearchResult(incumbent, 0, False)

    contour_work = 0
    from_contour = False
    if stop_at_bound:
        from ._contour import propose

        candidate, contour_work = propose(instance, minimum, budget)
        if candidate is not None and not check_placement(instance, candidate):
            extents = pool_heights(instance, candidate)
            key = (sum(extents.values()), tuple((r["pool"], r["offset"]) for r in candidate))
            if all(h <= limits[p] for p, h in extents.items()) and (best is None or key < best):
                incumbent, best, from_contour = candidate, key, True
                if best[0] == minimum:
                    return SearchResult(candidate, contour_work, False, at_bound=True,
                                        contour_work=contour_work, from_contour=True)
        if contour_work == budget:
            return SearchResult(incumbent, contour_work, False, contour_work=contour_work,
                                from_contour=from_contour)

    tie_total = sum(tie_limits.values()) if tie_limits is not None else None

    def choices(family: _Family) -> Iterator[_Location]:
        total = sum(heights.values())
        size = family.root.size
        for pool in family.domains:
            for offset in _offsets(family, pools[pool], placed, families, edges):
                growth = max(0, offset + size - heights[pool]) if size else 0
                lower = max(minimum, total + growth)
                # Within this pool later offsets cannot improve either bound.
                if best is not None:
                    if lower > best[0]:
                        break
                    if lower == best[0]:
                        # A pool can grow only if the total strictly drops.
                        # An inadmissible tie could displace a valid one
                        # before the caller gets to check the winner.
                        if (tie_limits is not None and lower == tie_total
                                and (heights[pool] + growth > tie_limits[pool]
                                     or any(h > tie_limits[p] for p, h in heights.items()))):
                            break
                        key = tuple((pool, offset) if name == family.root.id else placed.get(name, first[name])
                                    for name in families)
                        if key >= best[1]:
                            break
                yield pool, offset

    # If the primary objective is already tight, decide ties in input order.
    order = list(families.values()) if best and best[0] == minimum else _order(families, edges)
    work = contour_work
    stack = [choices(order[0])]
    previous: list[int] = []
    while stack:
        root = order[len(stack) - 1].root
        if root.id in placed:
            pool, _ = placed.pop(root.id)
            heights[pool] = previous.pop()
        choice = next(stack[-1], None)
        if choice is None:
            stack.pop()
            continue
        if work >= budget:
            return SearchResult(incumbent, work, False, contour_work=contour_work,
                                from_contour=from_contour)
        work += 1
        pool, offset = choice
        placed[root.id] = choice
        previous.append(heights[pool])
        if root.size:
            heights[pool] = max(heights[pool], offset + root.size)
        if len(stack) < len(order):
            stack.append(choices(order[len(stack)]))
            continue
        candidate = _placement(instance, placed)
        if not check_placement(instance, candidate):
            incumbent = candidate
            from_contour = False
            best = (sum(heights.values()), tuple(placed[k] for k in families))
            if stop_at_bound and best[0] == minimum:
                return SearchResult(incumbent, work, False, at_bound=True, contour_work=contour_work)
    return SearchResult(incumbent, work, True, contour_work=contour_work, from_contour=from_contour)
