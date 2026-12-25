# SPDX-License-Identifier: Apache-2.0
"""Bounded proposals for a single pool of freely movable intervals.

Stacking concurrent objects into a block or putting successive objects at
the same address can exclude good layouts. Neither a failed attempt nor
exhaustion of this search says anything about feasibility. Expand the blocks
and check every proposed layout against the original byte-level instance.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from math import gcd
from operator import sub

from .core import Instance, Placement

_MAX_BUFFERS = 512
_MAX_BLOCKS = 256
_PASS_BUDGET = 512
_FULL_BUFFERS = 2048
_FULL_BLOCKS = 320
_FULL_BUDGET = 4096
_GROUP_LIMIT = 16


@dataclass(frozen=True, slots=True)
class _Block:
    start: int
    end: int
    size: int
    # Original buffer identifiers and displacements within this block.
    members: tuple[tuple[str, int], ...]


def _key(block: _Block) -> tuple[int, int, int]:
    return block.start, block.end, block.size


def _maximal(blocks: list[_Block]) -> list[_Block]:
    """One tick per maximal live set, preserving all interval conflicts.

    A maximal set occurs just after arrivals and before any departure.
    If the next event is another arrival, all current objects still
    coexist then. Departures at that next arrival precede it.
    """
    starts = sorted({b.start for b in blocks})
    ends = sorted({b.end for b in blocks})
    starts.append(ends[-1])
    ticks = [t for t, following in pairwise(starts)
             if ends[bisect_right(ends, t)] <= following]
    return [_Block(bisect_left(ticks, b.start), bisect_left(ticks, b.end), b.size, b.members)
            for b in blocks]


def _merge(blocks: list[_Block]) -> list[_Block]:
    """Stack identical lifetimes, then chain adjacent blocks of equal size."""
    while True:
        stacks: dict[tuple[int, int], _Block] = {}
        for b in blocks:
            span = b.start, b.end
            if span in stacks:
                below = stacks[span]
                members = below.members + tuple((name, offset + below.size) for name, offset in b.members)
                b = _Block(b.start, b.end, below.size + b.size, members)
            stacks[span] = b
        chains: dict[tuple[int, int], list[_Block]] = {}
        for b in sorted(stacks.values(), key=_key):
            previous = chains.get((b.start, b.size))
            if previous:
                left = previous.pop()
                b = _Block(left.start, b.end, b.size, left.members + b.members)
            chains.setdefault((b.end, b.size), []).append(b)
        merged = [b for group in chains.values() for b in group]
        if len(merged) == len(blocks):
            return merged
        blocks = merged


def _compress(blocks: list[_Block], aggressive: bool) -> list[_Block]:
    if not aggressive:
        return sorted(_maximal(_merge(blocks)), key=_key)
    # Removing nonmaximal ticks exposes further equal or adjacent lifetimes.
    while True:
        merged = _merge(_maximal(blocks))
        if len(blocks) == len(merged):
            return sorted(merged, key=_key)
        blocks = merged


def _full(blocks: list[_Block], target: int) -> bool:
    """True when every maximal live set needs exactly the target height."""
    change = [0] * (max(b.end for b in blocks) + 1)
    for b in blocks:
        change[b.start] += b.size
        change[b.end] -= b.size
    return change[0] == target and not any(change[1:-1])


def _group(tick: int, blocks: list[_Block], incident: dict[int, list[int]]) -> frozenset[int]:
    """Find a small group connected to the rest only at its two endpoints.

    Treat each block as an edge between its start and end. Include every
    edge incident on an interior vertex reached from tick. If a new edge
    extends the span, its former endpoint becomes another interior vertex.
    """
    left = right = tick
    pending = [tick]
    found: set[int] = set()
    while pending:
        t = pending.pop()
        for i in incident[t]:
            if i in found:
                continue
            found.add(i)
            if len(found) > _GROUP_LIMIT:
                return frozenset()
            b = blocks[i]
            other = b.end if b.start == t else b.start
            if other < left:
                pending.append(left)
                left = other
            elif other > right:
                pending.append(right)
                right = other
            elif left < other < right:
                pending.append(other)
    return frozenset(found)


def _fold_full(blocks: list[_Block], budget: int) -> tuple[list[_Block], int]:
    """Pack small constant-demand subproblems and retain their offsets.

    At every interior tick the total arriving and departing sizes agree.
    A group includes either all or none of those edges, so its own demand
    is constant throughout its span. A successful local packing at that
    height can move as one block. This restriction can exclude other fits.
    """
    work = 0
    # Bound repeated scans even when a long chain contracts very slowly.
    for _ in range(16):
        incident: dict[int, list[int]] = {}
        for i, b in enumerate(blocks):
            incident.setdefault(b.start, []).append(i)
            incident.setdefault(b.end, []).append(i)
        used: set[int] = set()
        tried: set[frozenset[int]] = set()
        folded: list[_Block] = []
        for t in sorted(incident)[1:-1]:
            if work >= budget:
                break
            ids = _group(t, blocks, incident)
            if not ids or ids in tried or not ids.isdisjoint(used) or len(ids) > budget - work:
                continue
            tried.add(ids)
            part = sorted((blocks[i] for i in sorted(ids)), key=_key)
            start, end = part[0].start, max(b.end for b in part)
            height = sum(b.size for b in part if b.start == start)
            offsets, cost = _pack(_maximal(part), height, min(64, budget - work), False)
            work += cost
            if offsets is not None:
                folded.append(_Block(start, end, height, tuple(offsets.items())))
                used.update(ids)
        if not folded:
            break
        # Adjacent equal-height groups can reuse the same address.
        # Collapse those chains before spending work on another round.
        blocks = _merge([b for i, b in enumerate(blocks) if i not in used] + folded)
        if len(blocks) == 1 or work >= budget:
            break
    return blocks, work


def _pack(blocks: list[_Block], capacity: int, budget: int,
          reverse: bool) -> tuple[dict[str, int] | None, int]:
    """Build upward from a lower contour. One tried block costs one unit."""
    count = max(b.end for b in blocks)
    live: list[list[int]] = [[] for _ in range(count)]
    starts: list[list[int]] = [[] for _ in range(count)]
    # Number of remaining blocks straddling the cut just before each tick.
    across = [0] * count
    for i, b in enumerate(blocks):
        starts[b.start].append(i)
        across[b.start] -= 1
        for tick in range(b.start, b.end):
            live[tick].append(i)
            across[tick] += 1

    # At each tick the next base must be between the highest placed end
    # and capacity minus the sum of all remaining live sizes.
    floor = [0] * count
    ceiling = [capacity - sum(blocks[i].size for i in ids) for ids in live]
    placed: dict[int, int] = {}
    work = 0
    # Cache the maximum floor over each unplaced block's lifetime. A
    # rollback can lower it, so mark affected bases for lazy recomputation.
    bases = [0] * len(blocks)

    def restore(i: int) -> None:
        b = blocks[i]
        across[b.start] -= 1
        for t in range(b.start, b.end):
            live[t].append(i)
            for j in live[t] if t == b.start else starts[t]:
                bases[j] = -1
            across[t] += 1
            ceiling[t] -= b.size

    def visit(recurse: Callable, left: int, right: int) -> bool:
        nonlocal work
        while left < right and not live[left]:
            left += 1
        while left < right and not live[right - 1]:
            right -= 1
        if left == right:
            return True
        if work >= budget:
            return False

        # If no remaining interval straddles a cut, choices on one side
        # cannot help the other. Save the first solution while trying the
        # second side. A split or a placement reduces the remaining count.
        try:
            cut = across.index(0, left + 1, right)
        except ValueError:
            cut = -1
        if cut >= 0:
            before = len(placed)
            saved_floor = floor[left:cut]
            if not recurse(recurse, left, cut):
                return False
            if recurse(recurse, cut, right):
                return True
            floor[left:cut] = saved_floor
            while len(placed) > before:
                i, _ = placed.popitem()
                restore(i)
            return False

        # Every tick needs at least one possible bottommost block. An
        # obstruction elsewhere in its lifetime can rule a block out.
        tick = left
        for t in range(left, right):
            bound = ceiling[t]
            if bound < ceiling[tick] or (reverse and bound == ceiling[tick] and len(live[t]) < len(live[tick])):
                tick = t
            for i in live[t]:
                if bases[i] < 0:
                    b = blocks[i]
                    bases[i] = max(floor[b.start:b.end])
                if bases[i] <= bound:
                    break
            else:
                return False
        choices = []
        for i in live[tick]:
            b = blocks[i]
            if bases[i] < 0:
                bases[i] = max(floor[b.start:b.end])
            base = bases[i]
            # This tick has the lowest ceiling of the subproblem.
            if base <= ceiling[tick]:
                heights = floor[b.start:b.end]
                lost = base * len(heights) - sum(heights)
                order = (-b.start, b.end) if reverse else (b.start, -b.end)
                choices.append((lost, order, -b.size, i, base))
        for _, _, _, i, base in sorted(choices):
            b = blocks[i]
            previous = floor[b.start:b.end]
            across[b.start] += 1
            end = base + b.size
            for t in range(b.start, b.end):
                across[t] -= 1
                floor[t] = end
                ceiling[t] += b.size
                live[t].remove(i)
                # Each overlapping block is live at the first tick or
                # starts later inside this span. Visit it just once.
                # Already placed blocks get invalidated when restored.
                for j in live[t] if t == b.start else starts[t]:
                    if 0 <= bases[j] < end:
                        bases[j] = end
            placed[i] = base
            work += 1
            if recurse(recurse, left, right):
                return True
            if work >= budget:
                return False
            del placed[i]
            floor[b.start:b.end] = previous
            restore(i)
        return False

    # Pass the recursive callback explicitly. A self-reference would keep
    # this frame and all live lists until a cyclic collection.
    if not visit(visit, 0, count):
        return None, work
    offsets = {name: base + displacement for i, base in placed.items()
               for name, displacement in blocks[i].members}
    return offsets, work


def _ranks(neighbors: bytes, size: int, order: list[int], below: list[int],
           above: list[int], limit: int | None = None) -> Iterator[tuple[int, int, int]]:
    """Yield insertion position, lowest base and path length through i.

    Only a change in the set of overlapping predecessors matters. At each
    cut, the longest paths below and above bound the available gap.
    """
    pairs = [(p, j) for p, j in enumerate(order) if neighbors[j]]
    if limit is not None:
        cap = limit - size
        if cap < 0:
            return
        suffix = []
        top = 0
        start_idx = 0
        for idx in range(len(pairs) - 1, -1, -1):
            height = above[pairs[idx][1]]
            if height > top:
                if height > cap:
                    start_idx = idx + 1
                    break
                top = height
            suffix.append(top)
        base = 0
        for idx in range(start_idx):
            height = below[pairs[idx][1]]
            if height > base:
                base = height
                if base > cap:
                    return
        for idx in range(start_idx, len(pairs)):
            p, j = pairs[idx]
            sup = suffix.pop()
            if base + sup <= cap:
                yield p, base, base + size + sup
            height = below[j]
            if height > base:
                base = height
                if base > cap:
                    return
        if base <= cap:
            yield len(order), base, base + size
        return
    suffix = []
    top = 0
    for _, j in reversed(pairs):
        height = above[j]
        if height > top:
            top = height
        suffix.append(top)
    base = 0
    for p, j in pairs:
        yield p, base, base + size + suffix.pop()
        height = below[j]
        if height > base:
            base = height
    yield len(order), base, base + size


def _rebuild(blocks: list[_Block], neighbors: list[bytes], target: int, budget: int,
             sweep: Callable[[Iterable[int]], list[int]]) -> tuple[list[int] | None, int]:
    """Move groups of critical blocks when no single move suffices."""
    from random import Random

    # A local stream makes the walk repeatable and independent of callers.
    draw = Random(0).random  # noqa: S311 - deterministic search tie breaks
    work = 0
    # One bit per compressed live set, independent of byte and time units.
    ticks = max(b.end for b in blocks)
    masks = [(1 << b.end) - (1 << b.start) for b in blocks]
    spans = [(b.start, b.end, b.end - b.start, b.size) for b in blocks]

    def propagate(rest: Iterable[int], i: int, height: int, levels: list[int]) -> None:
        # Inserting a block can only lengthen paths. The old level already
        # covers every unchanged predecessor. Sweep just the increases
        # reachable from i, stopping each path when the old level suffices.
        start, end, width, _ = spans[i]
        touched = masks[i]
        levels[i] = height
        highest = height
        floor = [0] * ticks
        floor[start:end] = [height] * width
        for j in rest:
            mask = masks[j]
            if touched & mask:
                start, end, width, size = spans[j]
                if highest + size > levels[j]:
                    top = max(floor[start:end]) + size
                    if top > levels[j]:
                        levels[j] = top
                        if top > highest:
                            highest = top
                        floor[start:end] = [top] * width
                        touched |= mask

    def insert(order: list[int], below: list[int], above: list[int], i: int, limit: int | None) -> bool:
        nonlocal work
        if work >= budget:
            return False
        # Both keys preserve every overlapping pair. Centering the paths
        # during repair exposes different gaps between unrelated blocks.
        if limit is None:
            order.sort(key=above.__getitem__, reverse=True)
        else:
            diff = list(map(sub, below, above))
            order.sort(key=diff.__getitem__)
        choice = None
        for pos, base, path in _ranks(neighbors[i], blocks[i].size, order, below, above, limit):
            if work >= budget:
                return False
            work += 1
            key = path, base if limit is None else draw(), pos, base
            if choice is None or key < choice:
                choice = key
        if choice is None:
            work += 1  # No gap survived the height limit.
            return False
        path, _, pos, base = choice
        if pos < len(order):
            propagate(order[pos:], i, base + blocks[i].size, below)
        else:
            below[i] = base + blocks[i].size
        if pos:
            propagate(reversed(order[:pos]), i, path - base, above)
        else:
            above[i] = path - base
        order.insert(pos, i)
        return True

    # Weight size more strongly than duration. Using the fourth power
    # avoids taking a fractional power of the duration to rank blocks.
    order: list[int] = []
    below, above = [0] * len(blocks), [0] * len(blocks)
    weights = [b.size ** 4 * (b.end - b.start) for b in blocks]
    for i in sorted(range(len(blocks)), key=weights.__getitem__, reverse=True):
        if not insert(order, below, above, i, None):
            return None, work
    best = below
    while work < budget and max(best) > target:
        height = max(below)
        critical = [i for i in order if below[i] + above[i] - blocks[i].size == height]
        critical.sort(key=lambda _: draw())
        moved = critical[:2 + int(7 * draw())]  # Request a group of 2 to 8.
        removed = set(moved)
        trial = [i for i in order if i not in removed]
        # Allow a small temporary increase to escape a local minimum.
        # Only the best complete layout can leave this search.
        limit = max(best) + target // 128
        # Removal can shorten paths. Recompute once for the whole group,
        # then propagate each insertion without touching the standing order.
        lower, upper = sweep(trial), sweep(reversed(trial))
        for i in sorted(moved, key=lambda i: -blocks[i].size):
            if not insert(trial, lower, upper, i, limit):
                break
        else:
            order = trial
            below, above = lower, upper
            if max(below) < max(best):
                best = below
    return best, work


def _repair(blocks: list[_Block], target: int, budget: int) -> tuple[dict[str, int] | None, int]:
    """Reinsert bottleneck blocks in a bottom-to-top placement order.

    For a fixed order, every live predecessor forces a block above its end.
    Forward and reverse sweeps give the longest paths to and from each block.
    Only a block on a longest path can reduce the height by moving alone.
    """
    n = len(blocks)
    if n > min(_MAX_BLOCKS, budget):
        return None, 0
    ticks = max(b.end for b in blocks)
    # Lifetimes stay fixed through thousands of changes in vertical order.
    # Cache each overlap in one byte, bounded by the repair block limit.
    neighbors = [bytes(b.start < other.end and other.start < b.end for other in blocks)
                 for b in blocks]
    spans = [(b.start, b.end, b.end - b.start, b.size) for b in blocks]

    def sweep(order: Iterable[int]) -> list[int]:
        ends = [0] * n
        floor = [0] * ticks
        for i in order:
            start, end, width, size = spans[i]
            height = max(floor[start:end]) + size
            ends[i] = height
            floor[start:end] = [height] * width
        return ends

    # At the lowest available address prefer the earliest start.
    # Never iterate through individual bytes.
    floor = [0] * ticks
    remaining = dict(enumerate(blocks))
    order = []
    while remaining:
        base, _, i = min((max(floor[b.start:b.end]), b.start, j) for j, b in remaining.items())
        b = remaining.pop(i)
        floor[b.start:b.end] = [base + b.size] * (b.end - b.start)
        order.append(i)
    work = n
    best = below = sweep(order)
    height = max(below)
    # Bound the first phase independently of the caller's budget. A larger
    # budget can then extend the same search with group moves.
    single_budget = min(budget, max(_PASS_BUDGET, n * n))
    last_move = [-8] * n
    for step in range(32):
        if height <= target or work >= single_budget:
            break
        above = sweep(reversed(order))
        # This preserves the order of every conflicting pair. Put the
        # longest remaining paths first when unrelated blocks can cross.
        order.sort(key=above.__getitem__, reverse=True)
        move = None
        for pos, i in enumerate(order):
            b = blocks[i]
            # A short tabu tenure discourages reversing a recent move.
            if below[i] + above[i] - b.size != height or step - last_move[i] < 7:
                continue
            rest = order[:pos] + order[pos + 1:]
            # Removing i changes both path lengths.
            left = sweep(rest)
            right = sweep(reversed(rest))
            unchanged = max(left)
            previous = -1
            for p, _, path in _ranks(neighbors[i], b.size, rest, left, right):
                if not previous < pos <= p:
                    work += 1
                    key = (max(unchanged, path), path, last_move[i], -abs(p - pos), i, p, pos)
                    if move is None or key < move:
                        move = key
                    if work >= single_budget:
                        break
                previous = p
            if work >= single_budget:
                break
        if move is None:
            break
        _, _, _, _, i, p, pos = move
        last_move[i] = step
        order.insert(p, order.pop(pos))
        below = sweep(order)
        height = max(below)
        if height < max(best):
            best = below
    # The new order needs at most one initial rank per block and per
    # conflicting pair. Leave any unused work to exact search.
    if max(best) > target and budget - work >= n * (n + 1) // 2:
        rebuilt, used = _rebuild(blocks, neighbors, target, min(budget - work, 4 * n * n), sweep)
        work += used
        if rebuilt is not None and max(rebuilt) < max(best):
            best = rebuilt
    return {name: best[i] - b.size + displacement for i, b in enumerate(blocks)
            for name, displacement in b.members}, work


def propose(instance: Instance, target: int, budget: int) -> tuple[Placement | None, int]:
    """Try bounded orders, then local repair. All arithmetic stays in bytes."""
    if (not budget or len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts
            or not 1 <= len(instance.buffers) <= _FULL_BUFFERS):
        return None, 0
    # Bases and displacements are sums of whole block sizes. A common
    # divisor satisfying every alignment makes these sums legal in bytes.
    unit = gcd(*(b.size for b in instance.buffers))
    blocks = []
    for b in instance.buffers:
        if (b.alias_of is not None or b.fixed_offset is not None or len(b.intervals) != 1
                or not b.size or unit % b.alignment):
            return None, 0
        blocks.append(_Block(*b.intervals[0], b.size, ((b.id, 0),)))

    def rows(offsets: dict[str, int]) -> Placement:
        return [{"id": b.id, "pool": instance.pools[0].id, "offset": offsets[b.id]}
                for b in instance.buffers]

    maximal = _maximal(blocks)
    full = _full(maximal, target)
    if not full and len(blocks) > _MAX_BUFFERS:
        return None, 0
    # Spend more on exact-height packing only when no maximal live set
    # can tolerate a hole. Preserve the repair budget on uneven loads.
    max_blocks = _FULL_BLOCKS if full else _MAX_BLOCKS
    pass_budget = _FULL_BUDGET if full else _PASS_BUDGET
    work = 0
    first = blocks
    if full and _GROUP_LIMIT < len(blocks) <= budget:
        folded, work = _fold_full(maximal, min(budget, _FULL_BUDGET))
        if len(folded) < len(blocks):
            first = folded
    unfolded = None
    for aggressive in (False, True):
        if work >= budget:
            break
        # Restart from the original blocks on the second attempt.
        compressed = _compress(blocks if aggressive else first, aggressive)
        if not aggressive and first is blocks:
            unfolded = compressed
        # Bound recursive depth and live-set storage independently of the
        # work budget. Each root-to-leaf path shortens the remaining list.
        if len(compressed) > min(max_blocks, budget - work):
            continue
        offsets, used = _pack(compressed, target, min(pass_budget, budget - work), aggressive)
        work += used
        if offsets is not None:
            return rows(offsets), work
    if work < budget and len(blocks) <= _MAX_BUFFERS:
        offsets, used = _repair(unfolded if unfolded is not None else _compress(blocks, False),
                                target, budget - work)
        work += used
        if offsets is not None and all(offsets[b.id] + b.size <= instance.pools[0].capacity
                                       for b in instance.buffers):
            return rows(offsets), work
    return None, work
