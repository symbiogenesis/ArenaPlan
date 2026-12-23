# SPDX-License-Identifier: Apache-2.0
"""Bounded proposals for a single pool of freely movable intervals.

Stacking concurrent objects into a block or putting successive objects at
the same address can exclude good layouts. Neither a failed attempt nor
exhaustion of this search says anything about feasibility. Expand the blocks
and check every proposed layout against the original byte-level instance.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from math import gcd

from .core import Instance, Placement

_MAX_BUFFERS = 512
_MAX_BLOCKS = 256
_PASS_BUDGET = 512


@dataclass(frozen=True)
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
    ticks = [t for t, following in zip(starts, starts[1:] + [ends[-1]], strict=True)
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


def _pack(blocks: list[_Block], capacity: int, budget: int,
          reverse: bool) -> tuple[dict[str, int] | None, int]:
    """Build upward from a lower contour. One tried block costs one unit."""
    count = max(b.end for b in blocks)
    live: list[set[int]] = [set() for _ in range(count)]
    for i, b in enumerate(blocks):
        for tick in range(b.start, b.end):
            live[tick].add(i)

    # At each tick the next base must be between the highest placed end
    # and capacity minus the sum of all remaining live sizes.
    floor = [0] * count
    ceiling = [capacity - sum(blocks[i].size for i in ids) for ids in live]
    placed: dict[int, int] = {}
    work = 0

    def visit(left: int, right: int) -> bool:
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
        for cut in range(left + 1, right):
            if live[cut - 1].isdisjoint(live[cut]):
                before = len(placed)
                saved_floor, saved_ceiling = floor[left:cut], ceiling[left:cut]
                if not visit(left, cut):
                    return False
                if visit(cut, right):
                    return True
                floor[left:cut], ceiling[left:cut] = saved_floor, saved_ceiling
                while len(placed) > before:
                    i, _ = placed.popitem()
                    for t in range(blocks[i].start, blocks[i].end):
                        live[t].add(i)
                return False

        ticks = range(left, right)
        # Every tick needs at least one possible bottommost block. An
        # obstruction elsewhere in its lifetime can rule a block out.
        for t in ticks:
            if not any(max(floor[blocks[i].start:blocks[i].end]) <= ceiling[t] for i in live[t]):
                return False
        if reverse:
            tick = min(ticks, key=lambda t: (ceiling[t], len(live[t])))
        else:
            tick = min(ticks, key=ceiling.__getitem__)
        choices = []
        for i in live[tick]:
            b = blocks[i]
            heights = floor[b.start:b.end]
            base = max(heights)
            if base <= min(ceiling[b.start:b.end]):
                lost = base * len(heights) - sum(heights)
                order = (-b.start, b.end) if reverse else (b.start, -b.end)
                choices.append((lost, order, -b.size, i, base))
        for _, _, _, i, base in sorted(choices):
            b = blocks[i]
            previous = floor[b.start:b.end]
            for t in range(b.start, b.end):
                floor[t] = base + b.size
                ceiling[t] += b.size
                live[t].remove(i)
            placed[i] = base
            work += 1
            if visit(left, right):
                return True
            if work >= budget:
                return False
            del placed[i]
            floor[b.start:b.end] = previous
            for t in range(b.start, b.end):
                ceiling[t] -= b.size
                live[t].add(i)
        return False

    if not visit(0, count):
        return None, work
    offsets = {name: base + displacement for i, base in placed.items()
               for name, displacement in blocks[i].members}
    return offsets, work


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

    def sweep(order: Iterable[int]) -> list[int]:
        ends = [0] * n
        floor = [0] * ticks
        for i in order:
            b = blocks[i]
            ends[i] = max(floor[b.start:b.end]) + b.size
            floor[b.start:b.end] = [ends[i]] * (b.end - b.start)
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
    best = sweep(order)
    last_move = [-8] * n
    for step in range(32):
        below = sweep(order) if step else best
        height = max(below)
        if height < max(best):
            best = below
        if height <= target or work >= budget:
            break
        above = sweep(reversed(order))
        # This preserves the order of every conflicting pair. Put the
        # longest remaining paths first when unrelated blocks can cross.
        order.sort(key=lambda i: -above[i])
        move = None
        for pos, i in enumerate(order):
            b = blocks[i]
            # A short tabu tenure discourages reversing a recent move.
            if below[i] + above[i] - b.size != height or step - last_move[i] < 7:
                continue
            rest = order[:pos] + order[pos + 1:]
            neighbors = [(p, j) for p, j in enumerate(rest)
                         if b.start < blocks[j].end and blocks[j].start < b.end]
            if not neighbors:
                continue
            # Removing i changes both path lengths. For each reinsertion
            # rank only the maximum below and above over neighbors matter.
            left = sweep(rest)
            right = sweep(reversed(rest))
            unchanged = max(left)
            suffix = [0]
            for _, j in reversed(neighbors):
                suffix.append(max(suffix[-1], right[j]))
            prefix = 0
            previous = -1
            for p, j in [*neighbors, (n - 1, i)]:
                path = prefix + b.size + suffix.pop()
                if not previous < pos <= p:
                    work += 1
                    key = (max(unchanged, path), path, last_move[i], -abs(p - pos), i, p, pos)
                    if move is None or key < move:
                        move = key
                    if work >= budget:
                        break
                prefix = max(prefix, left[j])
                previous = p
            if work >= budget:
                break
        if move is None:
            break
        _, _, _, _, i, p, pos = move
        last_move[i] = step
        order.insert(p, order.pop(pos))
    final = sweep(order)
    if max(final) < max(best):
        best = final
    return {name: best[i] - b.size + displacement for i, b in enumerate(blocks)
            for name, displacement in b.members}, work


def propose(instance: Instance, target: int, budget: int) -> tuple[Placement | None, int]:
    """Try bounded orders, then local repair. All arithmetic stays in bytes."""
    if (not budget or len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts
            or not 1 <= len(instance.buffers) <= _MAX_BUFFERS):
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
    work = 0
    for aggressive in (False, True):
        if work >= budget:
            break
        compressed = _compress(blocks, aggressive)
        # Bound recursive depth and live-set storage independently of the
        # work budget. Each root-to-leaf path shortens the remaining list.
        if len(compressed) > min(_MAX_BLOCKS, budget - work):
            continue
        offsets, used = _pack(compressed, target, min(_PASS_BUDGET, budget - work), aggressive)
        work += used
        if offsets is not None:
            return [{"id": b.id, "pool": instance.pools[0].id, "offset": offsets[b.id]}
                    for b in instance.buffers], work
    if work < budget:
        offsets, used = _repair(_compress(blocks, False), target, budget - work)
        work += used
        if offsets is not None and all(offsets[b.id] + b.size <= instance.pools[0].capacity
                                       for b in instance.buffers):
            return [{"id": b.id, "pool": instance.pools[0].id, "offset": offsets[b.id]}
                    for b in instance.buffers], work
    return None, work
