# SPDX-License-Identifier: Apache-2.0
"""Measure capacity-unaware planners on the same pinned MiniMalloc A–K CSVs."""

import argparse
import json
import os
import platform
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

import arenaplan as ap
from arenaplan import adapters
from benchmarks import challenge, compare

TRIALS = {"TFLite Micro": 1, "ExecuTorch": 1, "idealloc": 3}
SCHEMA = "arenaplan-other-planners-v1"


def inputs(source: Path | None) -> dict:
    if source is None:
        saved = json.loads((compare.HERE / "challenge.json").read_bytes())
        data = [("\n".join(case["csv_lines"]) + "\n").encode("ascii") for case in saved["cases"]]
    else:
        data = [challenge._file(source, label).read_bytes() for label in challenge.PINS]
    return {label: challenge._input(label, raw) for label, raw in zip(challenge.PINS, data, strict=True)}


def _expanded(instance: ap.Instance) -> ap.Instance:
    # The three planners take no capacity argument. Use a loose checker limit
    # to recover the actual extent even when the layout exceeds one MiB.
    pool, = instance.pools
    return replace(instance, pools=(replace(pool, capacity=sum(b.size for b in instance.buffers)),))


def _audit(instance: ap.Instance, rows: ap.Placement) -> tuple[str, int]:
    height = ap.pool_heights(_expanded(instance), rows)["arena"]
    if height > instance.pools[0].capacity:
        return "over", height
    ap.pool_heights(instance, rows)
    return "fit", height


def _trial(instance: ap.Instance, method: str, options: dict) -> dict:
    result = compare.trial(method, asdict(_expanded(instance)), options)
    if result["status"] != "checked":
        return result
    rows = result["placement"]
    status, height = _audit(instance, rows)
    if result["heights"] != {"arena": height}:
        raise ValueError("worker height mismatch")
    offsets = {row["id"]: row["offset"] for row in rows}
    info = {k: result[k] for k in ("python", "planning_ns", "torch", "executorch", "greedy_placements", "iterations",
                                  "host_kib", "child_kib") if k in result}
    return dict(info, status=status, height=height, offsets=[offsets[b.id] for b in instance.buffers])


def measure(corpus: dict, options: dict) -> dict:
    root, here = compare.ROOT, compare.HERE
    files = [root / "arenaplan" / f"{n}.py" for n in ("core", "adapters", "idealloc")]
    files += [here / n for n in ("other_planners.py", "compare.py", "challenge.py",
                                 "executorch_run.py", "tflm_run.py", "tflm_run.cpp")]
    interfaces = json.loads((root / "arenaplan/native/interfaces.json").read_bytes())
    report = {
        "schema": SCHEMA, "capacity_bytes": challenge.CAPACITY,
        "host": {"platform": platform.platform(), "threads": os.cpu_count(), "cpu": platform.processor()},
        "sources_sha256": {f.relative_to(root).as_posix(): compare._sha(f) for f in files},
        "interface_revisions": {"MiniMalloc": adapters.MINIMALLOC_COMMIT, "ExecuTorch": adapters.EXECUTORCH_COMMIT,
                                "TFLite Micro": interfaces["tflite_micro"]["commit"],
                                "idealloc": "3b7eb67f234905ebccb90e252b220189770c9dcb"},
        "executables_sha256": {k: v["sha256"] for k, v in options.items() if "sha256" in v},
        "budgets": {"trial_wall_seconds": compare.TIMEOUT, "tflm_seconds": 5, "idealloc_seconds": 15,
                    "idealloc_iterations": 1, "idealloc_runs": TRIALS["idealloc"]},
        "cases": [],
    }
    for label, (instance, metadata) in corpus.items():
        runs = {method: [_trial(instance, method, options[method]) for _ in range(count)]
                for method, count in TRIALS.items()}
        report["cases"].append({"case": label, "instance_digest": metadata["instance_digest"], "runs": runs})
    return report


def render(report: dict, corpus: dict) -> str:
    if report["schema"] != SCHEMA or report["capacity_bytes"] != challenge.CAPACITY:
        raise ValueError("unsupported measurements")
    lines = ["| Case | Peak bytes | TFLite Micro | ExecuTorch | idealloc 1 | idealloc 2 | idealloc 3 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    fits = [0] * sum(TRIALS.values())
    peaks = fits.copy()
    for (label, (instance, metadata)), case in zip(corpus.items(), report["cases"], strict=True):
        runs = case["runs"]
        if (case["case"] != label or metadata["instance_digest"] != case["instance_digest"]
                or {m: len(trials) for m, trials in runs.items()} != TRIALS):
            raise ValueError("inconsistent case or trial count")
        peak = metadata["peak_bytes"]
        cells = []
        for method in TRIALS:
            for run in runs[method]:
                if run["status"] in ("failed", "timeout", "unsupported", "rejected"):
                    if "offsets" in run or "height" in run:
                        raise ValueError("unexpected placement on unsuccessful trial")
                    cells.append(run["status"])
                    continue
                rows = [{"id": b.id, "pool": "arena", "offset": n}
                        for b, n in zip(instance.buffers, run["offsets"], strict=True)]
                status, height = _audit(instance, rows)
                if (status != run["status"] or type(run["height"]) is not int
                        or height != run["height"] or height < peak):
                    raise ValueError("inconsistent status or height")
                fits[len(cells)] += int(status == "fit")
                peaks[len(cells)] += int(height == peak and status == "fit")
                cells.append(f"{height:,} {status}")
        lines.append(f"| {label} | {peak:,} | " + " | ".join(cells) + " |")
    for title, counts in (("Fits", fits), ("At peak", peaks)):
        lines.append(f"| {title} | | " + " | ".join(map(str, counts)) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    measure_cmd = actions.add_parser("measure")
    for command in (actions.add_parser("table"), measure_cmd):
        command.add_argument("file", type=Path)
        command.add_argument("--source", type=Path, help="MiniMalloc checkout, defaults to embedded challenge inputs")
    measure_cmd.add_argument("--executorch-python", type=Path, required=True)
    measure_cmd.add_argument("--tflm", type=Path, required=True)
    measure_cmd.add_argument("--idealloc", type=Path, required=True)
    measure_cmd.add_argument("--idealloc-sha256", required=True)
    args = parser.parse_args()
    corpus = inputs(args.source)
    if args.action == "table":
        print(render(json.loads(args.file.read_bytes()), corpus), end="")
        return
    with tempfile.TemporaryDirectory() as tmp:
        options = {"ExecuTorch": {"python": str(args.executorch_python.absolute())},
                   "TFLite Micro": {"executable": str(args.tflm.resolve()), "sha256": compare._sha(args.tflm)},
                   "idealloc": {"executable": str(args.idealloc.resolve()), "sha256": args.idealloc_sha256, "tmp": tmp}}
        report = measure(corpus, options)
    table = render(report, corpus)
    args.file.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(table, end="")


if __name__ == "__main__":
    main()
