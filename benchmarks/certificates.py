# SPDX-License-Identifier: Apache-2.0
"""Measure SAT query construction and witness round trips on the mixed suite.

No native solver is required. Successful encoding does not prove optimality.
"""

import argparse
import json
import random

import arenaplan as ap
from arenaplan import certificates as cert
from benchmarks.portfolio import BUDGET, SEED, mixed_case


def measure(count: int = 200) -> dict[str, object]:
    if count < 1:
        raise ValueError("expected a positive case count")
    rng = random.Random(SEED)  # noqa: S311 - reproducible synthetic workloads
    rows = []
    for index in range(count):
        instance = mixed_case(rng, index)
        placement = ap.solve(instance, auto=True, work_budget=BUDGET)["placement"]
        cost = sum(ap.pool_heights(instance, placement).values())
        row = {"case": index, "cost": cost}
        for query, bound in (("strict", cost - 1), ("inclusive", cost), ("fit", None)):
            encoding = cert.encode(instance, objective_bound=bound)
            row[query] = {"variables": encoding.variable_count, "clauses": len(encoding.clauses),
                          "work": encoding.work}
            if query != "strict":
                witness = cert.assignment_for_placement(instance, encoding, placement)
                if cert.decode_assignment(instance, encoding, list(witness)) != placement:
                    raise ValueError(f"{index}: witness round trip changed the layout")
        rows.append(row)
    maxima = {query: {key: max(row[query][key] for row in rows)
                      for key in ("variables", "clauses", "work")}
              for query in ("strict", "inclusive", "fit")}
    return {"seed": SEED, "planner_steps": BUDGET, "maxima": maxima, "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=200)
    print(json.dumps(measure(parser.parse_args().cases), indent=2))
