# SPDX-License-Identifier: Apache-2.0
"""Compare checked ArenaPlan and optional SuperMalloc layouts on pinned single-pool problems."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

import arenaplan as ap
from arenaplan.supermalloc import SUPER_SHA256, VERSION, _require_version, _solve
from benchmarks import challenge, compare, other_planners

SCHEMA = "arenaplan-omnimalloc-v1"
INPUTS = compare.HERE / "omnimalloc_inputs.json"
INPUTS_SHA256 = "785b964dda2f33e6ef8669004453bd8a8e8d0097b24fda68554c67dcb5b2b4fe"
GROUPS = {
    "pinwheel": [("pinwheel", n, s) for n in (65, 129, 257, 513) for s in (42, 43, 44)],
    "holdout": [("pinwheel", n, s) for n in (65, 129, 257) for s in (45, 46, 47)],
    "tiling": [("tiling", n, 42) for n in (64, 128, 256, 512)],
}
SUITES = (*GROUPS, "challenge", "all")


def _generated(label: str, tiles: list) -> ap.Instance:
    # Preserve the generator's input order. Verify the construction separately.
    buffers = [{"id": str(i), "intervals": [[s, e]], "size": size, "allowed_pools": ["arena"]}
               for i, (s, e, size, _) in enumerate(tiles)]
    inst = ap.parse_instance({"name": label, "pools": [{"id": "arena", "capacity": challenge.CAPACITY}],
                              "buffers": buffers})
    heights = ap.pool_heights(inst, _rows(inst, [tile[3] for tile in tiles]))
    if heights["arena"] != challenge.CAPACITY or compare.live_bound(inst) != challenge.CAPACITY:
        raise ValueError(f"{label} lacks a checked construction at the live peak")
    return inst


def generate() -> bytes:
    """Regenerate the pinned fixtures with the optional package."""
    _require_version()
    from omnimalloc.benchmark.sources.pinwheel import PinwheelSource
    from omnimalloc.benchmark.sources.tiling import TilingSource

    sources = {"pinwheel": PinwheelSource, "tiling": TilingSource}
    cases = {}
    for specs in GROUPS.values():
        for kind, count, seed in specs:
            label = f"{kind}-{count}-{seed}"
            source = sources[kind](num_allocations=count, seed=seed)
            allocations = source.get_ground_truth_pool().allocations
            if [a.id for a in allocations] != list(range(count)):
                raise ValueError(f"unexpected {label} allocation identities")
            tiles = [[a.start, a.end, a.size, a.offset] for a in allocations]
            _generated(label, tiles)
            cases[label] = tiles
    # One line per case avoids a large diff when an individual input changes.
    lines = [f'  "{label}": ' + json.dumps(tiles, separators=(",", ":")) for label, tiles in cases.items()]
    return ("{\n" + ",\n".join(lines) + "\n}\n").encode("ascii")


def inputs(suite: str = "all") -> dict[str, ap.Instance]:
    """Read reviewed fixtures offline, withholding the construction from both solvers."""
    if suite not in SUITES:
        raise ValueError("unknown suite")
    result = {}
    if suite != "challenge":
        raw = INPUTS.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != INPUTS_SHA256:
            raise ValueError("OmniMalloc fixture digest changed")
        cases = json.loads(raw)
        for group, specs in GROUPS.items():
            if suite in (group, "all"):
                for kind, count, seed in specs:
                    label = f"{kind}-{count}-{seed}"
                    result[label] = _generated(label, cases[label])
    if suite in ("challenge", "all"):
        result.update({k: inst for k, (inst, _) in other_planners.inputs(None).items()})
    return result


def _worker() -> None:
    raw, threads, seconds = json.load(sys.stdin)
    inst = ap.parse_instance(raw)
    try:
        rows, elapsed, identity = _solve(other_planners._expanded(inst), threads, seconds)
        offsets = {row["id"]: row["offset"] for row in rows}
        record = {"offsets": [offsets[b.id] for b in inst.buffers], "planning_ns": elapsed,
                  "omnimalloc": identity}
    except ap.UnsupportedError as exc:
        record = {"status": "unsupported", "reason": str(exc)}
    except (ValueError, RuntimeError, OverflowError, TypeError) as exc:
        record = {"status": "rejected", "reason": str(exc)}
    print(json.dumps(record))


def _external(inst: ap.Instance, threads: int, seconds: int) -> dict:
    command = [sys.executable, "-B", "-m", "benchmarks.omnimalloc_run", "_worker"]
    try:
        proc = subprocess.run(command, input=json.dumps([asdict(inst), threads, seconds]).encode(),
                              capture_output=True, cwd=compare.ROOT, timeout=compare.TIMEOUT + seconds)
        if proc.returncode:
            return {"status": "failed", "reason": proc.stderr.decode(errors="replace")[-800:]}
        return json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except (OSError, ValueError) as exc:
        return {"status": "failed", "reason": str(exc)}


def _arena(inst: ap.Instance, budget: int) -> dict:
    start = time.perf_counter_ns()
    result = ap.solve(inst, auto=True, work_budget=budget)
    run = {"planning_ns": time.perf_counter_ns() - start, "search_work": result["evidence"]["search_work"]}
    if result["placement"] is None:
        return dict(run, status="unknown")
    offsets = {r["id"]: r["offset"] for r in result["placement"]}
    return dict(run, offsets=[offsets[b.id] for b in inst.buffers])


def _rows(inst: ap.Instance, offsets: list) -> ap.Placement:
    return [{"id": b.id, "pool": "arena", "offset": n}
            for b, n in zip(inst.buffers, offsets, strict=True)]


def _score(inst: ap.Instance, offsets: list, peak: int) -> dict:
    rows = _rows(inst, offsets)
    status, height = other_planners._audit(inst, rows)
    if height == peak and status == "fit":
        proof = ap.certify_placement(inst, rows, work_budget=0)
        replay = ap.verify_evidence(inst, {"placement": rows, "evidence": proof}, work_budget=0)
        if replay["status"] != "checked optimal" or replay["objective"]["mode"] != "global":
            raise ValueError("optimum did not replay")
        status = "optimal"
    return {"height": height, "status": status}


def _methods(suite, threads, seconds, budget) -> dict:
    if (suite not in SUITES or not isinstance(threads, list)
            or any(type(n) is not int or not 1 <= n <= 256 for n in threads)
            or len(set(threads)) != len(threads) or type(seconds) is not int or not 1 <= seconds <= 3600
            or type(budget) is not int or not 0 <= budget < 1 << 63):
        raise ValueError("invalid suite, threads (1..256, distinct), seconds (1..3600) or search budget")
    return {"ArenaPlan": None, **{f"SuperMalloc {n}T": n for n in threads}}


def measure(suite="all", *, threads=(), seconds=5, budget=100_000) -> dict:
    settings = {"suite": suite, "threads": list(threads), "seconds": seconds, "budget": budget}
    methods = _methods(**settings)
    if settings["threads"]:
        _require_version()
    files = [*sorted((compare.ROOT / "arenaplan").glob("*.py")), Path(__file__).resolve(),
             *(compare.HERE / f"{n}.py" for n in ("challenge", "compare", "other_planners"))]
    report = {"schema": SCHEMA, "settings": settings, "cases": [],
              "host": {"platform": platform.platform(), "cpu": platform.processor(), "threads": os.cpu_count(),
                       "python": platform.python_version()},
              "sources_sha256": {p.relative_to(compare.ROOT).as_posix(): compare._sha(p) for p in files}}
    for label, inst in inputs(suite).items():
        peak = compare.live_bound(inst)
        runs = {}
        for method, n in methods.items():
            run = _arena(inst, budget) if n is None else _external(inst, n, seconds)
            if "offsets" in run:
                run.update(_score(inst, run["offsets"], peak))
            runs[method] = run
        report["cases"].append({"label": label, "digest": ap.instance_digest(inst), "peak": peak, "runs": runs})
    return report


def render(report: dict) -> str:
    """Reconstruct all offsets, bounds, capacities and optimality claims offline."""
    if report["schema"] != SCHEMA:
        raise ValueError("unknown measurements")
    settings = report["settings"]
    methods = _methods(**settings)
    lines = ["| Case | Buffers | Peak bytes | Planner | Bytes | Status | ms |",
             "| --- | ---: | ---: | --- | ---: | --- | ---: |"]
    totals = {method: [0, 0] for method in methods}
    corpus = inputs(settings["suite"])
    for (label, inst), case in zip(corpus.items(), report["cases"], strict=True):
        peak = compare.live_bound(inst)
        if (case["label"] != label or case["digest"] != ap.instance_digest(inst)
                or type(case["peak"]) is not int or case["peak"] != peak or set(case["runs"]) != set(methods)):
            raise ValueError("measurement input or method mismatch")
        for method, n in methods.items():
            run = case["runs"][method]
            status = run["status"]
            if n is None and (type(run["search_work"]) is not int or not 0 <= run["search_work"] <= settings["budget"]):
                raise ValueError("invalid search work")
            if "offsets" in run:
                score = _score(inst, run["offsets"], peak)
                if type(run["height"]) is not int or any(run[k] != v for k, v in score.items()):
                    raise ValueError("inconsistent layout result")
                if n is None and (status == "over" or not run["search_work"]):
                    raise ValueError("unexpected ArenaPlan placement")
                if n is not None:
                    identity = run["omnimalloc"]
                    if identity.get("version") != VERSION or identity.get("allocator_sha256") != SUPER_SHA256:
                        raise ValueError("unexpected SuperMalloc version or policy")
                totals[method][0] += status in ("optimal", "fit")
                totals[method][1] += status == "optimal"
            elif "height" in run or status not in (("unknown",) if n is None else
                                                   ("rejected", "failed", "timeout", "unsupported")):
                raise ValueError("unexpected result without offsets")
            if "planning_ns" in run or "offsets" in run or n is None:
                if type(run.get("planning_ns")) is not int or run["planning_ns"] < 0:
                    raise ValueError("invalid planning time")
                ms = f"{run['planning_ns'] / 1e6:.3f}"
            else:
                ms = "—"
            lines.append(f"| {label} | {len(inst.buffers)} | {peak} | {method} | "
                         f"{run.get('height', '—')} | {status} | {ms} |")
    lines.append("")
    for method, (fits, optima) in totals.items():
        lines.append(f"* {method} fit {fits}/{len(corpus)} and reached {optima}/{len(corpus)} checked optima.")
    return "\n".join(lines) + "\n"


def main() -> None:
    if sys.argv[1:] == ["_worker"]:
        _worker()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    runner = actions.add_parser("measure")
    for command in (runner, actions.add_parser("generate"), actions.add_parser("table")):
        command.add_argument("file", type=Path)
    runner.add_argument("--suite", choices=SUITES, default="all")
    runner.add_argument("--threads", nargs="+", type=int, default=[], help="also run SuperMalloc at each thread count")
    runner.add_argument("--seconds", type=int, default=5, help="SuperMalloc budget per call")
    runner.add_argument("--work-budget", type=int, default=100_000)
    args = parser.parse_args()
    if args.action == "generate" or (args.action == "measure" and args.threads):
        try:
            _require_version()
        except ap.UnsupportedError as exc:
            parser.error(str(exc))
    if args.action == "table":
        table = render(json.loads(args.file.read_bytes()))
    elif args.action == "generate":
        raw = generate()
        if hashlib.sha256(raw).hexdigest() != INPUTS_SHA256:
            raise ValueError("generator disagrees with pinned corpus")
        args.file.write_bytes(raw)
        return
    else:
        report = measure(args.suite, threads=args.threads, seconds=args.seconds, budget=args.work_budget)
        table = render(report)
        args.file.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(table, end="")


if __name__ == "__main__":
    main()
