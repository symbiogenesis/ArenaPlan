# SPDX-License-Identifier: Apache-2.0
"""Untrusted gap placement and bounded optimization on validated instances.

Only search uses this domain reduction. Independent replay enumerates the
original buffers (including views) and checks the original constraints.
"""

from bisect import insort
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import combinations
from math import gcd

from . import _contour, _decisions
from .core import (
    MAX_INTEGER,
    Buffer,
    Instance,
    Placement,
    Pool,
    _check_placement,
    _extents,
    _needs_packing,
)
lazy from . import _clique, _large_intervals, _packing, _pool_bounds

INTERVAL_LIMIT = 512
type _Subset = Callable[[list[Buffer], Pool], int]

type _Location = tuple[str, int]
type _Edges = set[tuple[str, str]]
type _Obstacles = dict[str, list[tuple[str, int, int]]]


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
            cursor = _decisions.Grid(domain.start, right, domain.step)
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
        if _decisions.Released(b, c):
            i += 1
        elif _decisions.Released(d, a):
            j += 1
        else:
            return True
    return False


def _blocked(family: _Family, other: _Family, base: int, edges: _Edges) -> Iterator[tuple[int, int]]:
    for left in family.members:
        for right in other.members:
            if _conflict(left, right, edges):
                # Translate forbidden starts of each view to its root.
                relative = base + right.alias_offset - left.alias_offset
                yield relative - left.size + 1, relative + right.size


def _obstacles(families: dict[str, _Family], edges: _Edges) -> _Obstacles:
    """Cache relative blocking spans between distinct families for translation."""
    return {k: [(other, lo, hi) for other, g in families.items() if other != k
                for lo, hi in _blocked(f, g, 0, edges)] for k, f in families.items()}


def _offsets(family: _Family, pool: Pool, placed: dict[str, _Location],
             families: dict[str, _Family], edges: _Edges, obstacles: _Obstacles | None = None) -> Iterator[int]:
    blocked = _reserved(pool, family.root.size)
    if obstacles is not None:
        for name, left, right in obstacles[family.root.id]:
            if (location := placed.get(name)) and location[0] == pool.id:
                blocked.append((left + location[1], right + location[1]))
    else:
        for name, (other_pool, base) in placed.items():
            if other_pool == pool.id:
                blocked.extend(_blocked(family, families[name], base, edges))
    return _gaps(family.domains[pool.id], blocked)


def _placement(instance: Instance, placed: dict[str, _Location]) -> Placement:
    result = []
    for b in instance.buffers:
        pool, base = placed[b.alias_of or b.id]
        result.append({"id": b.id, "pool": pool, "offset": base + b.alias_offset})
    return result


def _priority(family: _Family) -> tuple[bool, int]:
    return (all(b.fixed_offset is None for b in family.members), len(family.domains))


def _simple_intervals(instance: Instance) -> bool:
    return (len(instance.pools) == 1 and not instance.pools[0].reserved and not instance.conflicts
            and all(b.alias_of is None and b.fixed_offset is None and b.size > 0 and len(b.intervals) == 1
                    for b in instance.buffers))


def _interval_greedy(instance: Instance, limit: int, advance: Callable[..., int] = _decisions.Advance,
                     fits: Callable[..., bool] = _decisions.Fits) -> Placement | None:
    """Keep spans sorted once. A large enough gap ends the scan even across disjoint lifetimes."""
    pool = instance.pools[0].id
    placed: list[tuple[int, int, int, int]] = []
    offsets = {}
    for b in sorted(instance.buffers, key=lambda b: b.size, reverse=True):
        start, end = b.intervals[0]
        base = 0
        size, step = b.size, b.alignment
        for left, right, t, u in placed:
            if _decisions.Gap(base, size, left):
                break
            base = advance(base, size, step, start, end, left, right, t, u)
        if not fits(base, size, step, limit):
            return None
        insort(placed, (base, base + size, start, end))
        offsets[b.id] = base
    return [{"id": b.id, "pool": pool, "offset": offsets[b.id]} for b in instance.buffers]


def _intervals(instance: Instance, limit: int, advance: Callable[..., int] = _decisions.Advance,
               fits: Callable[..., bool] = _decisions.Fits) -> Placement | None:
    if len(instance.buffers) > INTERVAL_LIMIT:
        return _large_intervals.greedy(instance, limit, advance, fits)
    return _interval_greedy(instance, limit, advance, fits)


def greedy(instance: Instance, limits: dict[str, int]) -> Placement | None:
    """Propose one complete layout without scanning offsets. Caller checks it."""
    if _simple_intervals(instance):
        return _intervals(instance, limits[instance.pools[0].id])
    pools = {p.id: p for p in instance.pools}
    if any(p.reserved and p.reserved[-1][1] > limits[p.id] for p in instance.pools):
        return None
    families = _families(instance, pools, limits)
    placed: dict[str, _Location] = {}
    order = sorted(families, key=lambda k: (_priority(families[k]), -families[k].root.size))
    _fill(order, placed, families, pools, set(instance.conflicts))
    return _placement(instance, placed) if len(placed) == len(families) else None


def _fill(order: Iterable[str], placed: dict[str, _Location], families: dict[str, _Family],
          pools: dict[str, Pool], edges: _Edges, *, preferred: dict[str, str] | None = None,
          obstacles: _Obstacles | None = None) -> dict[str, int]:
    """Fill aligned gaps around retained families. Stop at the first failure."""
    heights = {p.id: p.reserved[-1][1] if p.reserved else 0 for p in pools.values()}
    for name, (pool, base) in placed.items():
        size = families[name].root.size
        if size:
            heights[pool] = max(heights[pool], base + size)
    for name in order:
        family = families[name]
        choices = []
        size = family.root.size
        for pool in family.domains:
            offset = next(_offsets(family, pools[pool], placed, families, edges, obstacles), None)
            if offset is not None:
                growth = _decisions.Growth(offset, size, heights[pool])
                choices.append((preferred is not None and preferred.get(name, pool) != pool, growth, pool, offset))
        if not choices:
            break
        _, growth, pool, offset = min(choices)
        placed[family.root.id] = pool, offset
        heights[pool] += growth
    return heights


def _load(roots: list[Buffer] | tuple[Buffer, ...], edges: _Edges, pool: Pool | None = None,
          subset: _Subset | None = None) -> int:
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
    clique: list[Buffer] = []
    lower = peak
    if peak < sum(b.size for b in roots) and (edges or any(len(b.intervals) != 1 for b in roots)):
        for root in sorted(roots, key=lambda b: -b.size):
            if all(_conflict(root, other, edges) for other in clique):
                clique.append(root)
        lower = max(peak, sum(b.size for b in clique))
        ids = set(_clique.improve(roots, edges, lower))
        stronger = [b for b in roots if b.id in ids]
        if stronger and all(_conflict(a, b, edges) for a, b in combinations(stronger, 2)):
            lower = max(lower, sum(b.size for b in stronger))
            clique = stronger
    if pool is not None:
        lower += sum(b - a for a, b in pool.reserved)
        if not _needs_packing(roots, pool):
            return lower

        witness = _packing.discover(roots, pool, lower, clique=clique, subset=subset)
        if witness is not None:
            lower = witness[0]
    return lower


def _bounds(families: dict[str, _Family], pools: dict[str, Pool],
            edges: _Edges, subset: _Subset | None = None) -> tuple[dict[str, int], int]:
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
        heights[pool] = max(heights[pool], _load(roots, edges, pools[pool], subset))
        reserved += size
    total = sum(heights.values())
    if len(pools) > 1:
        total = max(total, reserved + _load([f.root for f in families.values()], edges))
    return heights, total


def _degrees(families: dict[str, _Family], edges: _Edges) -> dict[str, int]:
    degree = dict.fromkeys(families, 0)
    for left, right in combinations(families.values(), 2):
        if any(_conflict(a, b, edges) for a in left.members for b in right.members):
            degree[left.root.id] += 1
            degree[right.root.id] += 1
    return degree


def _order(families: dict[str, _Family], degree: dict[str, int]) -> list[_Family]:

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
    producer: str = "exact"
    strategies: list[dict] = field(default_factory=list)
    lower_bound: int | None = None

    @property
    def from_contour(self) -> bool:
        return self.producer == "contour"


def exact(instance: Instance, limits: dict[str, int], incumbent: Placement | None,
          budget: int, *, stop_at_bound: bool = False,
          tie_limits: dict[str, int] | None = None, subset: _Subset | None = None,
          finite: Callable | None = None) -> SearchResult:
    """Depth-first branch and bound. Exhaustion is diagnostic, never a certificate.

    Automatic mode also tries interval packing at the lower bound. It may
    stop at that cost without resolving lexicographic ties. In total-only
    mode tie_limits protects the baseline when the total is unchanged.
    """
    pools = {p.id: p for p in instance.pools}
    edges = set(instance.conflicts)
    # Families are in first appearance order. A view adds the same constant to
    # both offsets, hence the root coordinates alone preserve lexicographic ties.
    first = {}
    if stop_at_bound and instance.buffers and _simple_intervals(instance):
        # Every root can start at zero. The live peak dominates each size,
        # so only a search past the contour needs actual aligned domains.
        pool = instance.pools[0].id
        minimum = _load(instance.buffers, edges, instance.pools[0], subset)
        if minimum > limits[pool]:
            return SearchResult(incumbent, 0, True)
        heights = {pool: minimum}
        first = dict.fromkeys((b.id for b in instance.buffers), (pool, 0))
        families = None
    else:
        families = _families(instance, pools, limits)
        if any(not f.domains for f in families.values()):
            return SearchResult(incumbent, 0, True)
        heights, minimum = _bounds(families, pools, edges, subset)
        if minimum > sum(limits.values()) or any(h > limits[p] for p, h in heights.items()):
            return SearchResult(incumbent, 0, True)
        if not families:
            if incumbent is not None or not budget:
                return SearchResult(incumbent, 0, incumbent is not None)
            return SearchResult([] if not _check_placement(instance, []) else None, 1, True)
        for name, family in families.items():
            pool, domain = next(iter(family.domains.items()))
            first[name] = pool, domain.start
    best = None
    if incumbent is not None:
        by_id = {r["id"]: (r["pool"], r["offset"]) for r in incumbent}
        best = (sum(_extents(instance, incumbent).values()), tuple(by_id[k] for k in first))
        if best == (minimum, tuple(first.values())):
            return SearchResult(incumbent, 0, True)
        if stop_at_bound and best[0] == minimum:
            return SearchResult(incumbent, 0, False, at_bound=True)
    if not budget:
        return SearchResult(incumbent, 0, False)

    assignment: dict[str, str] = {}
    if stop_at_bound and len(pools) > 1:
        bound = _pool_bounds.lower_bound(
            instance, limits=limits, minimum=minimum, assignment=assignment,
            target=best[0] if best else sum(limits.values()) + 1,
            work_budget=min(_pool_bounds.DEFAULT_BUDGET, budget * 1024))
        if bound is not None:
            minimum = bound["lower_bound"]
            if minimum > sum(limits.values()):
                return SearchResult(incumbent, 0, True, lower_bound=minimum)
            if best and best[0] == minimum:
                return SearchResult(incumbent, 0, False, at_bound=True, lower_bound=minimum)
    tie_total = sum(tie_limits.values()) if tie_limits is not None else None
    result = SearchResult(incumbent, 0, False, lower_bound=minimum if stop_at_bound else None)

    def consider(strategy: str, candidate: Placement | None, used: int) -> None:
        nonlocal best
        result.work += used
        record = {"candidate": strategy, "work": used, "status": "no proposal"}
        result.strategies.append(record)
        if candidate is None:
            return
        record["status"] = "rejected"
        if _check_placement(instance, candidate):
            return
        extents = _extents(instance, candidate)
        total = sum(extents.values())
        if any(h > limits[p] for p, h in extents.items()):
            return
        if (tie_limits is not None and total >= tie_total
                and any(h > tie_limits[p] for p, h in extents.items())):
            return
        record.update(status="checked feasible", pool_heights=extents)
        locations = {r["id"]: (r["pool"], r["offset"]) for r in candidate}
        key = total, tuple(locations[k] for k in first)
        if best is None or key < best:
            result.placement, best, result.producer = candidate, key, strategy
            result.at_bound = total == minimum

    if stop_at_bound:
        candidate, contour_work = _contour.propose(instance, minimum, budget)
        if contour_work:
            result.contour_work = contour_work
            consider("contour", candidate, contour_work)
            if result.at_bound or result.work >= budget:
                return result
        if families is None and len(instance.buffers) > 256:
            ceiling = min(limits[instance.pools[0].id], best[0] - 1) if best else limits[instance.pools[0].id]
            candidate, used = _large_intervals.propose(instance, minimum, ceiling, budget - result.work)
            if used:
                consider("large-intervals", candidate, used)
            # The general graph and repeated full repacks below are quadratic.
            # A bounded interval pass never claims exhaustion of the model.
            if (result.at_bound or result.work >= budget or len(instance.buffers) > INTERVAL_LIMIT
                    or (used and not contour_work and best is not None)):
                return result

    placed: dict[str, _Location] = {}
    if families is None:
        families = _families(instance, pools, limits)
    degree = _degrees(families, edges)
    # Preserve short exact searches. Bound both the fraction spent on
    # repairs and the number of quadratic repacks on large problems.
    obstacles: _Obstacles | None = None
    available = budget - result.work
    if stop_at_bound and available >= 4 and len(families) > 1:
        from . import _portfolio

        n = len(instance.buffers)
        allowance = min(available // 2, _portfolio.ORDER_COUNT + min(512, 16384 // n))
        if 6 <= n <= 128 and available >= 4 * n and result.placement is not None:
            allowance = min(available - max(n, available // 8), 131072 // n)
        if n <= 128 and allowance >= 24:
            obstacles = _obstacles(families, edges)
        for strategy, proposal, used in _portfolio.propose(
                instance, families, pools, edges, degree, result.placement, minimum, allowance, tie_limits,
                assignment=assignment, limits=limits, obstacles=obstacles):
            consider(strategy, proposal, used)
            if result.at_bound:
                return result

    remaining = budget - result.work
    if stop_at_bound and result.placement is None and len(families) >= 6 and remaining >= 12:
        from . import _finite

        proposal, used = (finite or _finite.propose)(instance, limits, families, pools, edges, remaining // 2)
        if used:
            consider("finite-domains", proposal, used)
            if result.at_bound:
                return result

    if obstacles is None and len(instance.buffers) <= 128 and budget - result.work >= len(families):
        obstacles = _obstacles(families, edges)

    def choices(family: _Family) -> Iterator[_Location]:
        total = sum(heights.values())
        size = family.root.size
        for pool in family.domains:
            for offset in _offsets(family, pools[pool], placed, families, edges, obstacles):
                growth = _decisions.Growth(offset, size, heights[pool])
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
    order = list(families.values()) if best and best[0] == minimum else _order(families, degree)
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
        if result.work >= budget:
            return result
        result.work += 1
        pool, offset = choice
        placed[root.id] = choice
        previous.append(heights[pool])
        if root.size:
            heights[pool] = max(heights[pool], offset + root.size)
        if len(stack) < len(order):
            stack.append(choices(order[len(stack)]))
            continue
        candidate = _placement(instance, placed)
        if not _check_placement(instance, candidate):
            result.placement = candidate
            result.producer = "exact"
            best = (sum(heights.values()), tuple(placed[k] for k in families))
            if stop_at_bound and best[0] == minimum:
                result.at_bound = True
                return result
    result.complete = True
    return result
