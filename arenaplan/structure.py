# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Bounded two-stack candidate behind the portable planner's independent checker.

Only the recognized one-pool interval subset is converted. The structural
producer supplies feasible candidates, while optimality certification remains
the portable planner's separate replay. No exponential fallback is used.
"""

from typing import Any

from arenaplan import _intervals as memory
from arenaplan import _stacks as structure
from arenaplan import core as planner
lazy from arenaplan import _corpus as candidates


def object_limit(max_objects: int) -> int:
    """The caller declares the quadratic recognizer's maximum input count."""
    if type(max_objects) is not int or not 1 <= max_objects <= planner.MAX_INTEGER:
        raise planner.PlannerError("two-stack max_objects must be a positive bounded integer")
    return max_objects


def convert(instance: planner.Instance, *, max_objects: int) -> memory.Case:
    """Preserve identities and [start,end) exactly, refusing every richer constraint."""
    object_limit(max_objects)
    instance = planner._snapshot(instance)
    return _convert(instance, max_objects, planner._digest(instance))


def _convert_with_unit(instance: planner.Instance, max_objects: int, digest: str) -> tuple[memory.Case, int]:
    if not 1 <= len(instance.buffers) <= max_objects:
        raise planner.UnsupportedError(f"two-stack requires 1..{max_objects} buffers")
    if len(instance.pools) != 1:
        raise planner.UnsupportedError("two-stack requires exactly one pool")
    pool = instance.pools[0]
    if pool.reserved:
        raise planner.UnsupportedError("two-stack does not support reserved ranges")
    if instance.conflicts:
        raise planner.UnsupportedError("two-stack does not support explicit conflicts")
    objects = []
    for buffer in instance.buffers:
        if buffer.size == 0 or len(buffer.intervals) != 1:
            raise planner.UnsupportedError(
                f"two-stack {buffer.id}: requires positive size and one nonempty interval")
        if buffer.fixed_pool is not None or buffer.fixed_offset is not None:
            raise planner.UnsupportedError(f"two-stack {buffer.id}: fixed locations are unsupported")
        if buffer.alias_of is not None or buffer.alias_offset:
            raise planner.UnsupportedError(f"two-stack {buffer.id}: aliases are unsupported")
        start, end = buffer.intervals[0]
        objects.append(memory.Object(buffer.id, pool.id, buffer.size, buffer.size, buffer.alignment,
                                     start, end, end, end, end, 0))
    case = memory.Case(instance.name, "portable-instance:" + digest,
                       "unchanged-half-open-intervals", (memory.Arena(pool.id, pool.id, pool.capacity),),
                       tuple(objects))
    try:
        unit = structure.common_unit(case)
    except memory.CaseError as error:
        raise planner.UnsupportedError(f"two-stack: {error}") from error
    return case, unit


def _convert(instance: planner.Instance, max_objects: int, digest: str) -> memory.Case:
    return _convert_with_unit(instance, max_objects, digest)[0]


class TwoStackCandidate:
    """A bounded synchronous producer with a separately retained diagnostic record."""

    def __init__(self, *, max_objects: int) -> None:
        self.max_objects = object_limit(max_objects)
        self.last_evidence: dict[str, Any] = {
            "method": "two-laminar-stacks", "max_objects": max_objects,
            "status": "not attempted", "findings": [],
            "certification": "separate portable finite replay required",
        }

    def __call__(self, instance: planner.Instance) -> planner.Placement:
        instance = planner._snapshot(instance)
        placement, _ = self._from_snapshot(instance, planner._digest(instance))
        # Direct callers receive the original ID order. The planner ranks
        # the checked coordinates in buffer order.
        placement.sort(key=lambda row: row["id"])
        return placement

    def _from_snapshot(self, instance: planner.Instance, digest: str) -> tuple[planner.Placement, dict[str, int]]:
        self.last_evidence = {
            "method": "two-laminar-stacks", "max_objects": self.max_objects,
            "status": "unsupported", "findings": [],
            "certification": "separate portable finite replay required",
            "instance_digest": digest, "objects": len(instance.buffers),
        }
        try:
            return self._produce(instance, digest)
        except (planner.PlannerError, memory.CaseError) as error:
            self.last_evidence["findings"] = [str(error)]
            raise

    def _produce(self, instance: planner.Instance, digest: str) -> tuple[planner.Placement, dict[str, int]]:
        case, unit = _convert_with_unit(instance, object_limit(self.max_objects), digest)
        self.last_evidence["unit_bytes"] = unit
        colouring = structure.two_colouring(case)
        self.last_evidence["crossing_graph"] = colouring
        if not colouring["bipartite"]:
            raise planner.UnsupportedError("two-stack crossing graph is not bipartite")
        load = memory.peak_load(case, case.arenas[0].id)
        self.last_evidence["peak_live_load"] = load
        raw = structure.two_stack_placement(case, colouring["lower"], colouring["upper"], load=load)
        placement = [{"id": row["id"], "pool": row["arena"], "offset": row["base"]}
                     for row in raw]
        # Release the converted model and its rows before the checker makes
        # its own canonical copy.
        del raw, case
        canonical: planner.Placement = []
        findings = planner._check_placement(instance, placement, canonical=canonical)
        if findings:
            self.last_evidence["status"] = "rejected candidate"
            raise planner.PlannerError("two-stack candidate refused: " + "; ".join(findings))
        heights = planner._extents(instance, canonical)
        if heights[instance.pools[0].id] != load:
            self.last_evidence["status"] = "rejected candidate"
            raise planner.PlannerError("two-stack candidate did not attain the peak live load")
        self.last_evidence.update(status="checked candidate", pool_heights=heights.copy())
        return canonical, heights


def corpus_report(*, max_objects: int) -> dict[str, Any]:
    """Report eligibility and checked spans on the existing synthetic corpus, without timing."""
    object_limit(max_objects)
    results: list[dict[str, Any]] = []
    for instance in candidates.comparison_corpus():
        baseline = candidates.separate_baseline(instance)
        candidate = TwoStackCandidate(max_objects=max_objects)
        result = planner.plan(instance, baseline, candidates=(candidate,))
        results.append({"name": instance.name, "instance_digest": planner.instance_digest(instance),
                        "objects": len(instance.buffers), "candidate": candidate.last_evidence,
                        "eligible": candidate.last_evidence["status"] == "checked candidate",
                        "baseline_pool_heights": planner.pool_heights(instance, baseline),
                        "selected_pool_heights": planner.pool_heights(instance, result["placement"]),
                        "selected": result})
    return {"schema": "arenaplan-two-stack-corpus-v1", "max_objects": max_objects,
            "scope": "existing synthetic interval corpus; eligibility and byte spans only; no timing or target capacity evidence",
            "results": results}
