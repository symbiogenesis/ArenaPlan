# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Partition a crossing graph and pack two families of nested or disjoint lifetimes."""

from collections import deque
from itertools import combinations
from math import gcd
from typing import Any

from arenaplan import _intervals as memory


def common_unit(case: memory.Case) -> int:
    """Every stack offset is a sum or difference of whole object sizes."""
    unit = gcd(*(obj.size for obj in case.objects))
    if any(unit % obj.alignment for obj in case.objects):
        raise memory.CaseError("every size must be a multiple of every alignment")
    return unit


def crossing_pairs(case: memory.Case) -> list[tuple[str, str]]:
    """Pairwise violations of laminarity, irrespective of placement or size."""
    result: list[tuple[str, str]] = []
    for left, right in combinations(case.objects, 2):
        if (left.start < right.start < left.reuse < right.reuse
                or right.start < left.start < right.reuse < left.reuse):
            result.append((min(left.id, right.id), max(left.id, right.id)))
    result.sort()
    return result


def _laminar_rows(case: memory.Case) -> list[dict[str, Any]]:
    if len(case.arenas) != 1:
        raise memory.CaseError("laminar theorem requires one arena")
    common_unit(case)
    stack: list[tuple[memory.Object, int]] = []
    placement: list[dict[str, Any]] = []
    for obj in sorted(case.objects, key=lambda o: (o.start, -o.reuse, o.id)):
        while stack and stack[-1][0].reuse <= obj.start:
            stack.pop()
        if stack and obj.reuse > stack[-1][0].reuse:
            raise memory.CaseError("crossing reservation intervals violate laminarity")
        base = stack[-1][1] if stack else 0
        placement.append({"id": obj.id, "arena": obj.arena, "base": base})
        stack.append((obj, base + obj.size))
    placement.sort(key=lambda row: row["id"])
    return placement


def laminar_placement(case: memory.Case) -> list[dict[str, Any]]:
    """Construct stack placement under the baseline theorem's exact premises.

    Equal intervals are ordered by identity and nest on the stack, which places
    their objects consecutively. The independent checker runs after construction;
    its quadratic replay is separate from the sorting/stack algorithm's cost.
    """
    placement = _laminar_rows(case)
    errors = memory.check_placement(case, placement)
    if errors:
        raise memory.CaseError("constructed placement refused: " + "; ".join(errors))
    return placement


def _odd_cycle(left: str, right: str, parent: dict[str, str | None]) -> list[str]:
    """Close the BFS tree paths of two equally coloured neighbours into an odd cycle."""
    def ascent(node: str) -> list[str]:
        path = [node]
        while (above := parent[path[-1]]) is not None:
            path.append(above)
        return path

    left_path, right_path = ascent(left), ascent(right)
    while len(left_path) > 1 and len(right_path) > 1 and left_path[-2] == right_path[-2]:
        left_path.pop()
        right_path.pop()
    cycle = [*left_path, *reversed(right_path[:-1])]
    if len(cycle) % 2 == 0:
        raise RuntimeError("two equally coloured neighbours must close an odd cycle")
    return cycle


def two_colouring(case: memory.Case) -> dict[str, Any]:
    """Two-colour the crossing graph; a failure carries an odd cycle of crossing pairs."""
    # Scan neighbours when BFS reaches a node, in the same ID order as
    # sorted crossing pairs. This keeps linear storage even on dense graphs
    # and lets an early odd cycle avoid examining the rest of the graph.
    objects = sorted(case.objects, key=lambda o: o.id)
    items = [(o.id, o.start, o.reuse) for o in objects]
    colour: dict[str, int] = {}
    parent: dict[str, str | None] = {}
    for root in items:
        if root[0] in colour:
            continue
        colour[root[0]] = 0
        parent[root[0]] = None
        queue = deque([root])
        while queue:
            node, start, end = queue.popleft()
            for candidate in items:
                other, c_start, c_end = candidate
                if not (start < c_start < end < c_end or c_start < start < c_end < end):
                    continue
                if other not in colour:
                    colour[other] = 1 - colour[node]
                    parent[other] = node
                    queue.append(candidate)
                elif colour[other] == colour[node]:
                    return {"bipartite": False, "lower": None, "upper": None,
                            "odd_cycle": _odd_cycle(node, other, parent)}
    return {"bipartite": True,
            "lower": [item[0] for item in items if colour[item[0]] == 0],
            "upper": [item[0] for item in items if colour[item[0]] == 1],
            "odd_cycle": None}


def _subfamily(case: memory.Case, identifiers: set[str] | frozenset[str]) -> memory.Case:
    objects = tuple(o for o in case.objects if o.id in identifiers)
    return memory.Case(case.name, case.provenance, case.mode, case.arenas, objects)


def two_stack_placement(case: memory.Case, lower: list[str],
                        upper: list[str]) -> list[dict[str, Any]]:
    """Stack one laminar subfamily up from the origin and the other down from the load.

    At any instant the lower stack occupies exactly its own load from zero and the
    upper stack exactly its own load below the charged load, so the two never meet
    and the span equals the charged load, which is also a lower bound.
    """
    if len(case.arenas) != 1:
        raise memory.CaseError("two-stack theorem requires one arena")
    common_unit(case)
    lower_ids, upper_ids = set(lower), set(upper)
    sizes = {o.id: o.size for o in case.objects}
    if lower_ids | upper_ids != sizes.keys() or not lower_ids.isdisjoint(upper_ids):
        raise memory.CaseError("two-stack halves must partition the family")
    arena = case.arenas[0]
    load = memory.peak_load(case, arena.id)
    if load > arena.capacity:
        raise memory.CaseError("charged load exceeds the arena capacity")
    placement = _laminar_rows(_subfamily(case, lower_ids))
    placement.extend({"id": row["id"], "arena": row["arena"],
                      "base": load - row["base"] - sizes[row["id"]]}
                     for row in _laminar_rows(_subfamily(case, upper_ids)))
    placement.sort(key=lambda row: row["id"])
    spans = memory.placement_spans(case, placement, label="two-stack placement refused")
    if case.objects and spans[arena.id] != load:
        raise RuntimeError("two-stack construction must attain the charged load")
    return placement
