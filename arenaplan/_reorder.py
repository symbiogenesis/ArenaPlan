# SPDX-License-Identifier: Apache-2.0
"""Repack aligned roots by changing address order along bottleneck paths."""

from . import _decisions
from ._search import _conflict, _Edges, _Family, _Location

type _Order = tuple[int, ...]
type _Layout = dict[str, _Location]


def improve(families: dict[str, _Family], edges: _Edges, limits: dict[str, int],
            seed: _Layout, target: int, budget: int,
            tie_limits: dict[str, int] | None) -> tuple[_Layout | None, int]:
    """Try all distinct insertion ranks of roots holding up a pool's high end.

    A fixed order makes the earliest possible end computable by a single
    forward pass. Moving just one root can release a whole chain above it.
    Only plain, movable roots without reservations enter this pass.
    """
    names = list(families)
    roots = [f.root for f in families.values()]
    n = len(names)
    sizes = [b.size for b in roots]
    steps = [b.alignment for b in roots]
    adjacent = [[] for _ in names]
    for i, left in enumerate(roots):
        for j in range(i):
            if _conflict(left, roots[j], edges):
                adjacent[i].append(j)
                adjacent[j].append(i)
    adjacent_sets = [set(nbrs) for nbrs in adjacent]

    def pack(order: _Order) -> tuple[int, int, list[int], list[int]]:
        floors = [0] * n
        predecessor = [-1] * n
        offsets = [0] * n
        height = total = 0
        top = -1
        for i in order:
            start = floors[i]
            floors[i] = -1  # Freeze the predecessor of a placed root.
            offsets[i] = _decisions.Grid(0, start, steps[i])
            end = offsets[i] + sizes[i]
            total += end
            if end > height:
                height, top = end, i
            for j in adjacent[i]:
                if 0 <= floors[j] < end:
                    floors[j] = end
                    predecessor[j] = i
        path = []
        while top >= 0:
            path.append(top)
            top = predecessor[top]
        return height, total, offsets, path

    pools = list(limits)
    orders = {p: tuple(sorted((i for i, k in enumerate(names) if seed[k][0] == p),
                              key=lambda i: seed[names[i]][1])) for p in pools}
    states = {p: pack(order) for p, order in orders.items()}
    work = 1
    best = None
    best_cost = sum(limits.values()) + 1
    original = sum(tie_limits.values()) if tie_limits is not None else 0
    last = [-4] * n
    for turn in range(65):
        total = sum(state[0] for state in states.values())
        if total < best_cost and (tie_limits is None or total < original or all(
                states[p][0] <= tie_limits[p] for p in pools)):
            best_cost = total
            best = {names[i]: (p, states[p][2][i]) for p in pools for i in orders[p]}
        if best_cost <= target or work >= budget or turn == 64:
            break
        winner = None
        move = None
        for source in pools:
            for i in states[source][3]:
                if work >= budget or turn - last[i] < 3:
                    continue
                rest = tuple(j for j in orders[source] if j != i)
                removed = None
                for pool in families[names[i]].domains:
                    if work >= budget:
                        break
                    other = pool != source
                    base = orders[pool] if other else rest
                    if other and removed is None:
                        removed = pack(rest)
                    drop = states[pool][0] + (states[source][0] - removed[0] if other else 0)
                    shift = states[pool][1] + (states[source][1] - removed[1] if other else 0)
                    # Crossing an unrelated buffer cannot affect any address.
                    adj_i = adjacent_sets[i]
                    ranks = [0, *(pos + 1 for pos, j in enumerate(base) if j in adj_i)]
                    current = -1
                    if not other:
                        pos = orders[pool].index(i)
                        current = max(r for r in ranks if r <= pos)
                    limit = limits[pool]
                    p_floors = [0] * n
                    p_pred = [-1] * n
                    p_offsets = [0] * n
                    p_height = p_total = 0
                    p_top = -1
                    cursor = 0
                    for rank in ranks:
                        if work >= budget:
                            break
                        if current == rank:
                            continue
                        while cursor < rank:
                            k = base[cursor]
                            cursor += 1
                            start = p_floors[k]
                            p_floors[k] = -1
                            off = _decisions.Grid(0, start, steps[k])
                            p_offsets[k] = off
                            end = off + sizes[k]
                            p_total += end
                            if end > p_height:
                                p_height, p_top = end, k
                            for j in adjacent[k]:
                                if 0 <= p_floors[j] < end:
                                    p_floors[j] = end
                                    p_pred[j] = k
                        floors = p_floors.copy()
                        pred = p_pred.copy()
                        offsets = p_offsets.copy()
                        height = p_height
                        total_sum = p_total
                        top = p_top
                        start = floors[i]
                        floors[i] = -1
                        off = _decisions.Grid(0, start, steps[i])
                        offsets[i] = off
                        end = off + sizes[i]
                        total_sum += end
                        if end > height:
                            height, top = end, i
                        overflowed = height > limit
                        if not overflowed:
                            for j in adjacent[i]:
                                if 0 <= floors[j] < end:
                                    floors[j] = end
                                    pred[j] = i
                            for idx in range(rank, len(base)):
                                k = base[idx]
                                start = floors[k]
                                floors[k] = -1
                                off = _decisions.Grid(0, start, steps[k])
                                offsets[k] = off
                                end = off + sizes[k]
                                total_sum += end
                                if end > height:
                                    height, top = end, k
                                    if height > limit:
                                        overflowed = True
                                        break
                                for j in adjacent[k]:
                                    if 0 <= floors[j] < end:
                                        floors[j] = end
                                        pred[j] = k
                        work += 1
                        if overflowed:
                            continue
                        key = total - drop + height, total_sum - shift, last[i]
                        if winner is None or key < winner:
                            path = []
                            node = top
                            while node >= 0:
                                path.append(node)
                                node = pred[node]
                            trial = base[:rank] + (i,) + base[rank:]
                            winner = key
                            move = source, rest, removed, i, pool, trial, (height, total_sum, offsets, path)
        if move is None:
            break
        source, rest, removed, i, pool, trial, state = move
        if source != pool:
            orders[source], states[source] = rest, removed
        orders[pool], states[pool] = trial, state
        last[i] = turn
    return best, work
