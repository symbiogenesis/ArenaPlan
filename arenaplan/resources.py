# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Resource-aware contracts for already placed, bounded component slots.

Logical byte credits alone do not promise a suitably shaped free extent. This
checker therefore requires the independent fixed-placement checker as well as
the resource ledger. Credits return at safe reuse, never at lexical release.
Every operation's elapsed upper bound is a caller obligation, including device
wait, scheduling and cleanup; no event count is reported as measured time.

The strong/weak specification pattern is inspired by Verified Sequential
Malloc/Free; its bin allocator, VST proofs and runtime mechanisms are not imported.
The accompanying HoldFast model proves the credit arithmetic and duration bound.
Correspondence with HoldFast source and this Python implementation remains open.
"""

from typing import Any

from arenaplan import _decisions, contracts
from arenaplan import core as planner
from arenaplan.contracts import _digest

SCHEMA = "memory-resource-contract-v1"
ASSUMPTIONS = (
    "The fixed slot placement and its overhead tail are physically backed before activation.",
    "No more than the declared request slots execute simultaneously, with no cross-slot borrowing.",
    "Step bounds cover elapsed service, blocking, preemption and completion delay in the stated unit.",
    "Every terminal path returns its obligations through the checked reuse barrier.",
    "Charged sizes and overhead include target metadata, padding and capability representation costs.",
    "Credit and duration theorems are mathematical models; Python, source and target refinement remain open.",
)


class ResourceError(ValueError):
    """Malformed or unplaced resource input cannot establish guaranteed success."""


def required_credit(events: list[tuple[str, int]]) -> int:
    """Exact minimum initial logical credit; refunds are supplied protocol facts."""
    required = 0
    for kind, amount in reversed(events):
        if type(amount) is not int or amount < 0 or kind not in {"take", "return"}:
            raise ResourceError("invalid credit event")
        required = _decisions.RequiredBefore(kind == "take", amount, required)
    return required


def run_credit(events: list[tuple[str, int]], initial: int) -> int | None:
    """Independent forward credit execution; insufficient credit returns failure."""
    if type(initial) is not int or initial < 0:
        raise ResourceError("initial credit must be a natural number")
    credit = initial
    for kind, amount in events:
        if type(amount) is not int or amount < 0 or kind not in {"take", "return"}:
            raise ResourceError("invalid credit event")
        result = _decisions.CreditStep(kind == "take", amount, credit)
        if result == 0:
            return None
        credit = result - 1
    return credit


def _amounts(raw: object, names: set[str], where: str) -> dict[str, int]:
    values = contracts._object(raw, where)
    if set(values) != names:
        raise ResourceError(f"{where}: values must name every pool exactly once")
    return {key: contracts._nat(value, where) for key, value in values.items()}


def analyze_resources(raw: object, *, max_work: int = 1000000) -> dict[str, Any]:
    """Check prepaid budgets and bound release request/start through safe reuse.

    Required fields: schema, contract, placement, reserved_bytes, overhead_bytes,
    step_bounds, reuse_deadline, time_unit. Only assumptions is optional. Byte maps
    name every pool. Step bounds name exactly the operations present in the paths.
    All quantities fit the portable signed-64 range; limits refuse partial output.
    The deadline includes the release operation itself through barrier completion.
    """
    limits = contracts.Limits(max_expansion_work=contracts._nat(max_work, "max_work", 1))
    source = contracts._snapshot(raw, limits, contracts._ExpansionBudget(max_work))
    contracts._fields(source, {"schema", "contract", "placement", "reserved_bytes",
                               "overhead_bytes", "step_bounds", "reuse_deadline", "time_unit"},
                      {"assumptions"}, "resource contract")
    if source["schema"] != SCHEMA:
        raise ResourceError("unsupported resource contract schema")
    extraction = contracts.extract_contract(source["contract"], max_expansion_work=max_work)
    instance = planner.parse_instance(extraction["instance"])
    placement_errors = planner.check_placement(instance, source["placement"])
    if placement_errors:
        raise ResourceError("fixed placement rejected: " + "; ".join(placement_errors))
    placement = source["placement"]
    pool_ids = {pool.id for pool in instance.pools}
    reserved = _amounts(source["reserved_bytes"], pool_ids, "reserved_bytes")
    overhead = _amounts(source["overhead_bytes"], pool_ids, "overhead_bytes")
    deadline = contracts._nat(source["reuse_deadline"], "reuse_deadline")
    unit = contracts._name(source["time_unit"], "time_unit")
    assumptions = [contracts._name(s, "assumption")
                   for s in contracts._list(source.get("assumptions", []), "assumptions")]
    paths = extraction["evidence"]["paths"]
    operations = {*path["operations"] for path in paths}
    raw_bounds = contracts._object(source["step_bounds"], "step_bounds")
    if set(raw_bounds) != operations:
        raise ResourceError("step_bounds must name every used operation exactly once")
    bounds = {op: contracts._nat(value, f"step_bounds.{op}") for op, value in raw_bounds.items()}
    heights = planner.pool_heights(instance, placement)
    positioned = {row["id"]: row for row in placement}
    buffers = {buffer.id: buffer for buffer in instance.buffers}
    slots = extraction["evidence"]["slots"]
    if len(pool_ids) * slots > max_work:
        raise contracts.UnsupportedContractError("resource pool-slot product exceeds max_work")
    slot_peaks = {pool_id: [0] * slots for pool_id in sorted(pool_ids)}
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    work = maximum_release = 0
    for index, path in enumerate(paths):
        costs = [bounds[op] for op in path["operations"]]
        prefixes = [0]
        for cost in costs:
            prefixes.append(contracts._nat(prefixes[-1] + cost, "path elapsed bound"))
        releases = []
        for lease in path["leases"]:
            release_bound = prefixes[lease["barrier"] + 1] - prefixes[lease["release"]]
            maximum_release = max(maximum_release, release_bound)
            releases.append({**lease, "elapsed_bound": release_bound,
                             "clock_origin": "release request/start of release operation",
                             "clock_end": "reuse barrier completion",
                             "step_bounds": costs[lease["release"]:lease["barrier"] + 1]})
            if not _decisions.WithinDeadline(prefixes[lease["release"]], prefixes[lease["barrier"] + 1], deadline):
                errors.append(f"path {index}, {lease['object']}: reuse bound {release_bound} exceeds {deadline}")
        meters = []
        for slot in range(slots):
            for pool_id, peaks in slot_peaks.items():
                work += 1
                if work > max_work:
                    raise contracts.UnsupportedContractError("resource path-pool-slot product exceeds max_work")
                events: list[tuple[int, str, int, str]] = []
                for serial, lease in enumerate(path["leases"]):
                    work += 1
                    if work > max_work:
                        raise contracts.UnsupportedContractError("resource metering exceeds max_work")
                    ident = f"{lease['object']}@{slot}"
                    if positioned[ident]["pool"] != pool_id:
                        continue
                    size = buffers[ident].size
                    ticket = f"{ident}#{serial}"
                    events.extend(((lease["acquire"], "take", size, ticket),
                                   (lease["barrier"], "return", size, ticket)))
                events.sort()
                # Keep identity accounting separate from logical credit arithmetic.
                held: dict[str, int] = {}
                peak = used = 0
                for _, kind, amount, ticket in events:
                    if kind == "take":
                        if ticket in held:
                            raise ResourceError("duplicate metering obligation")
                        held[ticket] = amount
                        used += amount
                        peak = max(peak, used)
                    else:
                        if held.pop(ticket, None) != amount:
                            raise ResourceError("missing or mismatched metering obligation")
                        used -= amount
                if held or used:
                    raise ResourceError("a terminal metering obligation was discarded")
                credit_events = [(kind, amount) for _, kind, amount, _ in events]
                required = required_credit(credit_events)
                if required != peak or run_credit(credit_events, required) != required:
                    raise ResourceError("independent credit and occupancy computations disagree")
                peaks[slot] = max(peaks[slot], required)
                meters.append({"pool": pool_id, "slot": slot, "required_credit": required,
                               "events": [{"step": step, "kind": kind, "bytes": amount,
                                           "ticket": ticket} for step, kind, amount, ticket in events]})
        rows.append({"path": index, "outcome": path["outcome"], "elapsed_bound": prefixes[-1],
                     "releases": releases, "meters": meters})
    pools = []
    for pool in instance.pools:
        footprint = contracts._nat(heights[pool.id] + overhead[pool.id], "backed footprint")
        credits = slot_peaks[pool.id]
        peak = contracts._nat(overhead[pool.id] + sum(credits), "independent-slot occupancy")
        findings = _decisions.BudgetFindings(footprint, peak, reserved[pool.id], pool.capacity)
        if findings & 1:
            errors.append(f"{pool.id}: checked layout plus overhead does not fit its reserved physical budget")
        if findings & 2:
            errors.append(f"{pool.id}: simultaneous request-slot credits exceed the reserved budget")
        pools.append({"pool": pool.id, "reserved_bytes": reserved[pool.id],
                      "layout_span": heights[pool.id], "overhead_bytes": overhead[pool.id],
                      "backed_footprint": footprint, "occupancy_bound": peak,
                      "slot_credits": credits})
    return {"schema": SCHEMA, "status": "refused resource contract" if errors else "checked resource contract",
            "errors": errors, "scope": "conditional guaranteed success for checked fixed request slots",
            "input_sha256": _digest(source), "contract_sha256": extraction["evidence"]["contract_sha256"],
            "placement_sha256": _digest(placement), "instance_sha256": planner.instance_digest(instance),
            "time_unit": unit, "reuse_deadline": deadline, "maximum_release_bound": maximum_release,
            "pools": pools, "paths": rows, "work": work,
            "assumptions": [*extraction["instance"]["assumptions"], *ASSUMPTIONS, *assumptions],
            "proof_endpoints": ["MemoryPlannerResources.required_credit_exact",
                                "MemoryPlannerResources.credit_conservation",
                                "MemoryPlannerResources.release_deadline_sound"]}


def replay_resources(raw: object, report: object) -> list[str]:
    try:
        expected = analyze_resources(raw)
        matches = _digest(expected) == _digest(report)
    except (TypeError, ValueError) as exc:
        return [str(exc)]
    return [] if matches else ["resource report differs from deterministic replay"]


def emit_resource_certificate(raw: object, *, max_work: int = 1000000) -> str:
    """Emit kernel-replayable finite credit and deadline facts from fresh analysis.

    This is an optional host artifact: no compiler is invoked and no target code
    consumes the text. Hashes bind its normalized source/report; the finite facts
    do not prove that source extraction or the supplied timing bounds are sound.
    """
    return _render_certificates(analyze_resources(raw, max_work=max_work))["rocq_source"]


def emit_holdfast_certificate(raw: object, *, max_work: int = 1000000) -> str:
    """Emit a finite HoldFast client for fresh backing, credit and deadline checks."""
    return _render_certificates(analyze_resources(raw, max_work=max_work))["holdfast_source"]


def _render_certificates(report: dict[str, Any]) -> dict[str, str]:
    """Render only the fresh analysis produced by the library or CLI entry point."""
    if report["errors"]:
        raise ResourceError("cannot certify a refused resource contract")
    identity = f"Input SHA256: {report['input_sha256']}; report SHA256: {_digest(report)}."
    client = ["// SPDX-License-Identifier: Apache-2.0", f"// {identity}",
              "module ResourceClient;", "import MemoryPlannerResources;"]
    lines = ["(* SPDX-License-Identifier: Apache-2.0 *)",
             f"(* {identity} *)",
             "(* Finite credit/deadline replay; source and target refinement are assumptions. *)",
             "From Stdlib Require Import List NArith.", "Require Import MemoryPlannerResources.",
             "Import ListNotations.", "Local Open Scope N_scope."]
    for index, pool in enumerate(report["pools"]):
        credits = list(map(str, pool["slot_credits"]))
        overhead, reserved = pool["overhead_bytes"], pool["reserved_bytes"]
        client.extend([f"public theorem backing_{index}()",
                       f"    ensures {pool['layout_span']} + {overhead} <= {reserved} &&",
                       f"        Sum(Items({', '.join(credits)})) + {overhead} <= {reserved}",
                       "    proof by Steps(Reduce(), Logic());"])
        lines.extend([f"Example backing_{index} : {pool['layout_span']} + {overhead} <= {reserved} /\\",
                      f"  fold_right N.add {overhead} [{'; '.join(credits)}] <= {reserved}.",
                      "Proof. split; apply N.leb_le; vm_compute; reflexivity. Qed."])
    serial = 0
    for path in report["paths"]:
        for meter in path["meters"]:
            events = [("Take" if e["kind"] == "take" else "Return", e["bytes"]) for e in meter["events"]]
            amount = meter["required_credit"]
            calls = ", ".join(f"{op}({n})" for op, n in events)
            client.extend([f"public definition List<CreditEvent> events_{serial}() => Items({calls});",
                           f"public theorem credit_{serial}()",
                           f"    ensures required_credit(events_{serial}()) == {amount} &&",
                           f"        run_credit(events_{serial}(), {amount}) == Some({amount})",
                           "    proof by Evaluate();"])
            actions = "; ".join(f"{op} {n}" for op, n in events)
            lines.extend([f"Definition events_{serial} : list CreditEvent := [{actions}].",
                          f"Example credit_{serial} : required_credit events_{serial} = {amount} /\\",
                          f"  run_credit events_{serial} {amount} = Some {amount}.",
                          "Proof. split; vm_compute; reflexivity. Qed."])
            serial += 1
        for release in path["releases"]:
            costs = list(map(str, release["step_bounds"]))
            client.extend([f"public theorem deadline_{serial}()",
                           f"    ensures sum_ticks(Items({', '.join(costs)})) <= {report['reuse_deadline']}",
                           "    proof by Steps(Reduce(), Arithmetic());"])
            lines.extend([f"Example deadline_{serial} : sum_ticks [{'; '.join(costs)}] <= {report['reuse_deadline']}.",
                          "Proof. apply N.leb_le. vm_compute. reflexivity. Qed."])
            serial += 1
    return {"holdfast_source": "\n".join(client) + "\n", "rocq_source": "\n".join(lines) + "\n"}


def demo_resources(*, compact: bool = False) -> dict[str, Any]:
    """Build the four-slot example in bytes, optionally with tiny fixture sizes."""
    contract = contracts.demo_contract()
    unit = 1 if compact else 1024 * 1024
    if compact:
        contract["name"] = "four-slot-byte-example"
        contract["pools"][0]["capacity"] = 28
        for obj, size in zip(contract["objects"], (4, 3), strict=True):
            obj.update(size=size, alignment=1)
    extraction = contracts.extract_contract(contract)
    operations = {*path["operations"] for path in extraction["evidence"]["paths"]}
    costs = dict.fromkeys(operations, 1)
    costs.update(complete=4, sweep=2, scrub=2)
    placement = [{"id": f"{name}@{slot}", "pool": "scratch", "offset": slot * 4 * unit}
                 for slot in range(4) for name in ("phase-a", "phase-b")]
    overhead = 1 if compact else 64
    return {"schema": SCHEMA, "contract": contract, "placement": placement,
            "reserved_bytes": {"scratch": 16 * unit + overhead},
            "overhead_bytes": {"scratch": overhead}, "step_bounds": costs,
            "reuse_deadline": 11, "time_unit": "synthetic admitted elapsed ticks"}
