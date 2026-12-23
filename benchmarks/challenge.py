# SPDX-License-Identifier: Apache-2.0
"""Compare independent solves on MiniMalloc's pinned one-MiB challenging suite.

Run measure with the optional environment from docs/minimalloc.md. The table
command replays the embedded inputs and placements with just the standard
library. Supply --source to also compare with a local MiniMalloc checkout.
"""

import argparse
import copy
import csv
import hashlib
import json
import os
import platform
import time
from pathlib import Path

import arenaplan as ap
from arenaplan import adapters
from benchmarks import minimalloc_run
from benchmarks.compare import ROOT, _sha, live_bound

CAPACITY = 1 << 20
METHODS = ("ArenaPlan", "MiniMalloc fit", "MiniMalloc min")
SETTINGS = {
    "schema": "arenaplan-challenge-v1", "minimalloc_revision": adapters.MINIMALLOC_COMMIT,
    "capacity_bytes": CAPACITY, "alignment_bytes": 1, "baseline": None,
    "auto": True, "search_budget": 100000, "native_candidates": [], "replay_budget": 0,
    "minimalloc_seconds_per_solve": minimalloc_run.TIMEOUT,
    "minimize_capacity": {"MiniMalloc fit": False, "MiniMalloc min": True},
}
# SHA-256 of the original LF-terminated CSVs at the adapter revision.
PINS = {
    "A": "4660c0d84de8a0bcada83e3a9faab2793bcb008f38b8eea228fe2b5b6c66af1a",
    "B": "83f3ce84099f199e804376a2b6104c7812db9d96a340695ebd44275bb4b2798a",
    "C": "88a286397f28b21d623f82a99f53d7c48be689ac3a4830e091d19622b8229f15",
    "D": "5f7d865fe822b0c2124e3ddb17d7dd94faf27e5f72e5938a94f87a0618eb1f80",
    "E": "25b153b7836474534cf19c4b6db46bf7a21892a21f49051817c4fdba24a79fc5",
    "F": "a1266bb5adc0793c8b7b04a006d6b073fe3557fe084458e9a13c0794038ce10b",
    "G": "60bc03e388349033b42ccfb070b071b4321015006fdabe96905fdc30f156da7d",
    "H": "3f87b5a2fc337836120e90806e21837d80273095ac4c3c08146d084850d0e9da",
    "I": "c3f205cb1a3daa5ed8134b04c25ae695e8f50417f7cdb155b9600467f5db333d",
    "J": "95ff0330ae1ae792f85d7851fb219c76f546482345ad6c3976e0576246db05ad",
    "K": "0ed830405f662b2c35ba4f5dc408ac8c95678513ecde6ee4cce5b892b15db4f1",
}


def _file(source: Path, label: str) -> Path:
    return source / "benchmarks" / "challenging" / f"{label}.{CAPACITY}.csv"


def _input(label: str, data: bytes) -> tuple[ap.Instance, dict]:
    if hashlib.sha256(data).hexdigest() != PINS[label]:
        raise ValueError(f"{label}: expected the pinned MiniMalloc CSV with LF line endings")
    lines = data.decode("ascii").splitlines()
    # The upstream lower/upper columns are already half-open.
    buffers = [{"id": row["id"], "size": int(row["size"]), "allowed_pools": ["arena"],
                "intervals": [[int(row["lower"]), int(row["upper"])]]}
               for row in csv.DictReader(lines)]
    instance = ap.parse_instance({"name": f"{label}.{CAPACITY}.csv", "buffers": buffers,
                                  "pools": [{"id": "arena", "capacity": CAPACITY}]})
    return instance, {"csv": instance.name, "sha256": PINS[label], "csv_lines": lines,
                      "instance_digest": ap.instance_digest(instance), "buffers": len(buffers),
                      "peak_bytes": live_bound(instance)}


def _run(method: str, instance: ap.Instance, mm, problem) -> dict:
    # Time one public solve call. Translation, cross-checking and the separate
    # certificate request are outside the clock for both planners.
    if method == "ArenaPlan":
        start = time.perf_counter_ns()
        result = ap.solve(instance, auto=True)
        elapsed = time.perf_counter_ns() - start
        rows, evidence = result["placement"], result["evidence"]
        if evidence["search_budget"] != SETTINGS["search_budget"]:
            raise RuntimeError("ArenaPlan default work budget changed")
        run = {"planning_ns": elapsed, "search_work": evidence["search_work"],
               "selected_candidate": evidence["selected_candidate"]}
        if rows is None:
            if evidence["status"] != "unknown":
                raise RuntimeError("unexpected ArenaPlan claim without a placement")
            return dict(run, status="unknown", offsets=None, height=None)
        height = ap.pool_heights(instance, rows)["arena"]
        by_id = {r["id"]: r["offset"] for r in rows}
        solution = mm.Solution([by_id[b.id] for b in instance.buffers], height)
    else:
        solver = minimalloc_run._solver(mm, SETTINGS["minimize_capacity"][method])
        start = time.perf_counter_ns()
        solution = solver.solve(problem)
        run = {"planning_ns": time.perf_counter_ns() - start}
        if solution is None:  # The binding conflates solver refusal and timeout.
            return dict(run, status="no result", offsets=None, height=None)

    # Validate every solution with both implementations on the original input.
    rows = minimalloc_run._checked(instance, mm, problem, solution)
    proof = ap.certify_placement(instance, rows, work_budget=0)
    if proof["status"] == "checked optimal":
        run["optimality"] = proof
    return dict(run, status="checked feasible", offsets=list(solution.offsets), height=solution.height)


def measure(source: Path) -> dict:
    """Use the trusted local binding and record its binary identity."""
    import minimalloc as mm

    sources = [*sorted((ROOT / "arenaplan").glob("*.py")),
               *(ROOT / "benchmarks" / f"{name}.py" for name in ("challenge", "compare", "minimalloc_run"))]
    host = {"platform": platform.platform(), "cpu": platform.processor(),
            "threads": os.cpu_count(), "python": platform.python_version()}
    report = {"settings": copy.deepcopy(SETTINGS), "host": host,
              "sources_sha256": {p.relative_to(ROOT).as_posix(): _sha(p) for p in sources},
              "extension_sha256": _sha(Path(mm._minimalloc.__file__)), "cases": []}
    for label in PINS:
        path = _file(source, label)
        data = path.read_bytes()
        instance, case = _input(label, data)
        problem = adapters.minimalloc_from_csv(data.decode("ascii"), mm, CAPACITY)
        upstream = mm.Problem(mm.from_csv_file(str(path)).buffers, CAPACITY)
        # Compare all three translations in the adapter's time coordinates.
        # F and G have a nonzero time origin, recorded among its assumptions.
        translated = adapters.minimalloc_instance(problem)
        if (translated != adapters.minimalloc_instance(upstream)
                or translated != adapters.minimalloc_instance(minimalloc_run._problem(instance, mm))):
            raise ValueError(f"{label}: disagreement on MiniMalloc input")
        case["runs"] = {method: _run(method, instance, mm, problem) for method in METHODS}
        report["cases"].append(case)
    return report


def _cell(method: str, instance: ap.Instance, run: dict, peak: int) -> str:
    if method == "ArenaPlan" and (type(run.get("search_work")) is not int
                                  or not 0 <= run["search_work"] <= SETTINGS["search_budget"]):
        raise ValueError("invalid ArenaPlan search work")
    if run["offsets"] is None:
        expected = "unknown" if method == "ArenaPlan" else "no result"
        if run["status"] != expected or run["height"] is not None or "optimality" in run:
            raise ValueError("inconsistent run without a placement")
        return expected
    rows = [{"id": b.id, "pool": "arena", "offset": offset}
            for b, offset in zip(instance.buffers, run["offsets"], strict=True)]
    height = ap.pool_heights(instance, rows)["arena"]
    if (run["status"] != "checked feasible" or type(run["height"]) is not int
            or height != run["height"] or height < peak):
        raise ValueError("inconsistent status, height or live bound")
    if height == peak and "optimality" not in run:
        raise ValueError("missing optimality proof for a layout at peak demand")
    if "optimality" in run:
        result = {"placement": rows, "evidence": run["optimality"]}
        replay = ap.verify_evidence(instance, result, work_budget=0)
        if replay["status"] != "checked optimal" or replay["objective"]["mode"] != "global":
            raise ValueError("optimality proof did not replay at full capacity")
        return f"{height:,} (optimal)"
    return f"{height:,}"


def render(report: dict, source: Path | None = None) -> str:
    """Replay layout claims. Timings, tool identities and non-results are observations."""
    if json.dumps(report["settings"], sort_keys=True) != json.dumps(SETTINGS, sort_keys=True):
        raise ValueError("challenge settings mismatch")
    lines = ["| Case | Buffers | Peak bytes | ArenaPlan | MiniMalloc fit | MiniMalloc min |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for label, case in zip(PINS, report["cases"], strict=True):
        data = ("\n".join(case["csv_lines"]) + "\n").encode("ascii")
        instance, checked = _input(label, data)
        if source is not None and _file(source, label).read_bytes() != data:
            raise ValueError(f"{label}: local CSV differs from the measurement")
        if (any(type(case[k]) is not type(v) or case[k] != v for k, v in checked.items())
                or set(case["runs"]) != set(METHODS)):
            raise ValueError(f"{label}: inconsistent measurement inputs or methods")
        cells = [_cell(m, instance, case["runs"][m], checked["peak_bytes"]) for m in METHODS]
        lines.append(f"| {label} | {checked['buffers']} | {checked['peak_bytes']:,} | "
                     + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["measure", "table"])
    parser.add_argument("file", type=Path, help="write fresh measurements or read retained JSON")
    parser.add_argument("--source", type=Path, help="pinned MiniMalloc checkout (measure defaults to build/minimalloc-src)")
    args = parser.parse_args()
    if args.action == "table":
        table = render(json.loads(args.file.read_bytes()), args.source)
    else:
        source = args.source or ROOT / "build/minimalloc-src"
        report = measure(source)
        table = render(report, source)
        args.file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(table, end="")


if __name__ == "__main__":
    main()
