# SPDX-License-Identifier: Apache-2.0
"""Measure peak live Python allocations separately from wall time and worker RSS."""

import gc
import tracemalloc

import arenaplan as ap
from benchmarks import challenge, compare, other_planners


def measure(instance: ap.Instance, budget: int) -> int:
    """Trace a warm public solve and the same placement check as the worker."""
    # Load any lazy dependencies before tracing and start with empty free lists.
    ap.solve(instance, auto=True, work_budget=budget)
    gc.collect()
    tracemalloc.start()
    try:
        result = ap.solve(instance, auto=True, work_budget=budget)
        heights = ap.pool_heights(instance, result["placement"])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    replay = ap.verify_evidence(instance, result, work_budget=0)
    if (replay["status"] != "checked feasible" or replay["pool_heights"] != heights
            or sum(heights.values()) != compare.live_bound(instance)):
        raise ValueError(f"{instance.name}: failed to reproduce the checked minimum")
    return peak


if __name__ == "__main__":
    print("case,peak_traced_bytes")
    for label, raw, _ in compare.corpus():
        print(label, measure(ap.parse_instance(raw), compare.BUDGET), sep=",")
    for label, (instance, _) in other_planners.inputs(None).items():
        print(label, measure(instance, challenge.SETTINGS["search_budget"]), sep=",")
