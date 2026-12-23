# SPDX-License-Identifier: Apache-2.0
"""Compare checked peak-byte layouts or measure PyPTO reuse costs separately."""

import argparse
import gzip
import hashlib
import json
import platform
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import arenaplan as ap
from arenaplan.cli import source_identity, unique_object
from arenaplan.reuse import _penalties
from benchmarks import compare, other_planners

REVISION = "a3a3bd161e643c5f86b9a6d52837736477d5d17f"
CORPUS_SHA256 = "32d288581b927bcb2ae584ed0af6394b43820ad614ea54172c23eb5115f63d77"
SCHEMA = "arenaplan-dsa-peak-v1"
PEAK = {"aggregation": "lexicographic", "terms": ["total_peak", "max_peak"]}
SOLVERS = ("first-fit", "local-search", "pypto-structured-search", "tvm-hill-climb", "xla-heap")
TIMEOUT = 15


@dataclass
class Case:
    instance: ap.Instance
    document: dict  # Exactly the input sent to dsa-bench, with a common peak objective.
    source: str
    reuse_penalties: tuple[tuple[str, str, int], ...] = ()

    @property
    def omitted_penalties(self) -> int:
        # The original scorecard and saved reports measure peak bytes only.
        return len(self.reuse_penalties)

    def identity(self):
        return {"source": self.source, "instance_digest": ap.instance_digest(self.instance),
                "omitted_reuse_penalties": self.omitted_penalties}


def _id(value: int) -> str:
    if type(value) is not int or not 0 <= value < 2**32:
        raise ValueError("invalid DSA identifier")
    return str(value)


def _fields(row: dict, *keys: str) -> None:
    if not isinstance(row, dict) or set(row) != set(keys):
        raise ap.UnsupportedError(f"expected exactly {keys}")


def _geometry(doc: dict, source: str) -> Case:
    """Translate the hard constraints of one already pinned PyPTO document."""
    _fields(doc, "schema_version", "profile", "metadata", "problem", "instance")
    if (type(doc["schema_version"]) is not int or doc["schema_version"] != 1
            or doc["profile"] not in ("pypto_hard_v1", "pypto_research_v1")
            or doc["metadata"].get("dsa_rp_edge_policy") not in (None, "hard_v1")):
        raise ap.UnsupportedError("unsupported PyPTO capture or policy")
    problem = doc["problem"].copy()
    costs = problem.pop("cost_model", {"reuse_penalties": []})
    _fields(costs, "reuse_penalties")
    _fields(problem, "buffers", "pools", "constraints", "objective", "pypto_structure")
    if problem["objective"] not in (PEAK, {"aggregation": "lexicographic",
                                         "terms": ["capacity_overflow", "reuse_cost"]}):
        raise ap.UnsupportedError("unrecognized PyPTO objective")
    problem["objective"] = PEAK
    constraints = problem["constraints"]
    _fields(constraints, "separations", "colocations", "temporal_exclusions", "pinned_allocations")
    if any(value != [] for name, value in constraints.items() if name != "separations"):
        raise ap.UnsupportedError("only hard separations are supported")
    conflicts = []
    for edge in constraints["separations"]:
        _fields(edge, "first", "second", "reasons")
        conflicts.append([_id(edge["first"]), _id(edge["second"])])
    pools = []
    for pool in problem["pools"]:
        _fields(pool, "id", "name", "capacity", "reserved_ranges")
        for hole in pool["reserved_ranges"]:
            _fields(hole, "begin", "end")
        pools.append({"id": _id(pool["id"]), "capacity": pool["capacity"],
                      "reserved": [[r["begin"], r["end"]] for r in pool["reserved_ranges"]]})
    buffers = []
    for b in problem["buffers"]:
        _fields(b, "id", "name", "size", "alignment", "live_intervals", "allowed_pools")
        if len(b["allowed_pools"]) != 1 or not b["live_intervals"] or not b["size"]:
            raise ap.UnsupportedError("expected fixed-pool positive buffers with live intervals")
        for span in b["live_intervals"]:
            _fields(span, "lower", "upper")
        buffers.append({"id": _id(b["id"]), "allowed_pools": [_id(b["allowed_pools"][0])],
                        "size": b["size"], "alignment": b["alignment"],
                        "intervals": [[r["lower"], r["upper"]] for r in b["live_intervals"]]})
    inst = ap.parse_instance({"name": doc["instance"], "buffers": buffers,
                              "pools": pools, "conflicts": conflicts})
    weights = []
    for pair in costs["reuse_penalties"]:
        _fields(pair, "first", "second", "cost", "reason")
        weights.append((_id(pair["first"]), _id(pair["second"]), pair["cost"]))
    return Case(inst, dict(doc, problem=problem), source, _penalties(inst, weights))


def _pypto(root: Path) -> list[Case]:
    # Bind names and contents, including excluded soft counterparts, before translation.
    paths = [p.relative_to(root).as_posix() for name in ("pypto", "pypto-lib")
             for p in (root / "benchmarks" / name).rglob("*.json")]
    digest = hashlib.sha256()
    inputs = {}
    for path in sorted(paths):
        data = (root / path).read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
        inputs[path] = data
    if digest.hexdigest() != CORPUS_SHA256:
        raise ValueError(f"expected the complete PyPTO corpus at dsa-solver {REVISION}")
    cases = []
    for path, data in inputs.items():
        doc = json.loads(data, object_pairs_hook=unique_object)
        if doc["metadata"].get("dsa_rp_edge_policy") != "soft_v1":
            cases.append(_geometry(doc, path))
    return cases


def _challenging() -> list[Case]:
    # A structured document gives us the same solution format on both suites.
    cases = []
    for inst, info in other_planners.inputs(None).values():
        buffers = [{"id": i, "name": b.id, "size": b.size, "alignment": b.alignment,
                    "allowed_pools": [0], "live_intervals": [{"lower": start, "upper": end}]}
                   for i, b in enumerate(inst.buffers) for start, end in b.intervals]
        pool, = inst.pools
        problem = {"buffers": buffers, "objective": PEAK,
                   "pools": [{"id": 0, "name": pool.id, "capacity": pool.capacity, "reserved_ranges": []}],
                   "constraints": {"colocations": [], "pinned_allocations": [],
                                   "separations": [], "temporal_exclusions": []}}
        doc = {"schema_version": 1, "instance": inst.name, "profile": "standard_dsa",
               "problem": problem, "metadata": {}}
        cases.append(Case(inst, doc, info["csv"]))
    return cases


def _decode(case: Case, solver: str, solution: dict) -> ap.Placement:
    doc = case.document
    if (any(solution[k] != doc[k] for k in ("schema_version", "instance", "profile"))
            or solution["metadata"]["solver"] != solver):
        raise ValueError("dsa-bench solution identity mismatch")
    # Use numeric keys, never solution array order or diagnostic IR names.
    problem = doc["problem"]
    ids = {_id(b["id"]): orig.id for b, orig in zip(problem["buffers"], case.instance.buffers, strict=True)}
    pools = {_id(p["id"]): orig.id for p, orig in zip(problem["pools"], case.instance.pools, strict=True)}
    return [{"id": ids[_id(row["buffer"])], "pool": pools[_id(row["pool"])], "offset": row["offset"]}
            for row in solution["placements"]]


def _checked(inst: ap.Instance, rows: ap.Placement) -> dict:
    heights = ap.pool_heights(inst, rows)  # Checks every offset against the original constraints.
    return {"status": "fit", "heights": heights, "placement": rows}


def _external(case: Case, exe: Path, solver: str, iterations: int, seed: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        problem, output = Path(tmp, "input.json"), Path(tmp, "solution.json")
        problem.write_text(json.dumps(case.document), encoding="utf-8")
        cmd = [str(exe), "--input", str(problem), "--solution-output", str(output), "--solver",
               solver, "--iterations", str(iterations), "--seed", str(seed)]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT, cwd=tmp)
            if proc.returncode not in (0, 2):
                return {"status": "failed", "detail": proc.stderr[:500].decode(errors="replace")}
            info = json.loads(proc.stdout, object_pairs_hook=unique_object)
            if (info["instance"] != case.instance.name or info["solver"] != solver
                    or info["objective_terms"] != PEAK["terms"]):
                raise ValueError("unexpected dsa-bench report")
            if proc.returncode == 2 and info["status"] in ("unsupported", "best_effort_no_fit", "timeout"):
                return {"status": info["status"], "detail": info.get("diagnostics", [])}
            if proc.returncode or info["status"] != "feasible":
                raise ValueError("unexpected dsa-bench status")
            rows = _decode(case, solver, json.loads(output.read_bytes(), object_pairs_hook=unique_object))
            run = _checked(case.instance, rows)
            if type(info["total_peak"]) is not int or sum(run["heights"].values()) != info["total_peak"]:
                raise ValueError("dsa-bench total disagrees with checked offsets")
            return run
        except subprocess.TimeoutExpired:
            return {"status": "timeout"}
        except (ValueError, KeyError, TypeError, OSError) as error:
            return {"status": "rejected", "detail": str(error)}


def _settings(budget: int, solvers: list[str], iterations: int, seed: int) -> None:
    if (type(budget) is not int or not 0 <= budget < 1 << 63 or type(seed) is not int or seed < 0
            or type(iterations) is not int or iterations < 1 or not isinstance(solvers, list)
            or not all(s in SOLVERS for s in solvers) or len(set(solvers)) != len(solvers)):
        raise ValueError("expected distinct policies, nonnegative seed and work budget, and positive iterations")


def measure(cases: list[Case], budget: int, exe: Path | None, sha: str | None, solvers: list[str],
            iterations: int, seed: int) -> dict:
    _settings(budget, solvers, iterations, seed)
    if exe is not None:
        exe = exe.resolve(strict=True)
        if compare._sha(exe) != sha:
            raise ValueError("dsa-bench SHA-256 mismatch")
    elif solvers or sha is not None:
        raise ValueError("supply --dsa-bench with --dsa-sha256")
    sources = source_identity()
    for filename in ("pypto.py", "compare.py", "challenge.py", "other_planners.py"):
        sources[f"benchmarks/{filename}"] = compare._sha(compare.HERE / filename)
    report = {"schema": SCHEMA, "revision": REVISION, "solvers": solvers, "exe_sha256": sha,
              "work_budget": budget, "replay_budget": 0, "iterations": iterations, "seed": seed, "timeout": TIMEOUT,
              "host": platform.platform(), "python": platform.python_version(),
              "sources": sources, "cases": []}
    for case in cases:
        started = time.perf_counter_ns()
        result = ap.solve(case.instance, auto=True, work_budget=budget, replay_budget=0)
        rows = result["placement"]
        evidence = result["evidence"]
        run = _checked(case.instance, rows) if rows is not None else {"status": evidence["status"]}
        run.update(work=evidence["search_work"], candidate=evidence["selected_candidate"],
                   elapsed_ns=time.perf_counter_ns() - started)
        if run["status"] == "checked infeasible":
            run["proof"] = evidence
        runs = {"ArenaPlan": run}
        for solver in solvers:
            started = time.perf_counter_ns()
            runs[solver] = _external(case, exe, solver, iterations, seed)
            runs[solver]["elapsed_ns"] = time.perf_counter_ns() - started
        for run in runs.values():
            if run["status"] == "fit":
                proof = ap.certify_placement(case.instance, run["placement"], work_budget=0)
                if proof["status"] == "checked optimal":
                    run["proof"] = proof
        report["cases"].append(dict(case.identity(), runs=runs))
    return report


def render(report: dict, cases: list[Case]) -> str:
    """Recompute fits, optima and paired comparisons from checked offsets."""
    solvers = report["solvers"]
    _settings(report["work_budget"], solvers, report["iterations"], report["seed"])
    if (report["schema"] != SCHEMA or report["revision"] != REVISION
            or type(report["replay_budget"]) is not int or report["replay_budget"] != 0):
        raise ValueError("unexpected benchmark schema, source or method")
    counts = {method: Counter() for method in ["ArenaPlan", *solvers]}
    for case, saved in zip(cases, report["cases"], strict=True):
        if (type(saved["omitted_reuse_penalties"]) is not int or any(saved[k] != v for k, v in case.identity().items())
                or saved["runs"].keys() != counts.keys()):
            raise ValueError("case, objective projection or solver mismatch")
        baseline = None
        for method, count in counts.items():
            run = saved["runs"][method]
            status = run["status"]
            if type(run["elapsed_ns"]) is not int or run["elapsed_ns"] < 0:
                raise ValueError("invalid elapsed time")
            if method == "ArenaPlan" and (type(run["work"]) is not int or not 0 <= run["work"] <= report["work_budget"]
                                          or (status == "fit" and not run["work"])):
                raise ValueError("invalid search work")
            if "proof" in run or status == "checked infeasible":
                result = {"placement": run.get("placement"), "evidence": run.get("proof")}
                checked = ap.verify_evidence(case.instance, result, work_budget=0)
                expected = "checked optimal" if status == "fit" else "checked infeasible"
                if (status not in ("fit", "checked infeasible") or checked["status"] != expected
                        or checked["objective"]["mode"] != "global"):
                    raise ValueError("invalid proof or objective")
            if status != "fit":
                allowed = ("unsupported", "best_effort_no_fit", "failed", "timeout", "rejected")
                if status not in (("unknown", "checked infeasible") if method == "ArenaPlan" else allowed) or (
                        "placement" in run or "heights" in run):
                    raise ValueError("unexpected non-result")
                count[status] += 1
                continue
            rows = run["placement"]
            heights = ap.pool_heights(case.instance, rows)
            if run["heights"] != heights or any(type(v) is not int for v in run["heights"].values()):
                raise ValueError("incorrect pool heights")
            count["fit"] += 1
            count["optimal"] += int("proof" in run)
            total = sum(heights.values())
            if method == "ArenaPlan":
                baseline = total
            elif baseline is not None:
                count["smaller" if total < baseline else "larger" if total > baseline else "equal"] += 1
    omitted = sum(case.omitted_penalties for case in cases)
    lines = [f"{len(cases)} instances. Sum of pool heights. Omitted {omitted} reuse penalties.",
             "Only layouts that fit for both planners enter the paired comparison with ArenaPlan.",
             "",
             "| Method | Fits | Proven optimal | Smaller | Equal | Larger | Other outcomes |",
             "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for method, count in counts.items():
        paired = "— | — | —" if method == "ArenaPlan" else f"{count['smaller']} | {count['equal']} | {count['larger']}"
        other = ", ".join(f"{k} {count[k]}" for k in sorted(count)
                          if k not in ("fit", "optimal", "smaller", "equal", "larger"))
        lines.append(f"| {method} | {count['fit']} | {count['optimal']} | {paired} | {other} |")
    return "\n".join(lines)


def _read(path: Path) -> dict:
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    return json.loads(data, object_pairs_hook=unique_object)


def _write(path: Path, report: dict) -> None:
    data = (json.dumps(report, indent=1) + "\n").encode()
    path.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)


def reuse_table(report: dict, cases: list[Case], budget: int = 1000) -> str:
    """Recheck saved baselines, then optimize weights under four explicit ceilings."""
    render(report, cases)  # Validate identities, layouts, heights and proof receipts.
    selected = [(case, saved["runs"]["ArenaPlan"]) for case, saved in zip(cases, report["cases"], strict=True)
                if case.reuse_penalties]
    fits = [(case, run) for case, run in selected if run["status"] == "fit"]
    infeasible = sum(run["status"] == "checked infeasible" for _, run in selected)
    lines = [f"{len(selected)} cases with reuse penalties. {infeasible} checked infeasible, {len(fits)} fit.",
             f"The fits contain {sum(len(case.reuse_penalties) for case, _ in fits)} weighted pairs.",
             "Costs count weighted same-pool byte overlaps. No device latency was measured.", "",
             "| Extra bytes allowed per pool | Lower cost | Higher cost | Original cost | New cost | Added bytes |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for slack in (0, 4096, 8192, None):
        lower = higher = original = total = extra = 0
        for case, run in fits:
            inst, weights = case.instance, case.reuse_penalties
            start = ap.reuse_cost(inst, run["placement"], weights)
            limits = {p.id: p.capacity if slack is None else min(p.capacity, run["heights"][p.id] + slack)
                      for p in inst.pools}
            result = ap.solve(inst, candidates=[run["placement"]], auto=True, work_budget=budget,
                              mode="limited", pool_limits=limits, reuse_penalties=weights)
            receipt = ap.verify_evidence(inst, result, work_budget=0)
            cost = ap.reuse_cost(inst, result["placement"], weights)
            if (receipt["status"] not in ("checked feasible", "checked optimal")
                    or receipt["objective"]["pool_limits"] != limits or result["evidence"]["reuse"]["cost"] != cost):
                raise ValueError("reuse result failed independent checks")
            original += start
            total += cost
            lower += cost < start
            higher += cost > start
            extra += sum(receipt["pool_heights"].values()) - sum(run["heights"].values())
        label = "Physical capacity" if slack is None else f"{slack:,}"
        lines.append(f"| {label} | {lower} | {higher} | {original} | {total} | {extra:,} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("measure")
    reuse = actions.add_parser("reuse", help="rescore the original pairs under checked pool limits")
    reuse.add_argument("file", type=Path, help="saved PyPTO peak-byte report")
    reuse.add_argument("--source", type=Path, required=True, help="pinned dsa-solver checkout")
    reuse.add_argument("--work-budget", type=int, default=1000)
    for cmd in (run, actions.add_parser("table")):
        cmd.add_argument("file", type=Path, help="JSON report, optionally compressed as .json.gz")
        cmd.add_argument("--source", type=Path, help="pinned dsa-solver checkout for PyPTO, omit for A–K")
    run.add_argument("--work-budget", type=int, help="ArenaPlan steps (1000 for PyPTO, 100000 for A–K)")
    run.add_argument("--dsa-bench", type=Path)
    run.add_argument("--dsa-sha256")
    run.add_argument("--solver", action="append", choices=SOLVERS, help="repeat to select dsa-bench policies")
    run.add_argument("--iterations", type=int, default=1000)
    run.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    cases = _pypto(args.source) if args.source else _challenging()
    if args.action == "table":
        print(render(_read(args.file), cases))
        return
    if args.action == "reuse":
        print(reuse_table(_read(args.file), cases, args.work_budget))
        return
    budget = args.work_budget if args.work_budget is not None else (1000 if args.source else 100000)
    solvers = args.solver or (["local-search"] if args.dsa_bench else [])
    try:
        _settings(budget, solvers, args.iterations, args.seed)
    except ValueError as error:
        parser.error(str(error))
    report = measure(cases, budget, args.dsa_bench, args.dsa_sha256, solvers, args.iterations, args.seed)
    print(render(report, cases))
    _write(args.file, report)


if __name__ == "__main__":
    main()
