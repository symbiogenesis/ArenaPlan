# Reducing the cost of reusing addresses

Some accelerators need extra synchronization when a later buffer
overwrites an earlier buffer. Supply a positive integer penalty for
each pair whose address reuse you want to discourage. The planner
automatically searches for a cheaper placement when given penalties,
a checked initial layout and a positive planning budget.

Two buffers may share bytes only when the hard constraints allow it.
Keep all required synchronization, lifetimes and explicit conflicts
in the model or the consuming runtime. A penalty never authorizes an
unsafe reuse. The score is a proxy for performance. Measure actual
execution on the target before selecting a memory budget.

## Choosing a ceiling

By default, `solve` and `plan` first optimize bytes as usual. The reuse
pass can use only the pool heights achieved by that search. This keeps
per-pool protection in `plan` and the [total-only guarantee](planning.md#when-a-pool-may-grow)
if you enabled it. A zero search budget prevents any new reuse moves.

For an explicit tradeoff, use `solve(mode="limited", pool_limits=...)`.
The reuse pass can spend up to those ceilings for a lower penalty.
The following two buffers use consecutive ticks. They fit in four
bytes, with cost seven. With eight bytes available the planner can
place them side by side, reducing the cost to zero.

```python
import arenaplan as ap

instance = ap.parse_instance({
    "name": "handoff",
    "pools": [{"id": "s", "capacity": 8}],
    "buffers": [
        {"id": "a", "size": 4, "intervals": [[0, 1]], "allowed_pools": ["s"]},
        {"id": "b", "size": 4, "intervals": [[1, 2]], "allowed_pools": ["s"]},
    ],
})
weights = [["a", "b", 7]]
compact = ap.solve(instance, auto=True, reuse_penalties=weights)
separate = ap.solve(instance, auto=True, reuse_penalties=weights,
                    mode="limited", pool_limits={"s": 8})
for result in (compact, separate):
    rows = result["placement"]
    print(ap.pool_heights(instance, rows), ap.reuse_cost(instance, rows, weights))
```

Each triple contains two existing buffer IDs and an integer from 1
through 2⁶³ − 1. List each unordered pair once. The two buffers must
belong to different roots. Any positive overlap in the same pool costs
the full weight once. Adjacent spans, empty spans and separate pools
incur no cost. For a view, the actual member span is scored.

## What the result means

`evidence.reuse` records `pair_count`, `initial_cost`, `cost`,
`initial_pool_heights`, `pool_heights`, `pool_limits`, `work` and
`budget`. The initial values describe the layout entering the reuse
pass. Check the reported cost independently with `ap.reuse_cost` and
the original weights. This function checks placement feasibility
before computing the overlap score.

[Certification and replay](planning.md#certification-and-replay)
still concern placement and byte extents. A placement spending more
bytes to avoid a penalty can remain `checked feasible` even with
`certify=True`. A byte optimum carries no proof of minimum penalty.
The penalty weights are separate from the instance digest. Keep them
with your benchmark inputs for rescoring.

## How the search works

The [reuse pass](../arenaplan/reuse.py) moves a root and all its views
together. For each eligible pool it computes the ranges of root starts
that would cause hard conflicts or activate weighted overlaps. It
rounds both ends of each range to the family's valid alignment progression.
A sweep of those endpoints finds the cheapest legal position against
the fixed neighbors, even when the byte address space is very large.
Ties favor less total growth and then earlier pool IDs and offsets.

When no single move improves the result, the pass tries packing groups
in different orders and moving a penalized family with a potential
blocker. Every accepted change is checked against the original instance
and ceilings. Each attempted family insertion costs one step, including
a failed insertion. The pass gets a separate budget of at most four
times the planning budget, capped at 16,384 insertions. No step count
predicts elapsed time. A move can involve many neighbors and alignments.

The design draws on Böhnlein's [Dynamic Storage Allocation with Reuse
Penalties](https://visaworkshop.github.io/2026/papers/VISA2026-03-P018-Boehnlein.pdf)
and the [dsa-solver pair cost model](https://github.com/tonibohnlein/dsa-solver/blob/a3a3bd161e643c5f86b9a6d52837736477d5d17f/docs/structured_problem_schema_v1.md#reuse-cost-model).

## Reproduce the PyPTO experiment

Use the [pinned dsa-solver checkout](pypto.md#run-the-two-suites).
The command checks the original report, then restores the omitted
weights from the verified captures for a separate comparison.
The existing peak-byte reports and scorecard keep their original scope.

```sh
python -m benchmarks.pypto reuse benchmarks/pypto-seed0.json.gz --source build/dsa-solver
python -m unittest tests.test_reuse -v
```

Of the 26 captures with penalties, 12 were checked infeasible at
physical capacity. The other 14 contain 210 weighted pairs. At 1,000
planning steps the following totals apply to those 14 cases. Extra
space is allowed above each recorded pool height up to its capacity.
The final column sums the actual increases across all pools and cases.

| Allowed extra per pool | Cases with lower cost | Original cost | New cost | Total bytes added |
| --- | ---: | ---: | ---: | ---: |
| 0 | 0 | 58 | 58 | 0 |
| 4 KiB | 11 | 58 | 36 | 38,912 |
| 8 KiB | 12 | 58 | 33 | 55,296 |
| Up to capacity | 12 | 58 | 30 | 194,560 |

No measured case increased its penalty. These totals describe the
pinned layouts and supplied costs only. They do not measure device latency.
