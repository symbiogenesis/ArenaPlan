# SPDX-License-Identifier: Apache-2.0
"""Compare native first fit with a trusted earlier ArenaPlan checkout on identical inputs."""

import csv
import json
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]


def worker():
    # Import from the selected checkout, including its own compiled extension.
    sys.path.insert(0, str(Path.cwd()))
    import arenaplan as ap
    from arenaplan import _search
    from benchmarks import compare

    raw, budget = json.load(sys.stdin)
    instance = ap.parse_instance(raw)
    trial = compare._measure("ArenaPlan", instance, {"work_budget": budget})
    if trial["status"] != "checked" or sum(trial["heights"].values()) != compare.live_bound(instance):
        raise ValueError(f"unexpected planning result: {trial}")
    limits = {p.id: p.capacity for p in instance.pools}
    expected = _search.greedy(instance, limits)
    if expected is not None:
        ap.pool_heights(instance, expected)
    times = []
    for _ in range(31):
        start = perf_counter_ns()
        rows = _search.greedy(instance, limits)
        times.append(perf_counter_ns() - start)
        if rows != expected:
            raise ValueError("inconsistent first fit")
    print(json.dumps([trial["planning_ns"], median(times), expected, trial["placement"],
                      trial["search_work"], trial["selected"]]))


def compare_trees(previous: Path, rounds: int):
    from dataclasses import asdict

    from benchmarks import challenge, compare, other_planners

    inputs = [(k, raw, compare.BUDGET) for k, raw, _ in compare.corpus()]
    inputs += [(k, asdict(instance), challenge.SETTINGS["search_budget"])
               for k, (instance, _) in other_planners.inputs(None).items()]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["round", "case", "fit", "previous_first_fit_ns", "native_first_fit_ns",
                     "previous_planning_ns", "native_planning_ns"])
    for r in range(rounds):
        for i, (name, raw, budget) in enumerate(inputs):
            trials = {}
            for tree in ((previous, ROOT) if (r + i) % 2 else (ROOT, previous)):
                result = subprocess.check_output(
                    [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "_worker"],
                    input=json.dumps([raw, budget]).encode(), cwd=tree, timeout=compare.TIMEOUT)
                trials[tree] = json.loads(result)
            before, after = trials[previous], trials[ROOT]
            if before[2:] != after[2:]:
                raise ValueError(f"{name}: first fit, final placement, work or winner changed")
            writer.writerow([r + 1, name, int(after[2] is not None), before[1], after[1], before[0], after[0]])
        sys.stdout.flush()


if __name__ == "__main__":
    if sys.argv[1:] == ["_worker"]:
        worker()
    else:
        import argparse

        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("previous", type=Path, help="trusted earlier source tree to execute")
        parser.add_argument("--rounds", type=int, default=10)
        args = parser.parse_args()
        if args.rounds < 1 or args.previous.resolve() == ROOT:
            parser.error("supply a different checkout and at least one round")
        compare_trees(args.previous.resolve(), args.rounds)
