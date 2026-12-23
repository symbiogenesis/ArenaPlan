# Feasible stress cases

[The stress driver](../benchmarks/stress.py) constructs a legal placement
before it asks ArenaPlan to solve anything. A missed fit therefore identifies
a search limitation under the chosen budget. A result of `checked infeasible`
contradicts the construction and stops the benchmark.

## Run and replay

Use the repository root with Python 3.12 or newer. The driver needs no
network access, native solvers or additional packages.

```sh
python -m benchmarks.stress
python -m benchmarks.stress --seed 42 --count 20 --probes 5 --save stress.json
python -m benchmarks.stress --replay stress.json
python -m benchmarks.stress --frozen stress.json --work-budget 5000 --memory
python -m unittest tests.test_stress -v
```

The default run measures four cases per family with 500 search steps
each. `--save` writes a new file containing the generator parameters,
selected trial indices, solver results and measurements. `--replay`
regenerates and checks each construction and replays each saved fit
with a Cartesian budget of zero. It runs neither selection nor planning.
Use the same generator revision and Python version to reproduce random
choices. An instance digest mismatch stops replay.

Use `--frozen` for comparisons across search changes. It checks the
saved report, reuses its seed, count, probe count and selected trials,
and runs the current solver with the requested work budget. For a
comparison at equal work, pass the same `--work-budget` to both runs.
Repeating selection with a different planner can change which cases
are kept. Choose fresh seeds for independent evaluations and keep
real traces such as the [PyPTO captures](pypto.md) separate.

## Constructions

Both families have 24 roots and four displaced views. Pools contain
an interior reservation. Buffer sizes, gaps, alignments, lifetimes
and eligible pools vary across cases. The driver derives each
alignment from a valid start, assigns one fixed pool and offset,
and includes both fixed-pool and movable buffers. A view remains
live for one tick after its root stops being used. Explicit edges
separate pairs with disjoint lifetimes whose witness ranges lie
apart in the same pool.

The driver shuffles IDs and input order, validates the witness through
`pool_heights`, then supplies only the instance to `solve`. Except
for the single pin, the planner receives no construction offsets.
The witness gives a feasible upper bound and can itself be improved.

* **Tiles** uses two pools. Every four ticks the driver repartitions
  each side of each reservation between two new buffers. For each
  measured case the default selector tests three candidate inputs
  at 48 steps apiece. It prefers a missed fit, then the greatest
  ratio of returned bytes to witness bytes, then the most work.
  The earliest trial breaks any remaining tie. The selector never
  uses wall time or memory measurements.
* **Relay** uses three pools with staggered releases. Each spatial
  lane alternates between a recurring buffer with two live intervals
  and another buffer occupying the time between them. This family
  uses a separate seed stream. The selector never probes it. Treat
  published cases as development inputs once used to tune the solver.

## Reading the results

* **Fits** counts successful independent replays. **Optimal** counts
  the subset with checked byte minima. Misses retain `unknown` status.
* **Smaller / equal / larger** compares the sum of pool heights with
  each construction. **Bytes** and **Witness** total those sums on
  exactly the cases that fit. Compare the same cases across runs,
  since finding an additional fit can raise both aggregates.
* **Gap** sums zero for checked optima and, for other fits, the
  difference between the returned bytes and a conservative floor.
  The floor is simultaneous live root bytes at the busiest tick
  plus all reserved bytes. It omits extra edges, live views, pins
  and alignment padding. A positive gap can overstate possible savings.
* **Work** sums deterministic search steps. Median and nearest-rank
  p95 include all measured solves, even misses. With four samples,
  p95 is the maximum. The timer covers the public `solve` call
  including certification with zero Cartesian tuples. Generation,
  selection and subsequent replay are outside the timer.
* **Peak Python bytes** is available with `--memory`. A second
  solve runs under `tracemalloc` and must reproduce the timed result.
  Each row reports the highest peak among its traced runs. This
  excludes interpreter startup and untraced native memory.
  Saved timings, work counts and allocation peaks remain observations.
  Replay checks the placements and claims without authenticating those
  measurements or the selection history.
