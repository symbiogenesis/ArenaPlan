# SPDX-License-Identifier: Apache-2.0
"""Isolate the extra greedy orders and blocker repair on synthetic two-pool inputs.

Run python -m benchmarks.portfolio in a separate process. The ablations
temporarily replace the proposal generator. All variants spend their
remaining work in the same exact search, with no supplied incumbent.
"""

import argparse
import random
from itertools import islice
from statistics import mean
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _portfolio

SEED = 1
BUDGET = 1000


def mixed_case(rng: random.Random, index: int) -> ap.Instance:
    buffers = []
    for i in range(40):
        start = rng.randrange(32)
        size = rng.randrange(4, 65)
        alignment = rng.choice([1, 2, 4, 8, 16])
        duration = rng.randint(1, 12)
        pools = ["A", "B"] if rng.random() < 0.5 else [rng.choice(["A", "B"])]
        buffers.append({"id": str(i), "size": size, "alignment": alignment, "allowed_pools": pools,
                        "intervals": [[start, start + duration]]})
    return ap.parse_instance({"name": str(index), "buffers": buffers,
                              "pools": [{"id": p, "capacity": 10000} for p in "AB"]})


def _checked_total(instance: ap.Instance) -> int:
    result = ap.solve(instance, auto=True, work_budget=BUDGET)
    evidence = result["evidence"]
    if evidence["search_budget"] != BUDGET or not 0 <= evidence["search_work"] <= BUDGET:
        raise ValueError(f"{instance.name}: unexpected search budget")
    replay = ap.verify_evidence(instance, result, work_budget=0)
    if (replay["status"] not in ("checked feasible", "checked optimal")
            or replay["objective"]["mode"] != "global"
            or replay["pool_heights"] != evidence["pool_heights"]):
        raise ValueError(f"{instance.name}: expected a checked global placement")
    return sum(replay["pool_heights"].values())


def measure(count: int = 200) -> list[tuple[int, int, int]]:
    if count < 1:
        raise ValueError("expected a positive case count")
    rng = random.Random(SEED)  # noqa: S311 - deterministic synthetic cases
    propose = _portfolio.propose

    def orders_only(*args, **kwargs):
        # Only the sixth order needs a successful pool assignment hint.
        count = _portfolio.ORDER_COUNT if kwargs.get("assignment") else _portfolio.ORDER_COUNT - 1
        return islice(propose(*args, **kwargs), count)

    rows = []
    for index in range(count):
        instance = mixed_case(rng, index)
        with patch.object(_portfolio, "propose", lambda *args, **kwargs: iter(())):
            control = _checked_total(instance)
        with patch.object(_portfolio, "propose", orders_only):
            orders = _checked_total(instance)
        rows.append((control, orders, _checked_total(instance)))
    return rows


def render(rows: list[tuple[int, int, int]]) -> str:
    control, orders, full = zip(*rows, strict=True)
    total = sum(control)
    lines = [f"{len(rows)} synthetic two-pool cases, seed {SEED}, {BUDGET} steps per solve. "
             f"With the portfolio disabled, total pool extents sum to {total:,} bytes.",
             "", "| Compared with disabled | Smaller | Equal | Larger | Total bytes | Mean saving | Aggregate saving |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, costs in (("Extra orders", orders), ("Extra orders and repair", full)):
        savings = [(old - new) / old for old, new in zip(control, costs, strict=True)]
        wins, ties, losses = sum(x > 0 for x in savings), savings.count(0), sum(x < 0 for x in savings)
        lines.append(f"| {name} | {wins} | {ties} | {losses} | {sum(costs):,} | "
                     f"{mean(savings):.3%} | {(total - sum(costs)) / total:.3%} |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=200)
    print(render(measure(parser.parse_args().cases)))
