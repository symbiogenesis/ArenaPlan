# SPDX-License-Identifier: Apache-2.0
"""Bounded proposals for a large single pool, including mixed alignments."""

from bisect import bisect_left, insort
from heapq import heappop, heappush

from . import _decisions
from .core import Instance, Placement

_MAX_BUFFERS = 16384
_MAX_EDGES = 200000
_EDGE_VISITS = 800000

type _Job = tuple[int, int, int, int]  # Start, exclusive end, size, alignment.
type _Attempt = tuple[list[int] | None, int]


def _neighbors(jobs: list[_Job]) -> tuple[list[list[int]], list[int], int] | None:
    """Build only a sparse graph. Each entering job sees the earlier live jobs."""
    events = [(t, enter, i) for i, (start, end, _, _) in enumerate(jobs)
              for t, enter in ((start, True), (end, False))]
    events.sort()
    active = edges = 0
    for _, enter, _ in events:
        if enter:
            edges += active
            if edges > _MAX_EDGES:
                return None
            active += 1
        else:
            active -= 1
    adjacent = [[] for _ in jobs]
    pressure = [0] * len(jobs)
    live: set[int] = set()
    demand = 0
    for _, enter, i in events:
        if not enter:
            live.remove(i)
            demand -= jobs[i][2]
            continue
        demand += jobs[i][2]
        pressure[i] = demand
        for j in live:
            adjacent[i].append(j)
            adjacent[j].append(i)
            if pressure[j] < demand:
                pressure[j] = demand
        live.add(i)
    return adjacent, pressure, edges


def _fill(jobs: list[_Job], order: list[int], adjacent: list[list[int]],
          limit: int, best_fit: bool, advance=None, fits=None) -> _Attempt:
    """Place around already assigned neighbors, merging overlapping blockers."""
    occupied: list[tuple[int, int] | None] = [None] * len(jobs)
    offsets = [0] * len(jobs)
    for work, i in enumerate(order, 1):
        _, _, size, align = jobs[i]
        spans = sorted(span for j in adjacent[i] if (span := occupied[j]) is not None)
        base = 0
        choice = None
        for lo, hi in spans:
            if _decisions.Gap(base, size, lo):
                if not best_fit:
                    break
                # Prefer the smallest remaining aligned gap, then low addresses.
                slack = lo - base - size
                if choice is None or slack < choice[0]:
                    choice = slack, base
                    if not slack:
                        break
            # Neighbors already overlap in time. A best-fit pass also
            # advances past a usable gap to inspect later, tighter ones.
            if best_fit or advance is None:
                if base < hi:
                    base = _decisions.Grid(0, hi, align)
            else:
                base = advance(base, size, align, 0, 1, lo, hi, 0, 1)
        if choice is not None:
            base = choice[1]
        accepted = fits(base, size, align, limit) if fits is not None else base + size <= limit
        if not accepted:
            return None, work
        occupied[i] = base, base + size
        offsets[i] = base
    return offsets, len(jobs)


def _sweep(jobs: list[_Job], limit: int, reverse: bool, fits=None) -> _Attempt:
    """Schedule by time, using coalesced address gaps instead of overlap edges."""
    # Use the same half-open sweep on reflected lifetimes in the reverse pass.
    events = sorted(((-end if reverse else start), -align, -size, i)
                    for i, (start, end, size, align) in enumerate(jobs))
    offsets = [0] * len(jobs)
    active: list[tuple[int, int, int]] = []
    gaps: list[tuple[int, int]] = []
    left: dict[int, int] = {}
    right: dict[int, int] = {}

    def add(lo: int, hi: int) -> None:
        if lo < hi:
            # The one-pass greedy entry point also handles unbounded input
            # counts. Cap list shifts there. Forgetting a tiny free span may
            # lose a fit but can never authorize reuse of occupied bytes.
            if len(gaps) >= _MAX_BUFFERS:
                length, first = gaps[0]
                if hi - lo <= length:
                    return
                remove(first, first + length)
            insort(gaps, (hi - lo, lo))
            left[lo] = hi
            right[hi] = lo

    def remove(lo: int, hi: int) -> None:
        gaps.pop(bisect_left(gaps, (hi - lo, lo)))
        del left[lo], right[hi]

    add(0, limit)
    for work, (tick, _, _, i) in enumerate(events, 1):
        while active and active[0][0] <= tick:
            _, lo, hi = heappop(active)
            if lo in right:
                prev = right[lo]
                remove(prev, lo)
                lo = prev
            if hi in left:
                after = left[hi]
                remove(hi, after)
                hi = after
            add(lo, hi)
        start, end, size, align = jobs[i]
        pos = bisect_left(gaps, (size, 0))
        # Probe a few tight holes, then jump to one large enough to absorb
        # any alignment padding. Missing a tighter fit is a heuristic failure.
        for length, lo in gaps[pos:pos + 8]:
            base = _decisions.Grid(0, lo, align)
            if (fits(base, size, align, lo + length) if fits is not None else base + size <= lo + length):
                break
        else:
            pos = bisect_left(gaps, (_decisions.GuaranteedWidth(size, align), 0))
            if pos == len(gaps):
                return None, work
            length, lo = gaps[pos]
            base = _decisions.Grid(0, lo, align)
            if fits is not None and not fits(base, size, align, lo + length):
                return None, work
        remove(lo, lo + length)
        add(lo, base)
        add(base + size, lo + length)
        offsets[i] = base
        heappush(active, (-start if reverse else end, base, base + size))
    return offsets, len(jobs)


def _clique(jobs: list[_Job], limit: int) -> _Attempt:
    """For a common live tick, choose the next alignment with least padding."""
    groups: dict[int, list[int]] = {}
    for i, (_, _, _, align) in enumerate(jobs):
        groups.setdefault(align, []).append(i)
        if len(groups) > 16:
            return None, 0
    for align, members in groups.items():
        if align > 1:
            members.sort(key=lambda i: jobs[i][2] % align == 0)
    offsets = [0] * len(jobs)
    end = 0
    for work in range(1, len(jobs) + 1):
        align = min(groups, key=lambda a: (_decisions.Padding(end, a), -a))
        i = groups[align].pop()
        if not groups[align]:
            del groups[align]
        offsets[i] = _decisions.Grid(0, end, align)
        end = offsets[i] + jobs[i][2]
        if end > limit:
            return None, work
    return offsets, len(jobs)


def _rows(instance: Instance, offsets: list[int] | None) -> Placement | None:
    if offsets is None:
        return None
    return [{"id": b.id, "pool": instance.pools[0].id, "offset": offset}
            for b, offset in zip(instance.buffers, offsets, strict=True)]


def evaluate(instance: Instance, limit: int, advance, fits) -> Placement | None:
    """Run the optional HoldFast evaluator on a large input for comparison."""
    jobs = [(*b.intervals[0], b.size, b.alignment) for b in instance.buffers]
    graph = _neighbors(jobs)
    if graph is None:
        offsets, _ = _sweep(jobs, limit, False, fits)
    else:
        order = sorted(range(len(jobs)), key=lambda i: jobs[i][2], reverse=True)
        offsets, _ = _fill(jobs, order, graph[0], limit, False, advance, fits)
    return _rows(instance, offsets)


def propose(instance: Instance, target: int, limit: int, budget: int) -> tuple[Placement | None, int]:
    """Charge one step per attempted placement. Retain only complete passes."""
    n = len(instance.buffers)
    if (not 256 < n <= _MAX_BUFFERS or budget < n or len(instance.pools) != 1
            or instance.pools[0].reserved or instance.conflicts
            or any(b.alias_of is not None or b.fixed_offset is not None or not b.size
                   or len(b.intervals) != 1 for b in instance.buffers)):
        return None, 0
    pool = instance.pools[0]
    limit = min(limit, pool.capacity)
    if target > limit:
        return None, 0
    jobs = [(*b.intervals[0], b.size, b.alignment) for b in instance.buffers]
    graph = _neighbors(jobs)
    work = 0
    best = None

    def keep(attempt: _Attempt) -> bool:
        nonlocal best, work, limit
        offsets, used = attempt
        work += used
        if offsets is not None:
            best = offsets
            limit = max(base + job[2] for base, job in zip(best, jobs, strict=True)) - 1
        return limit < target or budget - work < n

    if max(j[0] for j in jobs) < min(j[1] for j in jobs) and keep(_clique(jobs, limit)):
        return _rows(instance, best), work
    if graph is not None:
        adjacent, pressure, edges = graph
        peak = max(pressure)
        # Large or alignment-sensitive objects get priority in the split
        # passes. The other passes let local pressure override that split.
        large = [_decisions.Large(size, align, peak) for _, _, size, align in jobs]
        orders = (
            (lambda i: _decisions.Sparse(jobs[i][2], jobs[i][3], pressure[i]), False),
            (lambda i: (large[i], pressure[i], jobs[i][1], jobs[i][0]), True),
            (lambda i: (pressure[i], -jobs[i][0], -jobs[i][1]), True),
            (lambda i: (large[i], pressure[i], -jobs[i][0], -jobs[i][1]), False),
            (lambda i: _decisions.Tight(jobs[i][2], jobs[i][3], pressure[i]), True),
            (lambda i: (pressure[i], jobs[i][1], jobs[i][0]), True),
        )
        for priority, tight in orders[:_decisions.Passes(_EDGE_VISITS, edges)]:
            order = sorted(range(n), key=priority, reverse=True)
            if keep(_fill(jobs, order, adjacent, limit, tight)):
                break
    for reverse in (False, True):
        if limit < target or budget - work < n or keep(_sweep(jobs, limit, reverse)):
            break
    return _rows(instance, best), work
