# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Interval representation and independent checks for two-stack placement."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class CaseError(ValueError):
    """A research contract is malformed or requests an unsupported shape."""


@dataclass(frozen=True)
class Arena:
    id: str
    owner: str
    capacity: int


@dataclass(frozen=True)
class Object:
    id: str
    arena: str
    size: int
    payload: int
    alignment: int
    start: int
    payload_end: int
    authority_end: int
    sweep_end: int
    reuse: int
    base: int


@dataclass(frozen=True)
class Case:
    name: str
    provenance: str
    mode: str
    arenas: tuple[Arena, ...]
    objects: tuple[Object, ...]


type LegalBase = Callable[[Object, int], str | None]


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise CaseError(f"{label}: expected an object with string keys")
    return value


def _fields(value: dict[str, Any], names: set[str], label: str) -> None:
    if set(value) != names:
        raise CaseError(f"{label}: missing {sorted(names - set(value))}; "
                        f"unknown {sorted(set(value) - names)}")


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseError(f"{label}: expected a nonempty string")
    return value


def _integer(value: object, label: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise CaseError(f"{label}: expected an integer >= {minimum}")
    return value


def check_placement(case: Case, placement: object, *,
                    legal_base: LegalBase | None = None) -> list[str]:
    """Check only an offset certificate against the unchanged lifecycle contract.

    This does not call the search's conflict predicates or trust its objective. Reject
    extra fields instead of accepting a candidate's altered sizes, owners or barriers.
    Event ordering is half-open: release at reuse precedes an allocation at that time.

    `legal_base` adds one refusal per object and removes none: a supplied layer decides
    which bases that object may take beside its alignment, and its words are appended
    where it refuses. The default asks nothing, so the findings and their order are the
    alignment-only ones.
    """
    if not isinstance(placement, list):
        return ["schema: placement must be a list"]
    errors: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    expected = {o.id for o in case.objects}
    capacities = {a.id: a.capacity for a in case.arenas}
    for i, raw in enumerate(placement):
        try:
            row = _mapping(raw, f"placement[{i}]")
            _fields(row, {"id", "arena", "base"}, f"placement[{i}]")
            identifier = _string(row["id"], f"placement[{i}].id")
            _string(row["arena"], f"placement[{i}].arena")
            _integer(row["base"], f"placement[{i}].base")
        except CaseError as error:
            errors.append(f"schema: {error}")
            continue
        if identifier in by_id:
            errors.append(f"identity: duplicate object {identifier}")
        if identifier not in expected:
            errors.append(f"identity: unknown object {identifier}")
        by_id[identifier] = row
    for obj in case.objects:
        row = by_id.get(obj.id)
        if row is None:
            errors.append(f"identity: missing object {obj.id}")
            continue
        if row["arena"] != obj.arena:
            errors.append(f"ownership: {obj.id} cannot change arena {obj.arena}")
        if row["base"] % obj.alignment:
            errors.append(f"alignment: {obj.id} base is not a multiple of {obj.alignment}")
        if row["base"] + obj.size > capacities[obj.arena]:
            errors.append(f"capacity: {obj.id} exceeds arena {obj.arena}")
        if legal_base is not None:
            refusal = legal_base(obj, row["base"])
            if refusal is not None:
                errors.append(refusal)
    for i, left in enumerate(case.objects):
        if left.id not in by_id:
            continue
        for right in case.objects[i + 1:]:
            if right.id not in by_id or left.arena != right.arena:
                continue
            if max(left.start, right.start) >= min(left.reuse, right.reuse):
                continue
            lb, rb = by_id[left.id]["base"], by_id[right.id]["base"]
            if max(lb, rb) < min(lb + left.size, rb + right.size):
                errors.append(f"overlap: {left.id}/{right.id} share bytes before safe reuse")
    return errors


def peak_load(case: Case, arena_id: str) -> int:
    """Charged physical load through safe reuse, independently of chosen bases."""
    if arena_id not in {a.id for a in case.arenas}:
        raise CaseError(f"unknown arena {arena_id}")
    events: dict[int, int] = {}
    for obj in case.objects:
        if obj.arena == arena_id:
            events[obj.start] = events.get(obj.start, 0) + obj.size
            events[obj.reuse] = events.get(obj.reuse, 0) - obj.size
    current = peak = 0
    for time in sorted(events):
        current += events[time]
        peak = max(peak, current)
    return peak


def placement_spans(case: Case, placement: list[dict[str, Any]], *,
                    legal_base: LegalBase | None = None) -> dict[str, int]:
    """Maximum endpoint from each arena origin, not a fungible global capacity."""
    findings = check_placement(case, placement, legal_base=legal_base)
    if findings:
        raise CaseError("invalid placement: " + "; ".join(findings))
    sizes = {o.id: o.size for o in case.objects}
    return {a.id: max((row["base"] + sizes[row["id"]] for row in placement
                       if row["arena"] == a.id), default=0) for a in case.arenas}
