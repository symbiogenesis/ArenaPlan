# SPDX-License-Identifier: Apache-2.0
"""Recheck retained layouts and print the benchmark comparison without native tools."""

import argparse
import json
from statistics import median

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
    if "search_work" in run and result["evidence"]["search_work"] != run["search_work"]:
        raise ValueError(f"{instance.name}: ArenaPlan did not reproduce the search work")


def _costs(method: str, runs: list[dict], clock: str, *, summary: bool = False) -> str:
    """Include every attempt, even if the planner returned no usable layout."""
    field, unit = compare.WORK[method]
    rss = "worker_kib" if any("worker_kib" in r for r in runs) else "host_kib"
    for run in runs:
        for key in (field, clock, rss, "child_kib"):
            if type(run.get(key)) is not int or run[key] < 0:
                raise ValueError(f"{method}: missing or invalid {key}")
    times = [r[clock] / 1_000_000 for r in runs]
    typical = f"{median(times):,.2f}"
    if summary:
        return f"{typical} ms"
    work = [r[field] for r in runs]
    if min(work) == max(work):
        count = f"{work[0]:,} {unit.removesuffix('s') if work[0] == 1 else unit}"
    else:
        count = f"{median(work):,} ({max(work):,}) {unit}"
    wall = f"{typical} | {max(times):,.2f}"
    worker = max(r[rss] for r in runs) / 1024
    child = max(r["child_kib"] for r in runs) / 1024
    return f"{wall} | {worker:.1f} | {format(child, '.1f') if child else '—'} | {count}"


def render(*, rerun: bool = False, summary: bool = False) -> str:
    traces, hard, others = (json.loads((compare.HERE / name).read_bytes())
                            for name in ("results.json", "challenge.json", "other_planners.json"))
    corpus = other_planners.inputs(None)
    # These renderers check original inputs, each placement and every saved proof.
    compare.render(traces)
    challenge.render(hard)
    other_planners.render(others, corpus)
    # Keep legacy reports replayable, but do not mix pre-exec-inclusive
    # and executable-only peaks across different methods or input suites.
    metrics = {"worker_kib" in run for report in (traces, hard, others) for case in report["cases"]
               for group in case["runs"].values() for run in (group if isinstance(group, list) else [group])}
    if len(metrics) > 1:
        raise ValueError("inconsistent worker RSS measurements")
    if rerun:
        for (_, raw, _), case in zip(compare.corpus(), traces["cases"], strict=True):
            run, = case["runs"]["ArenaPlan"]
            _rerun(ap.parse_instance(raw), compare.BUDGET, run)
        for (instance, _), case in zip(corpus.values(), hard["cases"], strict=True):
            _rerun(instance, challenge.SETTINGS["search_budget"], case["runs"]["ArenaPlan"])

    if summary:
        lines = ["| Planner | Fits 1 MiB (A–K) | Optimal (A–K) | Median (A–K) | Optimal (small) | Median (small) |",
                 "| --- | ---: | ---: | ---: | ---: | ---: |"]
    else:
        lines = ["| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum | A–K arena (KiB) |",
                 "| --- | ---: | ---: | ---: | ---: |"]
    large_costs, small_costs = [], []
    for method in ("ArenaPlan", "MiniMalloc", "MiniMalloc fit", *other_planners.TRIALS):
        trials = other_planners.TRIALS.get(method, 1)
        label = "MiniMalloc minimize" if method == "MiniMalloc" else method
        groups = [case["runs"][method] for case in traces["cases"]]
        if len(groups) != 7 or any(len(group) != trials for group in groups):
            raise ValueError(f"{method}: incomplete seven-trace comparison")
        small = [run for group in groups for run in group]
        optimal = sum("optimality" in run for run in small)

        key = "MiniMalloc min" if method == "MiniMalloc" else method
        large = []
        fits = at_peak = 0
        for case, extra in zip(hard["cases"], others["cases"], strict=True):
            runs = [case["runs"][key]] if key in challenge.METHODS else extra["runs"][key]
            large.extend(runs)
            for run in runs:
                if run.get("height") is not None and run["height"] <= challenge.CAPACITY:
                    fits += 1
                    at_peak += int(run["height"] == case["peak_bytes"])
        clock = "worker_ns" if key in challenge.METHODS else "planning_ns"
        large_cost = _costs(method, large, clock, summary=summary)
        small_cost = _costs(method, small, "planning_ns", summary=summary)
        if summary:
            lines.append(f"| {label} | {fits}/{len(large)} | {at_peak}/{len(large)} | {large_cost} | "
                         f"{optimal}/{len(small)} | {small_cost} |")
            continue
        heights = [r["height"] / 1024 for r in large if r.get("height") is not None]
        arena = f"{min(heights):,g}–{max(heights):,g}" if heights else "—"
        lines.append(f"| {label} | {optimal}/{len(small)} | {fits}/{len(large)} | "
                     f"{at_peak}/{len(large)} | {arena} |")
        large_costs.append(f"| {label} | {large_cost} |")
        small_costs.append(f"| {label} | {small_cost} |")

    if summary:
        return "\n".join(lines) + "\n"
    lines.extend(["", "### Planning cost", "",
                  "Work shows the median count, with the maximum in parentheses when",
                  "counts vary. [Work units](#reading-the-scorecard) differ by planner."])
    for title, rows in (("MiniMalloc challenging suite A–K (154–454 buffers)", large_costs),
                        ("Seven smaller traces (3–32 buffers)", small_costs)):
        lines.extend(["", f"#### {title}", "",
                      "| Planner | Median (ms) | Max (ms) | Worker (MiB) | Child (MiB) | Work |",
                      "| --- | ---: | ---: | ---: | ---: | ---: |", *rows])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerun", action="store_true", help="also solve all 18 ArenaPlan inputs and verify saved claims")
    parser.add_argument("--summary", action="store_true", help="print the compact README table")
    args = parser.parse_args()
    print(render(rerun=args.rerun, summary=args.summary), end="")
