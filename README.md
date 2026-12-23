# ArenaPlan

ArenaPlan assigns fixed byte offsets to buffers whose lifetimes are known
in advance. Give it the layout you use today. It checks that layout first
and, by default, rejects any replacement that would grow even one pool.

Use it offline for inference arenas, packet processing, audio pipelines or
bounded service scratch space. The Python library and CLI need only the
standard library at runtime. The target can consume the resulting offsets
without running Python or a solver.

## Benchmarks

**ArenaPlan reached the proven minimum on all 18 inputs using Python alone.**
Across [Google MiniMalloc's challenging suite A–K](https://github.com/google/minimalloc/tree/9f5cf810fec4494df473c23cffd0567989e81b69/benchmarks/challenging)
(154–454 buffers), ArenaPlan used a median of **144 search steps** and
took a median of **5.67 ms**. The [seven smaller traces](benchmarks/results.md)
(3–32 buffers) each took one search step. Their median time was **0.30 ms**.
They cover a pipeline, audio processing, an ExecuTorch graph and four
inference models.

ArenaPlan recorded the lowest median wall time and peak worker RSS in
both suites. **Worst-case wall time on A–K remains higher** than the
three greedy or single-iteration planners. None of their A–K layouts
fit in 1 MiB.

### Memory needed on the target

**Minimum** means a checked layout uses exactly the bytes needed
simultaneously. **Arena** gives the smallest and largest returned layouts,
including those over the 1 MiB limit. The seven smaller traces needed
7 to 55,296 bytes. Counts include one attempt per input and configuration,
except for three independent idealloc trials per input.

| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum | A–K arena (KiB) |
| --- | ---: | ---: | ---: | ---: |
| ArenaPlan | 7/7 | 11/11 | 11/11 | 963–1,024 |
| MiniMalloc minimize | 7/7 | 8/11 | 8/11 | 1,015–1,024 |
| MiniMalloc fit | 7/7 | 11/11 | 8/11 | 1,023–1,024 |
| TFLite Micro | 7/7 | 0/11 | 0/11 | 1,268–1,444 |
| ExecuTorch | 6/7 | 0/11 | 0/11 | 1,305–1,855 |
| idealloc | 21/21 | 0/33 | 0/33 | 1,261–1,444 |

### Planning cost

Work and wall time show the **median (maximum)** per attempt. A single
count means every attempt used the same amount of work. Memory columns
show the highest peak resident set size (RSS) across attempts.

| Suite | Planner | Work | Wall time (ms) | Worker (MiB) | Child (MiB) |
| --- | --- | ---: | ---: | ---: | ---: |
| A–K | ArenaPlan | 144 (93,725) steps | 5.67 (637.56) | 22.5 | — |
| A–K | MiniMalloc minimize | 15,434 (317,972) backtracks | 2,313.53 (5,001.43) | 33.0 | — |
| A–K | MiniMalloc fit | 13,006 (153,368) backtracks | 1,724.65 (2,837.42) | 34.9 | — |
| A–K | TFLite Micro | 296 (454) placements | 11.44 (15.03) | 23.2 | 22.8 |
| A–K | ExecuTorch | 296 (454) placements | 14.66 (32.38) | 480.3 | 175.0 |
| A–K | idealloc | 1 iteration | 13.29 (20.26) | 25.6 | 25.0 |
| 7 traces | ArenaPlan | 1 step | 0.30 (0.81) | 21.7 | — |
| 7 traces | MiniMalloc minimize | 8 (15) backtracks | 3.22 (4.04) | 30.2 | — |
| 7 traces | MiniMalloc fit | 0 backtracks | 2.84 (6.36) | 29.8 | — |
| 7 traces | TFLite Micro | 5 (32) placements | 8.71 (10.08) | 22.5 | 22.3 |
| 7 traces | ExecuTorch | 5 (32) placements | 0.73 (1.95) | 476.2 | 174.5 |
| 7 traces | idealloc | 1 iteration | 7.76 (20.69) | 24.8 | 24.2 |

**Work** uses [different units for each algorithm](docs/benchmarks.md#reading-the-scorecard).
One ArenaPlan step can cover a full greedy pass. The search limit was
100,000 steps on A–K and 1,000 on smaller traces. MiniMalloc counts
backtracks, with a five-second limit per mode. TFLite Micro and ExecuTorch
return one offset per buffer in a single greedy pass. The idealloc bridge
requests one iteration per trial.

**Wall time** covers translation, planning and checking after framework
imports on a Snapdragon X2 Elite Extreme running ARM64 Linux under WSL2.
It includes unsuccessful attempts. ArenaPlan now loads its built-in
search engine at import time, before this clock starts.
**Worker** uses Linux `VmHWM`, including Python and imported libraries.
The [measurement notes](docs/benchmarks.md#reading-the-scorecard)
explain why the old counter could include the launcher's memory.
**Child** is the largest child process peak, if any. The peaks
can occur at different times and should not be added. The target uses
precomputed offsets and needs no planner process.

Using the same worker counter on the [previous revision](docs/benchmarks.md#python-allocations),
the peaks were 29.4 MiB on A–K and 28.1 MiB on the smaller traces.
Peak traced Python allocations fell on all 18 inputs. The largest A–K
peak fell by **62%** and the largest small-trace peak by **49%**.

On [case J](docs/benchmarks.md#work-and-wall-time-by-case), MiniMalloc fit
placed 409 buffers in **1,024 KiB in 598.99 ms**. ArenaPlan used
**966 KiB in 637.56 ms** after 93,725 steps. Twenty buffers need all
966 KiB at the same tick. MiniMalloc minimize returned no layout on D, E
or J. Taking the better of both modes gives nine minima on A–K. The three
planners without a capacity parameter exceeded 1 MiB on every A–K trial.

These are fixed, single-pool development inputs. See [how to remeasure
each planner](docs/benchmarks.md#reproduce-the-measurements). From a
checkout, this offline command checks the saved layouts, reruns ArenaPlan
on all 18 inputs and prints the recorded timings and memory peaks.

```sh
python -m benchmarks.scorecard --rerun
```

### Additional workloads

Two additional suites cover larger tilings and explicit conflicts.
ArenaPlan reached the checked minimum on all 25 [OmniMalloc
tilings and pinwheels](docs/omnimalloc.md). On 213 [PyPTO captures](docs/pypto.md),
it proved 179 layouts optimal and proved that 34 could not fit at the
recorded capacities. This comparison preserves hard constraints and
measures pool bytes only. It excludes synchronization penalties.
The [two-pool experiment](docs/benchmarks.md#additional-workloads)
measures the effect of the new automatic strategies separately.

## Try it

With Python 3.12 or newer, run directly from a checkout.

```sh
git clone https://github.com/symbiogenesis/ArenaPlan.git
cd ArenaPlan
python -m arenaplan demo
```

The demo models four workers. Each worker uses 4 MiB of scratch, then
3 MiB, and never needs both at once. Workers can overlap, so each keeps
its own slot. The checked layout uses **16 MiB instead of 28 MiB**.
These are constructed buffer sizes. A real device may need additional
memory for alignment, metadata, and work still in flight.

To install the library and the `arenaplan` command in your environment,
run `python -m pip install .` from the checkout.

## See why two buffers can share bytes

The [pipeline](examples/instance.json) starts with a
[9-byte layout](examples/baseline.json). Decode and filter occupy 7 bytes
together at tick 1. At tick 2 decode has finished, so encode can reuse its
first two bytes.

```text
                         time                    scratch bytes
                      0  1  2  3               0 1 2 3 4 5 6
decode     4 bytes    #  #  .  .     tick 1    D D D D F F F
filter     3 bytes    .  #  #  .     tick 2    E E . . F F F
encode     2 bytes    .  .  #  #
```

Produce a layout and independently replay its optimality claim.

```sh
python -m arenaplan plan --instance examples/instance.json --baseline examples/baseline.json --two-stack --two-stack-max-objects 3 --certify --json > result.json
python -m arenaplan verify --instance examples/instance.json --evidence result.json
```

The result is `checked optimal` at **7 bytes**. Its `placement` array is
the usable layout. Keep the complete result for replay. If decode can
remain active through tick 2, extend its interval to `[0, 3)`. The
7-byte layout then fails the overlap check.

## Use the Python API

```python
import json
from pathlib import Path

import arenaplan as ap

def read(name):
    return json.loads(Path("examples", name).read_bytes())

instance = ap.parse_instance(read("instance.json"))
candidate = ap.TwoStackCandidate(max_objects=3)
result = ap.plan(instance, read("baseline.json"), candidates=[candidate], certify=True)
assert result["placement"] is not None
assert ap.verify_evidence(instance, result)["status"] == "checked optimal"
print(result["placement"])
```

You can also supply candidate arrays or callables that take an instance
and return an array. A rejected candidate or a failed callback leaves
the checked incumbent available. An invalid baseline stops planning.
Use `ap.solve(instance, mode="global")` without a baseline to let the
search trade bytes between pools up to their capacities. Try
`ap.plan(instance, baseline, auto=True)` for automatic candidate selection.

If individual reservations can change, `plan --allow-pool-regression`
or `ap.plan(instance, baseline, auto=True, allow_pool_regression=True)`
waives per-pool baseline protection. A pool may grow only for a strictly
smaller total. All physical capacities and placement constraints still
apply. Keep the [default protection](docs/planning.md#when-a-pool-may-grow)
for FreeHold island budgets.

## Explore the examples

```sh
python -m arenaplan solve --instance examples/instance.json --mode global --auto --certify
python -m viewer --output pipeline.html
```

Open `pipeline.html` locally. Select **encode** to see the reused bytes,
then extend decode by one tick to see the overlap. The
[viewer](docs/viewer.md) runs from a checkout or source archive.

The [workload comparison](docs/benchmarks.md) includes four model traces,
an ExecuTorch export and a PCM audio processor. The model checks compare
actual output bytes after changing the planner. The records describe
the inputs and exactly which arena bytes were counted.

## Choose a starting point

| Goal | Entry point |
| --- | --- |
| Validate offsets from another allocator | [Input format and placement checks](docs/planning.md#input-format) |
| Improve an existing layout | [Selection, search and replay](docs/planning.md#selection-and-evidence) |
| Pack crossing lifetimes at peak live load | [Two-stack placement](docs/planning.md#two-stack-placement) |
| Account for retained references and device work | [Contracts and resource budgets](docs/contracts.md) |
| Use MiniMalloc, ExecuTorch or TFLite Micro | [Optional adapters](docs/adapters.md) |
| Compare a native idealloc candidate | [Rust bridge and checked fallback](docs/adapters.md#idealloc) |
| Produce or replay a native LRAT certificate | [Optional certificate backend](docs/certificates.md) |
| Migrate saved evidence or validate file shapes | [JSON schemas and scope](docs/formats.md) |
| Compare placement decisions across implementations | [HoldFast and TFLite Micro cross-checks](docs/cross-check.md) |
| Replay a placement or a small SAT query in Rocq | [Placement model](docs/placement-proof.md) and [query model](docs/query-proof.md) |
| Inspect the conditional Rocq results | [Models and proof scope](docs/contracts.md#rocq-models) |

**Scope matters.** A plan is valid for the lifetimes, conflicts, pool
limits and alias relationships you supply. ArenaPlan cannot discover an
omitted device access or establish that your program follows its contract.
Exact search and replay can grow exponentially. A budget cutoff leaves
the stronger claim unknown.

## Development and origin

See the [changelog](CHANGELOG.md) for release history and the
[contributor guide](CONTRIBUTING.md) for release and proof checks.

Run `python -m unittest discover -v` from a checkout. To build the source
archive and wheel, run `uv build`. No framework installation or network
access is required for the Python tests.

ArenaPlan originated in [FreeHold](https://github.com/symbiogenesis/FreeHold).
It has its own Python API, CLI, tests and release history. See
[NOTICE](NOTICE) for the source revision and attribution.
Code, data and proof sources use [Apache-2.0](LICENSE.md).
Documentation uses [CC BY 4.0](LICENSE-docs.md).
