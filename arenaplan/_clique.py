# SPDX-License-Identifier: Apache-2.0
"""Bounded maximum-weight clique discovery. A result is only a list of IDs.

Placement proofs check every pair from the original problem, independently
of this graph construction, coloring, pruning and stopping rule.
"""

from collections.abc import Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .core import Buffer

_MAX_ROOTS = 512
_NODES = 8192


def improve(roots: list["Buffer"], edges: set[tuple[str, str]], lower: int,
            target: int | None = None) -> list[str]:
    """Find a heavier clique than lower, stopping early at a known target."""
    n = len(roots)
    if n > _MAX_ROOTS or sum(b.size for b in roots) <= lower:
        return []
    # Number the vertices heaviest first. The least bit of any set is
    # therefore a maximum-weight vertex of that set.
    vertices = sorted(roots, key=lambda b: (-b.size, b.id))
    index = {b.id: i for i, b in enumerate(vertices)}
    weights = [b.size for b in vertices]
    adjacent = [0] * n
    active: set[int] = set()
    events = [(t, enter, i) for i, b in enumerate(vertices)
              for start, end in b.intervals for t, enter in ((start, True), (end, False))]
    for _, enter, i in sorted(events):
        if not enter:
            active.remove(i)
            continue
        for j in active:
            adjacent[i] |= 1 << j
            adjacent[j] |= 1 << i
        active.add(i)
    for a, b in edges:
        if a in index and b in index:
            i, j = index[a], index[b]
            adjacent[i] |= 1 << j
            adjacent[j] |= 1 << i

    best = 0
    # A large but isolated vertex can defeat the initial size order.
    # Start with a degree-first clique before exploring alternatives.
    candidates = (1 << n) - 1
    chosen = weight = 0
    for i in sorted(range(n), key=lambda j: -adjacent[j].bit_count()):
        if candidates & (1 << i):
            chosen |= 1 << i
            weight += weights[i]
            candidates &= adjacent[i]
    if weight > lower:
        best, lower = chosen, weight

    def branches(chosen: int, weight: int, candidates: int) -> Iterator[tuple[int, int, int]]:
        # Each independent color class can contribute only one vertex.
        # Bound each prefix by the sum of its classes' maximum weights.
        uncolored = candidates
        order = []
        upper = weight
        while uncolored:
            available = uncolored
            upper += weights[(available & -available).bit_length() - 1]
            while available:
                bit = available & -available
                i = bit.bit_length() - 1
                uncolored ^= bit
                available = (available ^ bit) & ~adjacent[i]
                order.append((i, upper))
        for i, bound in reversed(order):
            if bound <= lower:
                break
            bit = 1 << i
            candidates ^= bit
            yield chosen | bit, weight + weights[i], candidates & adjacent[i]

    # Only visited nodes consume budget. Recheck prefix bounds after
    # returning from each child, since its clique may prune the siblings.
    stack = [branches(0, 0, (1 << n) - 1)]
    remaining = _NODES
    while stack and remaining and (target is None or lower < target):
        node = next(stack[-1], None)
        if node is None:
            stack.pop()
            continue
        remaining -= 1
        chosen, weight, candidates = node
        if weight > lower:
            best, lower = chosen, weight
        if candidates:
            stack.append(branches(*node))
    return [b.id for i, b in enumerate(vertices) if best & (1 << i)]
