# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Partition a crossing graph and pack two families of nested or disjoint lifetimes."""

from collections import deque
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
    for i, left in enumerate(case.objects):
        for right in case.objects[i + 1:]:
            disjoint = left.reuse <= right.start or right.reuse <= left.start
            contains = left.start <= right.start and right.reuse <= left.reuse
            contained = right.start <= left.start and left.reuse <= right.reuse
            if not (disjoint or contains or contained):
                result.append((min(left.id, right.id), max(left.id, right.id)))
    return sorted(result)


def laminar_placement(case: memory.Case) -> list[dict[str, Any]]:
    """Construct stack placement under the baseline theorem's exact premises.

    Equal intervals are ordered by identity and nest on the stack, which places
    their objects consecutively. The independent checker runs after construction;
    its quadratic replay is separate from the sorting/stack algorithm's cost.
    """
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
    identifiers = sorted(o.id for o in case.objects)
    adjacency: dict[str, set[str]] = {i: set() for i in identifiers}
    for left, right in crossing_pairs(case):
        adjacency[left].add(right)
        adjacency[right].add(left)
    colour: dict[str, int] = {}
    parent: dict[str, str | None] = {}
    for root in identifiers:
        if root in colour:
            continue
        colour[root] = 0
        parent[root] = None
        queue = deque([root])
        while queue:
            node = queue.popleft()
            for other in sorted(adjacency[node]):
                if other not in colour:
                    colour[other] = 1 - colour[node]
                    parent[other] = node
                    queue.append(other)
                elif colour[other] == colour[node]:
                    return {"bipartite": False, "lower": None, "upper": None,
                            "odd_cycle": _odd_cycle(node, other, parent)}
    return {"bipartite": True,
            "lower": [i for i in identifiers if colour[i] == 0],
            "upper": [i for i in identifiers if colour[i] == 1],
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
    if set(lower) | set(upper) != {o.id for o in case.objects} or set(lower) & set(upper):
        raise memory.CaseError("two-stack halves must partition the family")
    arena = case.arenas[0]
    load = memory.peak_load(case, arena.id)
    if load > arena.capacity:
        raise memory.CaseError("charged load exceeds the arena capacity")
    sizes = {o.id: o.size for o in case.objects}
    placement = laminar_placement(_subfamily(case, set(lower)))
    placement.extend({"id": row["id"], "arena": row["arena"],
                      "base": load - row["base"] - sizes[row["id"]]}
                     for row in laminar_placement(_subfamily(case, set(upper))))
    placement.sort(key=lambda row: row["id"])
    errors = memory.check_placement(case, placement)
    if errors:
        raise memory.CaseError("two-stack placement refused: " + "; ".join(errors))
    if case.objects and memory.placement_spans(case, placement)[arena.id] != load:
        raise RuntimeError("two-stack construction must attain the charged load")
    return placement
