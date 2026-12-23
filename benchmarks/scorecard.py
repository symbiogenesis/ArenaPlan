# SPDX-License-Identifier: Apache-2.0
"""Recheck retained layouts and print the README comparison without native tools."""

import argparse
import json

import arenaplan as ap
from benchmarks import challenge, compare, other_planners


def _rerun(instance: ap.Instance, budget: int, run: dict) -> None:
    result = ap.solve(instance, auto=True, work_budget=budget, certify=True, replay_budget=0)
    replay = ap.verify_evidence(instance, result, work_budget=0)
    expected = run["heights"] if "heights" in run else {"arena": run["height"]}
    if replay["status"] not in ("checked feasible", "checked optimal") or replay["pool_heights"] != expected:
        raise ValueError(f"{instance.name}: ArenaPlan did not reproduce the checked extents")
    if "optimality" in run and replay["status"] != "checked optimal":
        raise ValueError(f"{instance.name}: ArenaPlan did not reproduce the optimality claim")


def render(*, rerun: bool = False) -> str:
    traces, hard, others = (json.loads((compare.HERE / name).read_bytes())
                            for name in ("results.json", "challenge.json", "other_planners.json"))
    corpus = other_planners.inputs(None)
    # These renderers check original inputs, each placement and every saved proof.
    compare.render(traces)
    challenge.render(hard)
    other_planners.render(others, corpus)
    if rerun:
        for (_, raw, _), case in zip(compare.corpus(), traces["cases"], strict=True):
            run, = case["runs"]["ArenaPlan"]
            _rerun(ap.parse_instance(raw), compare.BUDGET, run)
        for (instance, _), case in zip(corpus.values(), hard["cases"], strict=True):
            _rerun(instance, challenge.SETTINGS["search_budget"], case["runs"]["ArenaPlan"])

    lines = ["| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum |",
             "| --- | ---: | ---: | ---: |"]
    for method in ("ArenaPlan", "MiniMalloc min", "MiniMalloc fit", *other_planners.TRIALS):
        trials = other_planners.TRIALS.get(method, 1)
        label = {"MiniMalloc min": "MiniMalloc minimize", "idealloc": "idealloc (3 trials per input)"}.get(method, method)
        short = "—"
        if method != "MiniMalloc fit":
            key = "MiniMalloc" if method == "MiniMalloc min" else method
            groups = [case["runs"][key] for case in traces["cases"]]
            if len(groups) != 7 or any(len(group) != trials for group in groups):
                raise ValueError(f"{method}: incomplete seven-trace comparison")
            optimal = sum("optimality" in run for group in groups for run in group)
            short = f"{optimal}/{7 * trials}"

        fits = at_peak = 0
        for case, extra in zip(hard["cases"], others["cases"], strict=True):
            runs = [case["runs"][method]] if method in challenge.METHODS else extra["runs"][method]
            for run in runs:
                if run.get("height") is not None and run["height"] <= challenge.CAPACITY:
                    fits += 1
                    at_peak += int(run["height"] == case["peak_bytes"])
        total = len(corpus) * trials
        lines.append(f"| {label} | {short} | {fits}/{total} | {at_peak}/{total} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerun", action="store_true", help="also solve all 18 ArenaPlan inputs and verify saved claims")
    print(render(rerun=parser.parse_args().rerun), end="")
