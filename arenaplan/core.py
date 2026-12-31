# SPDX-License-Identifier: Apache-2.0
"""Portable offline placement with an independently checked retained baseline.

Addresses are pool-relative bytes. Lifetimes are unions of half-open intervals;
explicit conflicts add coexistence obligations. Empty intervals express a pure
conflict graph. Direct aliases constrain views into a root buffer, not ownership
or safe device completion. Every such upstream fact remains a supplied assumption.

The checker never calls search. Optional exact evidence uses independently
computed lower bounds or bounded Cartesian replay over integer placements.
An unfinished enumeration leaves the requested claim unknown.
"""

import hashlib
import itertools
import json
from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from math import gcd
from typing import Any

lazy from .holdfast import CheckoutCandidate

MAX_INTEGER = (1 << 63) - 1
CHECKER_VERSION = "portable-memory-checker-v2"
CLAIM_VERSION = "arenaplan-claim-v2"
_GUARANTEES = frozendict({
    "baseline": "selected pool heights <= checked retained baseline in every pool",
    "total-only": "individual pools may grow only for a strictly smaller total than the checked baseline",
})
_BASELINE_FIELDS = frozenset({"baseline_placement", "baseline_pool_heights", "non_regression"})
MODEL = "fixed-byte-extents-half-open-unions-direct-aliases-v1"


class PlannerError(ValueError):
    """Malformed input cannot become a placement claim."""


class UnsupportedError(PlannerError):
    """An unmodeled constraint must not disappear during conversion."""


@dataclass(frozen=True)
class Pool:
    id: str
    capacity: int
    reserved: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Buffer:
    id: str
    size: int
    alignment: int
    intervals: tuple[tuple[int, int], ...]
    allowed_pools: tuple[str, ...]
    fixed_pool: str | None = None
    fixed_offset: int | None = None
    alias_of: str | None = None
    alias_offset: int = 0


@dataclass(frozen=True)
class Instance:
    name: str
    pools: tuple[Pool, ...]
    buffers: tuple[Buffer, ...]
    conflicts: tuple[tuple[str, str], ...] = ()
    assumptions: tuple[str, ...] = ()


type Placement = list[dict[str, Any]]
type Candidate = Placement | Callable[[Instance], Placement]


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlannerError(f"{label}: expected an object with string keys")
    for key in value:
        if not isinstance(key, str):
            raise PlannerError(f"{label}: expected an object with string keys")
    return value


def _fields(row: dict[str, Any], required: set[str], optional: set[str], label: str) -> None:
    keys = set(row)
    if unsupported := keys - required - optional:
        raise UnsupportedError(f"{label}: unsupported fields {sorted(unsupported)}")
    if missing := required - keys:
        raise PlannerError(f"{label}: missing fields {sorted(missing)}")


def _sequence(value: object, label: str) -> list[Any] | tuple[Any, ...]:
    if not isinstance(value, (list, tuple)):
        raise PlannerError(f"{label}: expected a list")
    return value


def _text(value: object, label: str) -> str:
    # A str subclass can carry mutable attributes or override equality.
    if type(value) is not str and isinstance(value, str):
        value = str.__str__(value)
    if not isinstance(value, str) or not value.strip():
        raise PlannerError(f"{label}: expected a nonempty string")
    return value


def _number(value: object, label: str, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= MAX_INTEGER:
        raise PlannerError(f"{label}: expected an integer in [{minimum}, {MAX_INTEGER}]")
    return value


def _ranges(value: object, label: str, maximum: int = MAX_INTEGER) -> tuple[tuple[int, int], ...]:
    result = []
    for raw in _sequence(value, label):
        pair = _sequence(raw, label)
        if len(pair) != 2:
            raise PlannerError(f"{label}: expected interval pairs")
        start, end = _number(pair[0], label), _number(pair[1], label)
        if not start < end <= maximum:
            raise PlannerError(f"{label}: require 0 <= start < end <= {maximum}")
        # The validated pair contains only exact ints. A one-range tuple
        # can be shared even across snapshots without sharing mutable state.
        if type(value) is tuple and len(value) == 1 and type(pair) is tuple:
            return value
        result.append((start, end))
    if len(result) <= 1:
        return tuple(result)
    # Canonicalize overlapping/adjacent ranges without changing their byte/time set.
    merged: list[tuple[int, int]] = []
    for start, end in sorted(result):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(merged)


def parse_instance(raw: object) -> Instance:
    """Validate every constraint and detach all input containers from the caller."""
    data = _mapping(raw, "instance")
    _fields(data, {"name", "pools", "buffers"}, {"conflicts", "assumptions"}, "instance")
    return _parse(data, snapshot=False)


def _parse(data: dict[str, Any], *, snapshot: bool) -> Instance:
    # A snapshot has a known field schema, but *all* field values are
    # untrusted. Rebuild the records directly, without an asdict deep copy.
    name = _text(data["name"], "name")
    pools = []
    for raw_pool in _sequence(data["pools"], "pools"):
        if snapshot:
            row = vars(raw_pool)
        else:
            row = _mapping(raw_pool, "pool")
            _fields(row, {"id", "capacity"}, {"reserved"}, "pool")
        capacity = _number(row["capacity"], "capacity")
        pools.append(Pool(_text(row["id"], "pool.id"), capacity,
                          _ranges(row.get("reserved", ()), "reserved", capacity)))
    pool_ids = {p.id for p in pools}
    if not pools or len(pool_ids) != len(pools):
        raise PlannerError("pools: require nonempty unique identities")
    buffers = []
    for raw_buffer in _sequence(data["buffers"], "buffers"):
        if snapshot:
            row = vars(raw_buffer)
        else:
            row = _mapping(raw_buffer, "buffer")
            _fields(row, {"id", "size", "allowed_pools"},
                    {"alignment", "intervals", "fixed_pool", "fixed_offset", "alias_of", "alias_offset"},
                    "buffer")
        identifier = _text(row["id"], "buffer.id")
        choices = _sequence(row["allowed_pools"], "allowed_pools")
        if len(choices) == 1:
            only = _text(choices[0], "allowed_pools")
            allowed = choices if type(choices) is tuple and only is choices[0] else (only,)
            valid = only in pool_ids
        else:
            allowed = tuple(_text(p, "allowed_pools") for p in choices)
            allowed_ids = set(allowed)
            valid = bool(allowed) and len(allowed_ids) == len(allowed) and allowed_ids <= pool_ids
        if not valid:
            raise PlannerError(f"{identifier}: allowed_pools must name unique known pools")
        fixed_pool = row.get("fixed_pool")
        if fixed_pool is not None:
            fixed_pool = _text(fixed_pool, "fixed_pool")
            if fixed_pool not in allowed:
                raise PlannerError(f"{identifier}: fixed_pool must be allowed")
        fixed_offset = row.get("fixed_offset")
        if fixed_offset is not None:
            fixed_offset = _number(fixed_offset, "fixed_offset")
        alias_of = row.get("alias_of")
        if alias_of is not None:
            alias_of = _text(alias_of, "alias_of")
        alias_offset = _number(row.get("alias_offset", 0), "alias_offset")
        if alias_of is None and alias_offset:
            raise PlannerError(f"{identifier}: alias_offset requires alias_of")
        buffers.append(Buffer(identifier, _number(row["size"], "size"),
                              _number(row.get("alignment", 1), "alignment", 1),
                              _ranges(row.get("intervals", ()), "intervals"), allowed,
                              fixed_pool, fixed_offset, alias_of, alias_offset))
    by_id = {b.id: b for b in buffers}
    if len(by_id) != len(buffers):
        raise PlannerError("buffers: duplicate identity")
    for buffer in buffers:
        if buffer.alias_of is None:
            continue
        root = by_id.get(buffer.alias_of)
        if root is None or root.id == buffer.id:
            raise PlannerError(f"{buffer.id}: alias root is missing or self-referential")
        if root.alias_of is not None:
            raise UnsupportedError("alias chains: flatten the view relation explicitly")
        if buffer.alias_offset + buffer.size > root.size:
            raise PlannerError(f"{buffer.id}: alias view exceeds root extent")
    conflicts = set()
    for raw_pair in _sequence(data.get("conflicts", ()), "conflicts"):
        pair = _sequence(raw_pair, "conflict")
        if len(pair) != 2:
            raise PlannerError("conflicts: expected pairs of known buffer identities")
        pair = (_text(pair[0], "conflict"), _text(pair[1], "conflict"))
        if pair[0] not in by_id or pair[1] not in by_id:
            raise PlannerError("conflicts: expected pairs of known buffer identities")
        if pair[0] == pair[1]:
            raise PlannerError("conflicts: self-conflict")
        if (by_id[pair[0]].alias_of or pair[0]) == (by_id[pair[1]].alias_of or pair[1]):
            raise PlannerError("conflicts: explicitly conflicting aliases are contradictory")
        conflicts.add(tuple(sorted(pair)))
    assumptions = tuple(_text(a, "assumption")
                        for a in _sequence(data.get("assumptions", ()), "assumptions"))
    return Instance(name, tuple(pools), tuple(buffers), tuple(sorted(conflicts)), assumptions)


def _snapshot(instance: Instance) -> Instance:
    # Frozen dataclasses can still be constructed incorrectly or deliberately modified
    # through object.__setattr__. Revalidate and detach at each public trust boundary.
    if not isinstance(instance, Instance):
        raise PlannerError("expected an Instance from parse_instance")
    # Retain the full schema check for subclasses and hand-built instances
    # containing other record types. Never reuse a caller's frozen objects.
    if (type(instance) is Instance and vars(instance).keys() >= Instance.__dataclass_fields__.keys()
            and type(instance.pools) is tuple and type(instance.buffers) is tuple
            and all(type(p) is Pool and vars(p).keys() >= Pool.__dataclass_fields__.keys()
                    for p in instance.pools)
            and all(type(b) is Buffer and vars(b).keys() >= Buffer.__dataclass_fields__.keys()
                    for b in instance.buffers)):
        return _parse(vars(instance), snapshot=True)
    try:
        return parse_instance(asdict(instance))
    except AttributeError as error:
        raise PlannerError("incomplete instance record") from error


def instance_digest(instance: Instance) -> str:
    return _digest(_snapshot(instance))


def _digest(instance: Instance) -> str:
    # Only freshly validated records reach here. Encode their fields directly
    # with the same canonical JSON as asdict, avoiding a second object graph.
    data = json.dumps(instance, default=vars, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _disjoint_during_use(events: list[tuple[int, bool, int, int]]) -> bool:
    """Sweep one pool in time. Release before acquire at equal ticks.

    The tree stores the largest active byte end under each node, indexed
    by start address. Before inserting [left, right), check all starts
    strictly below right for an end strictly above left. Active starts
    remain unique until the first overlap, so release can clear its leaf.
    """
    events.sort()
    # For small active sets, maintain disjoint spans in address order.
    # Only the two neighbors can overlap the next acquisition. Bound the
    # cost of list shifts and restart with the tree for wide live sets.
    active: list[tuple[int, int]] = []
    for _, acquire, left, right in events:
        i = bisect_left(active, (left,))
        if not acquire:
            active.pop(i)
        elif (i and active[i - 1][1] > left) or (i < len(active) and active[i][0] < right):
            return False
        elif len(active) >= 128:
            break
        else:
            active.insert(i, (left, right))
    else:
        return True
    points = sorted({address for _, _, left, right in events for address in (left, right)})
    width = 1 << (len(points) - 1).bit_length()
    leaf = {address: width + i for i, address in enumerate(points)}
    ends = [0] * (2 * width)
    for _, acquire, left, right in events:
        if acquire:
            # Each left sibling along this path covers part of [0, right).
            node = leaf[right]
            while node > 1:
                if node % 2 and ends[node - 1] > left:
                    return False
                node //= 2
        node = leaf[left]
        ends[node] = right if acquire else 0
        while node > 1:
            node //= 2
            ends[node] = max(ends[2 * node], ends[2 * node + 1])
    return True


def _disjoint(instance: Instance, by_id: dict[str, dict[str, Any]]) -> bool:
    """Fast success only. The pairwise path handles aliases and diagnostics."""
    events: dict[str, list[tuple[int, bool, int, int]]] = {}
    spans = {}
    has_conflicts = bool(instance.conflicts)
    has_aliases = any(b.alias_of is not None and b.size for b in instance.buffers)
    if not has_aliases:
        for buffer in instance.buffers:
            if not buffer.size:
                continue
            row = by_id[buffer.id]
            pool, start = row["pool"], row["offset"]
            end = start + buffer.size
            if has_conflicts:
                spans[buffer.id] = pool, start, end
            queue = events.setdefault(pool, [])
            for begin, finish in buffer.intervals:
                queue.append((begin, True, start, end))
                queue.append((finish, False, start, end))
    else:
        family_members: dict[str, list[Buffer]] = {}
        for buffer in instance.buffers:
            if not buffer.size:
                continue
            if has_conflicts:
                row = by_id[buffer.id]
                start = row["offset"]
                spans[buffer.id] = row["pool"], start, start + buffer.size
            root_id = buffer.alias_of or buffer.id
            family_members.setdefault(root_id, []).append(buffer)
        for root_id, members in family_members.items():
            row = by_id[root_id]
            pool, start = row["pool"], row["offset"]
            root = next(b for b in members if b.id == root_id)
            end = start + root.size
            queue = events.setdefault(pool, [])
            if len(members) == 1:
                for begin, finish in root.intervals:
                    queue.append((begin, True, start, end))
                    queue.append((finish, False, start, end))
            else:
                merged: list[tuple[int, int]] = []
                intervals = [*member.intervals for member in members]
                intervals.sort()
                for begin, finish in intervals:
                    if merged and begin <= merged[-1][1]:
                        if finish > merged[-1][1]:
                            merged[-1] = (merged[-1][0], finish)
                    else:
                        merged.append((begin, finish))
                for begin, finish in merged:
                    queue.append((begin, True, start, end))
                    queue.append((finish, False, start, end))
    for left, right in instance.conflicts:
        if left in spans and right in spans:
            p, a, b = spans[left]
            q, c, d = spans[right]
            if p == q and a < d and c < b:
                return False
    return all(_disjoint_during_use(queue) for queue in events.values())


def check_placement(instance: Instance, placement: object) -> list[str]:
    """Independent feasibility decision; never trust candidate extents or heights."""
    return _check_placement(_snapshot(instance), placement, canonical=[])


def _check_placement(instance: Instance, placement: object, *, canonical: Placement | None = None) -> list[str]:
    """Check on the owned snapshot. Optionally retain the exact rows checked."""
    if not isinstance(placement, list):
        return ["schema: placement must be a list"]
    errors: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    buffers = {b.id: b for b in instance.buffers}
    pools = {p.id: p for p in instance.pools}
    for raw in placement:
        try:
            row = _mapping(raw, "placement")
            if len(row) != 3 or "id" not in row or "pool" not in row or "offset" not in row:
                _fields(row, {"id", "pool", "offset"}, set(), "placement")
            identifier = _text(row["id"], "placement.id")
            pool = _text(row["pool"], "placement.pool")
            offset = _number(row["offset"], "placement.offset")
        except PlannerError as error:
            errors.append(f"schema: {error}")
            continue
        if identifier in by_id:
            errors.append(f"identity: duplicate {identifier}")
        if identifier not in buffers:
            errors.append(f"identity: unknown {identifier}")
        # Never iterate an external proposal again to obtain its coordinates.
        by_id[identifier] = row if canonical is None else {"id": identifier, "pool": pool, "offset": offset}
    for buffer in instance.buffers:
        row = by_id.get(buffer.id)
        if row is None:
            errors.append(f"identity: missing {buffer.id}")
            continue
        pool, offset = row["pool"], row["offset"]
        if pool not in buffer.allowed_pools or (buffer.fixed_pool is not None and pool != buffer.fixed_pool):
            errors.append(f"pool: illegal assignment for {buffer.id}")
        if offset % buffer.alignment:
            errors.append(f"alignment: {buffer.id}")
        if buffer.fixed_offset is not None and offset != buffer.fixed_offset:
            errors.append(f"fixed-offset: {buffer.id}")
        if pool not in pools or offset + buffer.size > pools[pool].capacity:
            errors.append(f"capacity: {buffer.id}")
        if pool in pools and buffer.size and pools[pool].reserved and any(
                max(offset, start) < min(offset + buffer.size, end)
                for start, end in pools[pool].reserved):
            errors.append(f"reserved: {buffer.id}")
        if buffer.alias_of is not None and buffer.alias_of in by_id:
            root = by_id[buffer.alias_of]
            if pool != root["pool"] or offset != root["offset"] + buffer.alias_offset:
                errors.append(f"alias: {buffer.id}")
    # For large layouts avoid scanning every pair when nothing overlaps.
    # Even a permitted overlap within a family takes the full path below.
    if not errors and len(instance.buffers) >= 16 and _disjoint(instance, by_id):
        if canonical is not None:
            canonical.extend(by_id[b.id] for b in instance.buffers)
        return []
    conflicts = set(instance.conflicts)
    placed = (b for b in instance.buffers if b.size and b.id in by_id)
    for left, right in itertools.combinations(placed, 2):
        if (left.alias_of or left.id) == (right.alias_of or right.id):
            continue
        lrow, rrow = by_id[left.id], by_id[right.id]
        if lrow["pool"] != rrow["pool"]:
            continue
        if (lrow["offset"] < rrow["offset"] + right.size
                and rrow["offset"] < lrow["offset"] + left.size
                and _coexist(left, right, conflicts)):
            errors.append(f"overlap: {left.id}/{right.id}")
    if not errors and canonical is not None:
        canonical.extend(by_id[b.id] for b in instance.buffers)
    return errors


def pool_heights(instance: Instance, placement: object) -> dict[str, int]:
    """Extent objective, including reserved regions; zero-sized views charge no bytes."""
    return _checked_rows(_snapshot(instance), placement)[1]


def _checked_rows(instance: Instance, placement: object) -> tuple[Placement, dict[str, int]]:
    """Keep external rows and measured extents bound to the same check."""
    rows: Placement = []
    findings = _check_placement(instance, placement, canonical=rows)
    if findings:
        raise PlannerError("invalid placement: " + "; ".join(findings))
    return rows, _extents(instance, rows)


def _extents(instance: Instance, placement: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Measure a placement that has passed the checker on this snapshot."""
    heights = {p.id: max((end for _, end in p.reserved), default=0) for p in instance.pools}
    sizes = {b.id: b.size for b in instance.buffers}
    for row in placement:
        size = sizes[row["id"]]
        if size:
            heights[row["pool"]] = max(heights[row["pool"]], row["offset"] + size)
    return heights


def _key(placement: Placement, heights: dict[str, int]) -> tuple[int, tuple[tuple[str, int], ...]]:
    """Rank a checked, input-ordered layout by total extent and then coordinates."""
    return sum(heights.values()), tuple((r["pool"], r["offset"]) for r in placement)


def _limits(instance: Instance, limits: object) -> dict[str, int]:
    if limits is None:
        return {p.id: p.capacity for p in instance.pools}
    row = _mapping(limits, "pool_limits")
    if set(row) != {p.id for p in instance.pools}:
        raise PlannerError("pool_limits: exactly one limit for every pool is required")
    result = {p.id: _number(row[p.id], "pool_limit") for p in instance.pools}
    if any(result[p.id] > p.capacity for p in instance.pools):
        raise PlannerError("pool_limits exceed capacity")
    return result


def _domains(instance: Instance, limits: dict[str, int]) -> Iterator[Placement]:
    """Complete product without materializing address ranges or Cartesian tuples.

    A legal placement's pool occurs in allowed_pools and its nonnegative aligned
    base occurs in this range (or the fixed singleton). Alias constraints are
    checked after enumeration. Zero-size offsets range over full pool capacity:
    the extent objective places no bound on their observable address.
    """
    buffers = instance.buffers
    capacities = {p.id: p.capacity for p in instance.pools}
    # Filter empty domains before the pool Cartesian product. Otherwise P^N
    # impossible pool combinations could be traversed without yielding one tuple
    # and therefore without consuming the caller's deterministic replay budget.
    pool_options = []
    for buffer in buffers:
        minimum = buffer.fixed_offset or 0
        choices = []
        for pool in buffer.allowed_pools:
            maximum = (limits[pool] if buffer.size else capacities[pool]) - buffer.size
            if buffer.fixed_pool in (None, pool) and minimum <= maximum:
                choices.append(pool)
        pool_options.append(tuple(choices))
    # Count directly in byte offsets. The last buffer advances fastest and
    # fixed offsets have a single value, even when the checker rejects it.
    digits = range(len(buffers) - 1, -1, -1)
    for pool_choices in itertools.product(*pool_options):
        offsets = [b.fixed_offset or 0 for b in buffers]
        maxima = [b.fixed_offset if b.fixed_offset is not None else
                  (limits[p] if b.size else capacities[p]) - b.size
                  for b, p in zip(buffers, pool_choices, strict=True)]
        while True:
            yield [{"id": b.id, "pool": p, "offset": offset}
                   for b, p, offset in zip(buffers, pool_choices, offsets, strict=True)]
            for i in digits:
                offsets[i] += buffers[i].alignment
                if offsets[i] <= maxima[i]:
                    break
                offsets[i] = buffers[i].fixed_offset or 0
            else:
                break


def _receipt(instance: Instance, status: str, placement: Placement | None,
             limits: dict[str, int], *, mode: str | None = None, digest: str | None = None,
             checked_heights: dict[str, int] | None = None, **extra: object) -> dict[str, Any]:
    """Describe an already checked placement on the operation's private snapshot."""
    if mode is None:
        mode = "global" if limits == _limits(instance, None) else "limited"
    if placement is not None and checked_heights is None:
        checked_heights = _extents(instance, placement)
    return {"status": status, "claim_version": CLAIM_VERSION, "instance_digest": digest or _digest(instance),
            "model": MODEL, "checker_version": CHECKER_VERSION,
            "objective": {"metric": "sum-pool-extents-in-bytes", "pool_limits": dict(limits), "mode": mode,
                          "scope": "legal layouts satisfying the stated componentwise pool limits",
                          "includes": "buffer extents, alignment holes, reserved regions",
                          "excludes": "host search memory, runtime metadata not supplied as buffers or reservations"},
            "assumptions": ["sizes and coexistence describe all execution paths and late access",
                            "direct aliases denote authorized views of the same backing storage",
                            "offsets do not change source behavior or device completion",
                            *instance.assumptions],
            "proof_endpoint": ("independent finite-model lower bound or complete Cartesian replay; "
                               "no proof of Python implementation, source or target refinement"
                               if status in {"checked optimal", "checked infeasible"} else
                               "independent Python feasibility checker; no source or target refinement"),
            "pool_heights": checked_heights,
            **extra}


def _coexist(left: Buffer, right: Buffer, conflicts: set[tuple[str, str]]) -> bool:
    if (left.id, right.id) in conflicts or (right.id, left.id) in conflicts:
        return True
    # Parsed time ranges are sorted disjoint unions. Skip exhausted
    # ranges once, even for long alternating lifetimes.
    j = 0
    for start, end in left.intervals:
        while j < len(right.intervals) and right.intervals[j][1] <= start:
            j += 1
        if j == len(right.intervals):
            return False
        if right.intervals[j][0] < end:
            return True
    return False


def _check_demand(members: list[Buffer], conflicts: set[tuple[str, str]],
                  tick: int | None, names: object) -> list[Buffer]:
    """Check a proposed witness using only the original eligible roots."""
    by_id = {b.id: b for b in members}
    selected = []
    for name in _sequence(names, "demand witness"):
        root = by_id.pop(_text(name, "buffer id"), None)
        if root is None:
            raise PlannerError("duplicate or ineligible demand witness")
        selected.append(root)
    if tick is not None:
        _number(tick, "demand tick")
        if not all(any(a <= tick < b for a, b in root.intervals) for root in selected):
            raise PlannerError("inactive demand witness")
    elif not all(_coexist(a, b, conflicts) for a, b in itertools.combinations(selected, 2)):
        raise PlannerError("demand witness is not a clique")
    return selected


def _disjoint_roots(roots: list[Buffer], conflicts: set[tuple[str, str]],
                    target: int) -> tuple[int | None, list[Buffer]]:
    """Witness disjoint byte demand without consulting search or candidate offsets."""
    events: dict[int, int] = {}
    for root in roots:
        for start, end in root.intervals:
            events[start] = events.get(start, 0) + root.size
            events[end] = events.get(end, 0) - root.size
    # Apply starts and ends at the same instant together. Recover the actual
    # witness at that tick so the bound charges only demonstrably live roots.
    live = peak = 0
    tick = None
    for time in sorted(events):
        live += events[time]
        if live > peak:
            peak, tick = live, time
    active = [b for b in roots if tick is not None and any(s <= tick < e for s, e in b.intervals)]
    if (peak >= target or len(active) == len(roots)
            or (not conflicts and all(len(b.intervals) == 1 for b in roots))):
        # Pairwise intersecting single intervals share a common tick.
        return tick, active

    # Pairwise coexistence suffices even if there is no single common tick.
    clique: list[Buffer] = []
    for root in sorted(roots, key=lambda b: (-b.size, b.id)):
        if all(_coexist(root, other, conflicts) for other in clique):
            clique.append(root)
    weight = sum(b.size for b in clique)
    if max(weight, peak) < target:
        from ._clique import improve

        names = improve(roots, conflicts, max(weight, peak), target)
        if names:
            # Discovery has no proof authority, even at first issuance.
            try:
                return None, _check_demand(roots, conflicts, None, names)
            except PlannerError:
                pass
    if weight > peak:
        return None, clique
    return tick, active


def _needs_packing(roots: list[Buffer] | tuple[Buffer, ...], pool: Pool) -> bool:
    """Skip loading the packing solver when every order fits without padding."""
    if not roots:
        return False
    if pool.reserved:
        return True
    # Every prefix sum is a multiple of the sizes' greatest common divisor.
    unit = gcd(*(b.size for b in roots))
    return any(b.fixed_offset is not None or unit % b.alignment != 0 for b in roots)


def _aligned_extent(selected: list[Buffer], pool: Pool, packing: str) -> int:
    """Recompute a packing bound on already checked, mutually disjoint roots."""
    if packing == "grid-v1" and selected:
        grid = gcd(*(b.alignment for b in selected))
        rounded = [((b.size + grid - 1) // grid) * grid for b in selected]
        # Only the last root in address order can omit its trailing padding.
        return sum(rounded) - max(r - b.size for r, b in zip(rounded, selected, strict=True))
    if packing != "subset-v1" or not 1 <= len(selected) <= 14 or len(pool.reserved) > 16:
        raise PlannerError("unsupported packing witness")
    # Enumerate all address orders by extending reachable prefixes. A smaller
    # prefix end dominates a larger one even with fixed spans and reservations.
    blocks = list(pool.reserved)
    free = []
    for b in selected:
        if b.fixed_offset is None:
            free.append(b)
        else:
            blocks.append((b.fixed_offset, b.fixed_offset + b.size))
    blocks.sort()
    sizes = [b.size for b in free]
    aligns = [b.alignment for b in free]
    full = (1 << len(free)) - 1
    ends = [None] * (1 << len(free))
    ends[0] = 0
    for mask, end in enumerate(ends):
        rem = full ^ mask
        while rem:
            bit = rem & -rem
            rem ^= bit
            index = bit.bit_length() - 1
            size = sizes[index]
            align = aligns[index]
            start = end + (-end % align)
            for left, right in blocks:
                if start + size <= left:
                    break
                if start < right:
                    start = right + (-right % align)
            after = start + size
            new = mask | bit
            if ends[new] is None or after < ends[new]:
                ends[new] = after
    return max(ends[-1], max((e for _, e in blocks), default=0))


def _lower_bound_certificate(instance: Instance, heights: dict[str, int],
                             replay: dict[str, Any] | None = None, *,
                             overflow: bool = False) -> dict[str, Any] | None:
    """Meet a placement's heights or strictly exceed a declared ceiling."""
    lower = {p.id: max((end for _, end in p.reserved), default=0) for p in instance.pools}
    forced: dict[str, list[Buffer]] = {p.id: [] for p in instance.pools}
    roots: list[Buffer] = []
    for b in instance.buffers:
        if not b.size:
            continue
        pool = b.fixed_pool or (b.allowed_pools[0] if len(b.allowed_pools) == 1 else None)
        if pool is not None:
            lower[pool] = max(lower[pool], (b.fixed_offset or 0) + b.size)
        # A live view need not occupy the whole root, and two views may
        # overlap. Use views only for the individual extent bound above.
        if b.alias_of is None:
            roots.append(b)
            if pool is not None:
                forced[pool].append(b)
    if not overflow and lower == heights:
        return {"method": "independent-forced-extent-lower-bound", "pool_lower_bounds": lower}

    conflicts = set(instance.conflicts)
    pools = {p.id: p for p in instance.pools}
    reserved = {p.id: sum(end - start for start, end in p.reserved) for p in instance.pools}
    # Replay the saved witnesses directly. A future change to discovery
    # order or budget must not invalidate a valid proof.
    saved = {}
    if replay is not None:
        for entry in _sequence(replay.get("witnesses"), "witnesses"):
            row = _mapping(entry, "demand witness")
            saved[row["pool"]] = row

    def witness(pool: str | None, members: list[Buffer], reserved_bytes: int, floor: int,
                target: int) -> dict[str, Any]:
        required = target + 1 if overflow else target
        packing = None
        if replay is not None:
            tick = saved[pool]["tick"]
            selected = _check_demand(members, conflicts, tick, saved[pool]["buffers"])
            packing = saved[pool].get("packing")
        elif floor >= required:
            tick, selected = None, []
        else:
            tick, selected = _disjoint_roots(members, conflicts, required - reserved_bytes)
        bound = max(floor, reserved_bytes + sum(b.size for b in selected))
        if (pool is not None and replay is None and bound < required
                and _needs_packing(members, pools[pool])):
            from ._packing import discover

            proposal = discover(members, pools[pool], bound, target=required,
                                clique=selected if tick is None else None)
            if proposal is not None:
                _, tick, group, packing = proposal
                selected = _check_demand(members, conflicts, tick, [b.id for b in group])
        row = {"pool": pool, "tick": tick, "buffers": [b.id for b in selected],
               "reserved_bytes": reserved_bytes}
        if packing is not None:
            if pool is None:
                raise PlannerError("a packing witness needs a forced pool")
            # Reserved bytes can occupy padding, so do not add them to a grid bound.
            bound = max(floor, reserved_bytes + sum(b.size for b in selected),
                        _aligned_extent(selected, pools[pool], packing))
            row["packing"] = packing
        return {**row, "lower_bound": bound}

    def certificate(rows: list[dict[str, Any]]) -> dict[str, Any]:
        method = "independent-demand-overflow" if overflow else "independent-demand-lower-bound"
        if any("packing" in row for row in rows):
            method += "-aligned-v1"
        return {"method": method, "witnesses": rows}

    # One overloaded pool, or more unavoidable demand than all ceilings
    # together, rules out a fit. Equality alone can never prove overflow.
    if overflow:
        for pool, members in forced.items():
            if replay is None or pool in saved:
                row = witness(pool, members, reserved[pool], lower[pool], heights[pool])
                if row["lower_bound"] > heights[pool]:
                    return certificate([row])
        if len(instance.pools) > 1 and (replay is None or None in saved):
            total = sum(heights.values())
            row = witness(None, roots, sum(reserved.values()), 0, total)
            if row["lower_bound"] > total:
                return certificate([row])
        return None

    # Each pool may peak at a different tick. Never infer a forced pool
    # from the candidate assignment. All reservations are disjoint from
    # every buffer, but their largest endpoint may include usable holes.
    if None not in saved:
        witnesses = []
        for pool, members in forced.items():
            row = witness(pool, members, reserved[pool], lower[pool], heights[pool])
            if row["lower_bound"] != heights[pool]:
                break
            witnesses.append(row)
        else:
            return certificate(witnesses)
    if len(instance.pools) > 1 and (replay is None or None in saved):
        # A single clique can span pools. Its bytes plus the reserved bytes
        # bound the sum, even when every root may move between pools.
        total = sum(heights.values())
        row = witness(None, roots, sum(reserved.values()), 0, total)
        if row["lower_bound"] == total:
            return certificate([row])
    return None


def certify_placement(instance: Instance, placement: Placement | None, *,
                      pool_limits: object = None, work_budget: int = 100000) -> dict[str, Any]:
    """Independently exclude every better layout, or every layout for infeasibility.

    The result's checked optimal status is relative to its explicit pool limits.
    No solver-reported search completeness is trusted. Work counts complete tuples;
    this keeps memory bounded and makes cutoff/output independent of wall time.
    """
    instance = _snapshot(instance)
    budget = _number(work_budget, "work_budget")
    limits = _limits(instance, pool_limits)
    heights = None
    if placement is not None:
        canonical = []
        findings = _check_placement(instance, placement, canonical=canonical)
        if findings:
            return _receipt(instance, "unknown", None, limits, findings=findings, replay_work=0)
        placement = canonical
        heights = _extents(instance, placement)
        if any(h > limits[p] for p, h in heights.items()):
            return _receipt(instance, "unknown", None, limits,
                            findings=["candidate exceeds stated pool limits"], replay_work=0)
    return _certify_checked(instance, placement, heights, limits, budget)


def _certify_checked(instance: Instance, placement: Placement | None, heights: dict[str, int] | None,
                     limits: dict[str, int], budget: int, method: str | None = None, *,
                     digest: str | None = None) -> dict[str, Any]:
    # A saved Cartesian claim retains its original replay method and budget
    # semantics even when a newer lower bound would now prove the same optimum.
    if method != "complete-cartesian-replay":
        certificate = (_lower_bound_certificate(instance, heights) if heights is not None else
                       _lower_bound_certificate(instance, limits, overflow=True))
        if certificate is None and len(instance.pools) > 1 and method is None:
            from ._pool_bounds import lower_bound, verify_bound

            target = sum(heights.values()) if heights is not None else sum(limits.values()) + 1
            proposal = lower_bound(instance, limits=limits, target=target, minimum=target - 1)
            if proposal is not None:
                value = verify_bound(instance, proposal, limits=limits)
                if value is not None and (value == target if heights is not None else value >= target):
                    certificate = proposal
        if certificate is not None:
            status = "checked optimal" if placement is not None else "checked infeasible"
            return _receipt(instance, status, placement, limits, replay_work=0,
                            certificate=certificate, digest=digest)
        if method is not None:
            raise PlannerError("certificate mismatch")
    bound = sum(heights.values()) if heights is not None else None
    work = 0
    for candidate in _domains(instance, limits):
        if work >= budget:
            return _receipt(instance, "unknown", placement, limits, replay_work=work,
                            reason="replay budget exhausted", digest=digest)
        work += 1
        if _check_placement(instance, candidate):
            continue
        heights = _extents(instance, candidate)
        if any(h > limits[p] for p, h in heights.items()):
            continue
        if bound is None or sum(heights.values()) < bound:
            return _receipt(instance, "unknown", placement, limits, replay_work=work,
                            reason="counterexample to requested certificate", counterexample=candidate,
                            digest=digest)
    status = "checked optimal" if placement is not None else "checked infeasible"
    return _receipt(instance, status, placement, limits, replay_work=work,
                    certificate={"method": "complete-cartesian-replay", "strict_objective_bound": bound},
                    digest=digest)


def _baseline(placement: Placement, heights: dict[str, int], mode: str) -> dict[str, Any]:
    return {"baseline_placement": placement, "baseline_pool_heights": dict(heights),
            "non_regression": _GUARANTEES[mode]}


def _regresses_without_savings(heights: dict[str, int], original: dict[str, int]) -> bool:
    return (any(height > original[pool] for pool, height in heights.items())
            and sum(heights.values()) >= sum(original.values()))


def _same_json(left: object, right: object) -> bool:
    # Numeric equality alone identifies true, 1 and 1.0 in Python.
    if type(left) is not type(right):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_json(v, right[k]) for k, v in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def verify_evidence(instance: Instance, result: object, *, work_budget: int = 100000) -> dict[str, Any]:
    """Recheck the claim and its scope. A digest cannot authenticate a producer."""
    instance = _snapshot(instance)
    budget = _number(work_budget, "work_budget")
    try:
        return _verify(instance, _mapping(result, "result"), budget)
    except (PlannerError, TypeError, KeyError) as error:
        return {"status": "unknown", "findings": [f"malformed evidence: {error}"]}


def _verify(instance: Instance, data: dict[str, Any], budget: int) -> dict[str, Any]:
    evidence = _mapping(data.get("evidence"), "evidence")
    legacy = evidence.get("checker_version") == "portable-memory-checker-v1" and "claim_version" not in evidence
    if evidence.get("model") != MODEL or not (legacy or (
            evidence.get("checker_version") == CHECKER_VERSION and evidence.get("claim_version") == CLAIM_VERSION)):
        return {"status": "unsupported", "findings": ["claim, checker or model version mismatch"]}
    digest = _digest(instance)
    if evidence.get("instance_digest") != digest:
        raise PlannerError("instance digest mismatch")
    status = evidence.get("status")
    if status not in ("checked feasible", "checked optimal", "checked infeasible"):
        raise PlannerError("result makes no checked claim")
    placement = data["placement"]
    objective = _mapping(evidence.get("objective"), "objective")
    # Never interpret a missing or null limit map as full capacities during replay.
    limits = _limits(instance, _mapping(objective.get("pool_limits"), "pool_limits"))
    capacities = _limits(instance, None)
    if legacy:
        # v1 planner reports (including solve) retained their first layout.
        retained = bool((_BASELINE_FIELDS | {"search_budget", "baseline_search_work"}) & evidence.keys())
        mode = "baseline" if retained else ("global" if limits == capacities else "limited")
    else:
        mode = objective.get("mode")
    if (mode not in ("baseline", "total-only", "global", "limited")
            or (mode in ("global", "total-only") and limits != capacities)):
        raise PlannerError("invalid objective mode or global limits")
    expected = _receipt(instance, status, None, limits, mode=mode, digest=digest)
    if legacy:
        expected["objective"].pop("mode")
    if objective != expected["objective"]:
        return {"status": "unsupported", "findings": ["objective mismatch"]}
    for key in ("assumptions", "proof_endpoint"):
        if evidence.get(key) != expected[key]:
            raise PlannerError(f"{key} mismatch")

    scope = {}
    if mode in _GUARANTEES:
        if status == "checked infeasible" or evidence.get("non_regression") != _GUARANTEES[mode]:
            raise PlannerError("invalid baseline non-regression claim")
        baseline, original = _checked_rows(instance, evidence.get("baseline_placement"))
        if ((mode == "baseline" and original != limits)
                or not _same_json(original, evidence.get("baseline_pool_heights"))):
            raise PlannerError("baseline height or limit mismatch")
        scope = _baseline(baseline, original, mode)
    elif _BASELINE_FIELDS & evidence.keys():
        raise PlannerError("standalone result carries baseline fields")

    if status == "checked infeasible":
        if "certification" in evidence or placement is not None or evidence["pool_heights"] is not None:
            raise PlannerError("infeasible result carries a placement or heights")
        heights = None
    else:
        placement, heights = _checked_rows(instance, placement)
        if not _same_json(heights, evidence.get("pool_heights")) or any(h > limits[p] for p, h in heights.items()):
            raise PlannerError("height or pool-limit mismatch")
        if mode == "total-only" and _regresses_without_savings(heights, original):
            raise PlannerError("pool growth requires a strictly smaller total")
    if "certification" in evidence:
        # A nested attempt records the same witness under the same numerical
        # limits. Validate its binding without performing a second enumeration.
        attempt = _mapping(evidence["certification"], "certification")
        nested_status = "checked optimal" if status == "checked optimal" else "unknown"
        header = _receipt(instance, nested_status, None, limits, digest=digest)
        header["pool_heights"] = heights
        if legacy:
            header.pop("claim_version")
            header["checker_version"] = evidence["checker_version"]
            header["objective"].pop("mode")
        if (any(not _same_json(attempt.get(k), v) for k, v in header.items())
                or _BASELINE_FIELDS & attempt.keys()
                or ("certificate" in attempt) != ("certificate" in evidence)
                or not _same_json(attempt.get("certificate"), evidence.get("certificate"))):
            raise PlannerError("inconsistent certification")
    if status == "checked feasible":
        if "certificate" in evidence:
            raise PlannerError("feasibility result carries an exact certificate")
        return _receipt(instance, status, placement, limits, mode=mode, digest=digest, **scope)

    certificate = _mapping(evidence.get("certificate"), "certificate")
    method = _text(certificate.get("method"), "certificate.method")
    if method in ("independent-pool-ticks-v1", "independent-pool-dp-v1"):
        from ._pool_bounds import verify_bound

        value = verify_bound(instance, certificate, limits=limits)
        if value is None or (value <= sum(limits.values()) if heights is None else value != sum(heights.values())):
            raise PlannerError("insufficient pool bound")
        checked = _receipt(instance, status, placement, limits, replay_work=0, certificate=certificate, digest=digest)
    elif method.removesuffix("-aligned-v1") in ("independent-demand-lower-bound", "independent-demand-overflow"):
        overflow = method.removesuffix("-aligned-v1") == "independent-demand-overflow"
        if overflow != (heights is None):
            raise PlannerError("demand certificate and placement disagree")
        verified = _lower_bound_certificate(instance, limits if overflow else heights,
                                             certificate, overflow=overflow)
        if verified is None:
            raise PlannerError("insufficient demand bound")
        checked = _receipt(instance, status, placement, limits, replay_work=0, certificate=verified, digest=digest)
    else:
        checked = _certify_checked(instance, placement, heights, limits, budget, method)
    if checked["status"] == status and not _same_json(checked["certificate"], evidence["certificate"]):
        raise PlannerError("certificate mismatch")
    checked["objective"]["mode"] = mode
    checked.update(scope)
    if placement is not None and checked["status"] == "unknown":
        # The requested optimum remains unverified. Keep the checked witness
        # separately so consumers cannot confuse this with a successful replay.
        checked["feasible_placement"] = placement
    return checked


def plan(instance: Instance, baseline: object, *, candidates: Iterable[Candidate] = (),
         work_budget: int | None = None, certify: bool = False, replay_budget: int = 100000,
         auto: bool | None = None, idealloc: Candidate | None = None,
         allow_pool_regression: bool = False, reuse_penalties: object = None) -> dict[str, Any]:
    """Keep the checked baseline's per-pool ceilings unless explicitly waived.

    With allow_pool_regression=True a pool may grow up to its capacity only
    for a strictly smaller sum. All placement constraints still apply.
    Optional callbacks run only after baseline validation and bound their own
    resources. With a positive work budget, strategies are automatic by
    default. Omit the budget and options to check the baseline alone.
    Supplied reuse penalties break byte ties and trigger bounded refinement.
    """
    if type(allow_pool_regression) is not bool:
        raise PlannerError("allow_pool_regression must be a boolean")
    mode = "total-only" if allow_pool_regression else "baseline"
    instance = _snapshot(instance)
    if work_budget is None:
        work_budget = 100000 if auto or reuse_penalties else 0
    _number(work_budget, "work_budget")
    if auto is None:
        auto = work_budget > 0
    _number(replay_budget, "replay_budget")
    retained: Placement = []
    findings = _check_placement(instance, baseline, canonical=retained)
    if findings:
        return {"placement": None, "evidence": _receipt(
            instance, "unknown", None, _limits(instance, None), mode=mode,
            reason="invalid baseline refused", findings=findings, search_work=0)}
    limits = _limits(instance, None) if allow_pool_regression else _extents(instance, retained)
    return _optimize(instance, mode, limits, retained,
                     candidates, work_budget, certify, replay_budget, auto, idealloc, reuse_penalties)


def solve(instance: Instance, *, mode: str = "global", pool_limits: object = None,
          work_budget: int = 100000, certify: bool = False, replay_budget: int = 100000,
          auto: bool = True, idealloc: Candidate | None = None,
          candidates: Iterable[Candidate] = (), reuse_penalties: object = None) -> dict[str, Any]:
    """Search full capacities or explicit limits. Optional callbacks bound their own resources.

    Search selects strategies automatically. Set auto=False to spend the
    budget on first fit and exact tie resolution instead.
    Supplied reuse penalties break byte ties under global search. With explicit
    limits, favor lower penalty within the ceilings. Proofs cover bytes only.
    """
    instance = _snapshot(instance)
    _number(work_budget, "work_budget")
    _number(replay_budget, "replay_budget")
    if mode not in ("global", "limited") or (mode == "limited") != (pool_limits is not None):
        raise PlannerError("solve requires global mode or limited mode with explicit pool_limits")
    return _optimize(instance, mode, _limits(instance, pool_limits), None, candidates,
                     work_budget, certify, replay_budget, auto, idealloc, reuse_penalties)


def _optimize(instance: Instance, mode: str, limits: dict[str, int], retained: Placement | None,
              candidates: Iterable[Candidate], budget: int, certify: bool, replay_budget: int,
              auto: bool, idealloc: Candidate | None, reuse_penalties: object) -> dict[str, Any]:
    from . import _search, reuse
    from .structure import TwoStackCandidate

    digest = _digest(instance)
    selected = retained
    original = _extents(instance, retained) if mode == "total-only" else limits
    selected_heights = original
    winner = "baseline" if retained is not None else None
    rejected: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []
    penalties = reuse._penalties(instance, reuse_penalties)
    if penalties:
        buffers = {b.id: b for b in instance.buffers}

    def rank(rows: Placement, heights: dict[str, int]) -> tuple:
        total, locations = _key(rows, heights)
        if not penalties:
            return total, locations
        cost = sum(w for _, _, w in reuse._active(buffers, rows, penalties))
        return (cost, total, locations) if mode == "limited" else (total, cost, locations)

    def reject(record: dict[str, Any], findings: list[str]) -> None:
        record.update(status="rejected", findings=findings)
        rejected.append({"candidate": record["candidate"], "findings": findings})

    native_subset = native_finite = None

    def consider(label: str, generator: Candidate, work: int = 1, *, internal: bool = False) -> None:
        nonlocal selected, selected_heights, winner, native_subset, native_finite
        record: dict[str, Any] = {"candidate": label, "eligible": True, "work": work}
        attempts.append(record)
        try:
            if internal and type(generator) is TwoStackCandidate:
                # The built-in constructor runs this same checker on our
                # snapshot. Keep its checked rows in input order for ranking.
                canonical, heights = generator._from_snapshot(instance, digest)
            else:
                if label == "holdfast-native" and type(generator) is CheckoutCandidate:
                    from .holdfast import load_native

                    native = load_native(generator.root)
                    native_subset = native.subset
                    native_finite = native.finite
                    candidate = native(_snapshot(instance))
                elif callable(generator):
                    candidate = generator(instance if internal else _snapshot(instance))
                else:
                    candidate = generator
                if candidate is None:
                    reject(record, ["no complete placement found"])
                    return
                canonical = []
                findings = _check_placement(instance, candidate, canonical=canonical)
                if findings:
                    reject(record, findings)
                    return
                heights = _extents(instance, canonical)
            record["pool_heights"] = heights
            if any(h > limits[p] for p, h in heights.items()):
                reject(record, ["componentwise pool regression" if mode == "baseline" else "pool limit exceeded"])
                return
            if mode == "total-only" and _regresses_without_savings(heights, original):
                reject(record, ["pool growth requires a strictly smaller total"])
                return
            record["status"] = "checked feasible"
            if selected is None or rank(canonical, heights) < rank(selected, selected_heights):
                selected, selected_heights, winner = canonical, heights, label
        except Exception as error:  # A failed optional producer cannot erase the incumbent.
            reject(record, [f"generator failed: {type(error).__name__}: {error}"])
            if isinstance(error, UnsupportedError):
                record.update(eligible=False, status="unsupported")
        finally:
            if isinstance(generator, TwoStackCandidate):
                record["details"] = generator.last_evidence
            elif not internal and callable(generator):
                from .idealloc import IdeallocCandidate

                if isinstance(generator, IdeallocCandidate):
                    record["details"] = generator.last_evidence

    try:
        for i, generator in enumerate(candidates):
            if isinstance(generator, CheckoutCandidate):
                consider("holdfast-native" if generator.native else "holdfast", generator)
            else:
                consider(str(i), generator)
    except Exception as error:
        rejected.append({"candidate": "iterator", "findings": [f"iterator failed: {type(error).__name__}"]})

    work = 0
    if budget:
        consider("greedy", lambda model: _search.greedy(model, dict(limits)), internal=True)
        work += 1
    elif auto:
        attempts.append({"candidate": "greedy", "eligible": True, "work": 0, "status": "disabled by budget"})
    if auto:
        if budget:
            consider("two-stack", TwoStackCandidate(max_objects=512), internal=True)
        else:
            attempts.append({"candidate": "two-stack", "eligible": None, "work": 0, "status": "disabled by budget"})
    if idealloc is not None:
        consider("idealloc", idealloc)
    elif auto:
        attempts.append({"candidate": "idealloc", "eligible": False, "work": 0,
                         "status": "not configured"})
    complete = False
    if budget:
        def subset(group: list[Buffer], pool: Pool) -> int:
            nonlocal native_subset
            from ._packing import _subset

            if native_subset is not None:
                try:
                    return native_subset(group, pool)
                except Exception as error:
                    rejected.append({"candidate": "holdfast-subset", "findings": [str(error)]})
                    native_subset = None
            return _subset(group, pool)

        def finite(*args):
            from . import _finite

            try:
                return _finite.propose(*args, native=native_finite)
            except Exception as error:
                rejected.append({"candidate": "holdfast-finite", "findings": [str(error)]})
                return _finite.propose(*args)

        search = _search.exact(instance, limits, selected, budget - work, stop_at_bound=auto,
                               finite=finite if native_finite is not None else None,
                               subset=subset if native_subset is not None else None,
                               tie_limits=original if mode == "total-only" else None)
        complete = search.complete
        work += search.work
        if search.placement is not None and search.placement is not selected:
            consider(search.producer, search.placement, search.work)
        else:
            attempts.append({"candidate": "exact", "eligible": True, "work": search.work,
                             "status": ("cost bound reached" if search.at_bound else
                                        "no improvement" if complete or work < budget else "budget exhausted")})
        if search.contour_work:
            attempts[-1]["contour_work"] = search.contour_work
        if search.strategies:
            attempts[-1]["strategies"] = search.strategies
        if search.at_bound:
            attempts[-1]["cost_bound_reached"] = True
        if search.lower_bound is not None:
            attempts[-1]["lower_bound"] = search.lower_bound
        attempts[-1]["complete"] = complete
    elif auto:
        attempts.append({"candidate": "exact", "eligible": True, "work": 0, "status": "disabled by budget"})
    diagnostics = {"search_work": work, "search_budget": budget, "search_complete": complete,
                   "candidates": attempts, "selected_candidate": winner, "rejected": rejected}
    if selected is None:
        if complete:
            # Require a checked overflow witness or independent exhaustive replay.
            evidence = _certify_checked(instance, None, None, limits, replay_budget, digest=digest)
            evidence["objective"]["mode"] = mode
            evidence.update(diagnostics)
        else:
            reason = "search budget exhausted" if work >= budget else "no fit in bounded automatic passes"
            evidence = _receipt(instance, "unknown", None, limits, mode=mode, reason=reason, **diagnostics)
        return {"placement": None, "evidence": evidence}

    if penalties:
        ceilings = limits if mode == "limited" else selected_heights
        refined, info = reuse._refine(instance, selected, penalties, ceilings, min(4 * budget, 16384))
        if refined is not selected:
            consider("reuse", refined, info["work"], internal=True)
            diagnostics["selected_candidate"] = winner
        diagnostics["reuse"] = info
    scope = _baseline(retained, original, mode) if retained is not None else {}
    evidence = _receipt(instance, "checked feasible", selected, limits, mode=mode, digest=digest,
                        checked_heights=selected_heights.copy(), **scope, **diagnostics)
    if certify:
        attempt = _certify_checked(instance, selected, selected_heights, limits, replay_budget, digest=digest)
        evidence["certification"] = attempt
        if attempt["status"] == "checked optimal":
            for key in ("status", "certificate", "proof_endpoint"):
                evidence[key] = attempt[key]
    return {"placement": selected, "evidence": evidence}
