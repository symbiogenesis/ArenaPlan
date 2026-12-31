# SPDX-License-Identifier: Apache-2.0
"""Measure identical placement problems in fresh processes and render saved results."""

import hashlib
import json
import os
import platform
import sys
import time
from pathlib import Path

import arenaplan as ap

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "benchmarks"
METHODS = ("ArenaPlan", "MiniMalloc", "MiniMalloc fit", "ExecuTorch", "TFLite Micro", "idealloc")
WORK = {"ArenaPlan": ("search_work", "steps"), "MiniMalloc": ("backtracks", "backtracks"),
        "MiniMalloc fit": ("backtracks", "backtracks"), "TFLite Micro": ("greedy_placements", "placements"),
        "ExecuTorch": ("greedy_placements", "placements"), "idealloc": ("iterations", "iterations")}
SCHEMA = "arenaplan-comparison-v1"
BUDGET = 1000
TIMEOUT = 60


def corpus():
    yield ("pipeline", json.loads((ROOT / "examples/instance.json").read_bytes()),
           json.loads((ROOT / "examples/baseline.json").read_bytes()))
    for path in [HERE / "audio.json", HERE / "residual.json", *sorted((HERE / "models").glob("*.json"))]:
        trace = json.loads(path.read_bytes())
        yield path.stem, trace["instance"], trace["baseline"]


def live_bound(instance: ap.Instance) -> int | None:
    """Simultaneous distinct backing bytes plus reservations bound the sum from below."""
    if any(b.alias_of is not None for b in instance.buffers):
        return None
    events = {}
    for buffer in instance.buffers:
        for start, end in buffer.intervals:
            events[start] = events.get(start, 0) + buffer.size
            events[end] = events.get(end, 0) - buffer.size
    load = peak = 0
    for tick in sorted(events):
        load += events[tick]
        peak = max(peak, load)
    return peak + sum(end - start for pool in instance.pools for start, end in pool.reserved)


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def planner_sources() -> list[Path]:
    package = ROOT / "arenaplan"
    return [*sorted(package.glob("*.py")), *sorted((package / "holdfast").glob("*.hf")),
            *(package / "native" / name for name in
              ("module.c", "first_fit.c", "sweep.c", "holdfast_runtime.h", "holdfast.h")),
            ROOT / "scripts/holdfast-revision", ROOT / "scripts/generate_native.py", ROOT / "setup.py"]


def native_identity() -> dict[str, str]:
    from arenaplan import _holdfast

    return {"first_fit": "native HoldFast", "extension_sha256": _sha(Path(_holdfast.__file__))}


def _worker_peak() -> int | None:
    """Peak RSS of this executable, excluding any pre-exec launcher peak."""
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    fields = line.split()
                    if len(fields) == 3 and fields[1].isdecimal() and fields[2] == "kB":
                        return int(fields[1])
    except OSError:
        pass
    return None


def _measure(method: str, instance: ap.Instance, options: dict) -> dict:
    # Import frameworks before starting the clock. Each trial has a fresh
    # interpreter, so process peak RSS still includes imported libraries.
    info = {"python": platform.python_version()}
    if method == "ExecuTorch":
        from importlib.metadata import version

        from arenaplan import adapters
        from benchmarks.executorch_run import candidate

        adapters.executorch_algorithm()
        info.update(torch=version("torch"), executorch=version("executorch"))
    elif method in ("MiniMalloc", "MiniMalloc fit"):
        import minimalloc as mm

        from benchmarks import minimalloc_run

        info.update(extension_sha256=_sha(Path(mm._minimalloc.__file__)))

        def candidate(model):
            problem = minimalloc_run._problem(model, mm)
            solver = minimalloc_run._solver(mm, minimize=method != "MiniMalloc fit")
            start = time.perf_counter_ns()
            solution = solver.solve(problem)
            info.update(solve_ns=time.perf_counter_ns() - start, backtracks=solver.get_backtracks())
            if solution is None:  # The binding conflates refusal and timeout.
                return None
            return minimalloc_run._checked(model, mm, problem, solution)
    elif method == "TFLite Micro":
        from functools import partial

        from benchmarks import tflm_run

        candidate = partial(tflm_run.candidate, executable=Path(options["executable"]))
    elif method == "idealloc":
        from arenaplan import idealloc

        candidate = idealloc.IdeallocCandidate(Path(options["executable"]), options["sha256"],
                                               Path(options["tmp"]), timeout=15, iterations=1)
        info.update(iterations=candidate.iterations)
    elif method == "ArenaPlan":
        def candidate(model):
            start = time.perf_counter_ns()
            solved = ap.solve(model, auto=True, work_budget=options.get("work_budget", BUDGET))
            info.update(solve_ns=time.perf_counter_ns() - start, search_work=solved["evidence"]["search_work"],
                        selected=solved["evidence"]["selected_candidate"])
            if solved["placement"] is None and solved["evidence"]["status"] != "unknown":
                raise RuntimeError("unexpected ArenaPlan claim without a placement")
            return solved["placement"]
    else:
        raise ValueError(f"unknown planner: {method}")

    started = time.perf_counter_ns()
    try:
        rows = candidate(instance)
        if rows is None:
            info.update(status="unknown" if method == "ArenaPlan" else "no result")
        else:
            if method in ("ExecuTorch", "TFLite Micro"):
                info.update(greedy_placements=len(rows))
            heights = ap.pool_heights(instance, rows)
            info.update(status="checked", placement=rows, heights=heights)
    except ap.UnsupportedError as error:
        info.update(status="unsupported", reason=str(error))
    except TimeoutError:
        info.update(status="timeout")
    except (ValueError, RuntimeError, OSError) as error:
        info.update(status="rejected", reason=str(error))
    except Exception as error:
        # Only the external adapters need the process launcher in a worker.
        from subprocess import TimeoutExpired

        if not isinstance(error, TimeoutExpired):
            raise
        info.update(status="timeout")
    info["planning_ns"] = time.perf_counter_ns() - started
    if sys.platform.startswith("linux"):
        import resource

        info.update(host_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    child_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        if (peak := _worker_peak()) is not None:
            info["worker_kib"] = peak
    return info


def trial(method: str, raw: dict, options: dict) -> dict:
    """An optional solver crash, timeout or refusal is never a successful row."""
    import subprocess

    command = [options.get("python", sys.executable), "-B", "-m", "benchmarks.compare", "_worker"]
    source = json.dumps([method, raw, options]).encode()
    try:
        outcome = subprocess.run(command, input=source, capture_output=True, timeout=TIMEOUT, cwd=ROOT)
        if outcome.returncode:
            return {"status": "failed", "reason": outcome.stderr.decode(errors="replace")[-800:]}
        return json.loads(outcome.stdout)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error)}


def interface_revisions() -> dict[str, str]:
    from arenaplan import adapters

    interfaces = json.loads((ROOT / "arenaplan/native/interfaces.json").read_bytes())
    return {"MiniMalloc": adapters.MINIMALLOC_COMMIT, "ExecuTorch": adapters.EXECUTORCH_COMMIT,
            "TFLite Micro": interfaces["tflite_micro"]["commit"],
            "idealloc": "3b7eb67f234905ebccb90e252b220189770c9dcb"}


def measure(options: dict, repetitions: int) -> dict:
    files = planner_sources()
    files.extend([*sorted(HERE.glob("*.py")), HERE / "tflm_run.cpp", HERE / "models.cpp"])
    sources = {p.relative_to(ROOT).as_posix(): _sha(p) for p in files}
    report = {"schema": SCHEMA, "objective": "sum of extents at physical pool capacities",
              "host": {"platform": platform.platform(), "cpu": platform.processor(),
                       "threads": os.cpu_count(), "machine": platform.machine()},
              "sources_sha256": sources, "arenaplan": native_identity(), "interface_revisions": interface_revisions(),
              "executables_sha256": {k: o["sha256"] for k, o in options.items() if "sha256" in o},
              "budgets": {"search": BUDGET, "trial_wall_seconds": TIMEOUT, "idealloc_iterations": 1,
                          "idealloc_seconds": 15, "minimalloc_seconds": 5, "tflm_seconds": 5,
                          "idealloc_runs": repetitions},
              "cases": []}
    for label, raw, baseline in corpus():
        instance = ap.parse_instance(raw)
        case = {"name": label, "instance_digest": ap.instance_digest(instance),
                "original": ap.pool_heights(instance, baseline), "lower_bound": live_bound(instance), "runs": {}}
        for method in METHODS:
            key = "MiniMalloc" if method == "MiniMalloc fit" else method
            if key not in options:
                runs = [{"status": "not configured"}]
            else:
                runs = [trial(method, raw, options[key])]
                if method == "idealloc" and runs[0]["status"] != "unsupported":
                    runs.extend(trial(method, raw, options[method]) for _ in range(repetitions - 1))
            for run in runs:
                if run["status"] == "checked":
                    proof = ap.certify_placement(instance, run["placement"], work_budget=0)
                    if proof["status"] == "checked optimal":
                        run["optimality"] = proof
            case["runs"][method] = runs
        report["cases"].append(case)
    return report


def render(report: dict) -> str:
    """Recheck each retained placement and the baseline and bound before rendering."""
    if report["schema"] != SCHEMA:
        raise ValueError("unsupported measurements")
    lines = ["| Trace | Planner | Pool bytes | Saved | Gap | Work | Wall ms | RSS KiB | Child KiB |",
             "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |"]
    for (label, raw, baseline), case in zip(corpus(), report["cases"], strict=True):
        instance = ap.parse_instance(raw)
        original = ap.pool_heights(instance, baseline)
        bound = live_bound(instance)
        if (case["name"] != label or case["instance_digest"] != ap.instance_digest(instance)
                or original != case["original"] or bound != case["lower_bound"]):
            raise ValueError("measurement inputs have changed")
        original_total = sum(original.values())
        for method in METHODS:
            if method == "MiniMalloc fit" and method not in case["runs"]:
                continue  # Older reports measured only minimization.
            runs = case["runs"][method]
            for number, run in enumerate(runs, 1):
                title = "MiniMalloc minimize" if method == "MiniMalloc" else method
                if len(runs) > 1:
                    title += f" {number}"
                field, unit = WORK[method]
                work = "—" if field not in run else f"{run[field]} {unit.removesuffix('s') if run[field] == 1 else unit}"
                ms = f"{run['planning_ns'] / 1_000_000:.3f}" if "planning_ns" in run else "—"
                rss = run.get("worker_kib", run.get("host_kib", "—"))
                costs = f"{work} | {ms} | {rss} | {run.get('child_kib') or '—'} |"
                if "optimality" in run:
                    result = {"placement": run.get("placement"), "evidence": run["optimality"]}
                    replay = ap.verify_evidence(instance, result, work_budget=0)
                    if (run["status"] != "checked" or replay["status"] != "checked optimal"
                            or replay["objective"]["mode"] != "global"):
                        raise ValueError("optimality proof did not replay at full capacity")
                if run["status"] != "checked":
                    lines.append(f"| {label} | {title} | {run['status']} | — | — | {costs}")
                    continue
                heights = ap.pool_heights(instance, run["placement"])
                total = sum(heights.values())
                if heights != run["heights"] or (bound is not None and total < bound):
                    raise ValueError("measurement conflicts with checked heights or lower bound")
                pools = ", ".join(f"{k}={v}" for k, v in heights.items())
                gain = original_total - total
                gap = total - bound if bound is not None else "unknown"
                lines.append(f"| {label} | {title} | {pools} | {gain} | {gap} | {costs}")
    return "\n".join(lines) + "\n"


def main() -> None:
    if sys.argv[1:] == ["_worker"]:
        method, raw, options = json.load(sys.stdin)
        print(json.dumps(_measure(method, ap.parse_instance(raw), options)))
        return
    import argparse
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["measure", "table"])
    parser.add_argument("file", type=Path, help="write fresh measurements or read retained JSON")
    parser.add_argument("--minimalloc-python", type=Path)
    parser.add_argument("--executorch-python", type=Path)
    parser.add_argument("--tflm", type=Path)
    parser.add_argument("--idealloc", type=Path)
    parser.add_argument("--idealloc-sha256")
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()
    if args.action == "table":
        print(render(json.loads(args.file.read_bytes())), end="")
        return
    if not 2 <= args.repetitions <= 100:
        parser.error("--repetitions must be in 2..100")
    if bool(args.idealloc) != bool(args.idealloc_sha256):
        parser.error("supply both --idealloc and --idealloc-sha256")
    with tempfile.TemporaryDirectory() as tmp:
        options = {"ArenaPlan": {}}
        for name, path in (("MiniMalloc", args.minimalloc_python), ("ExecuTorch", args.executorch_python)):
            if path:
                # Keep venv symlinks intact.
                options[name] = {"python": str(path.absolute())}
        if args.tflm:
            options["TFLite Micro"] = {"executable": str(args.tflm.resolve()), "sha256": _sha(args.tflm)}
        if args.idealloc:
            options["idealloc"] = {"executable": str(args.idealloc.resolve()),
                                   "sha256": args.idealloc_sha256, "tmp": tmp}
        report = measure(options, args.repetitions)
    table = render(report)
    args.file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(table, end="")


if __name__ == "__main__":
    main()
