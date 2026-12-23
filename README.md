# ArenaPlan

ArenaPlan assigns fixed byte offsets to buffers whose lifetimes are known
in advance. Give it the layout you use today. It checks that layout first
and, by default, rejects any replacement that would grow even one pool.

Use it offline for inference arenas, packet processing, audio pipelines or
bounded service scratch space. The Python library and CLI need only the
standard library at runtime. The target can consume the resulting offsets
without running Python or a solver.

## Benchmarks

**ArenaPlan reached the proven minimum on all 18 benchmark inputs.**
ArenaPlan fit all 11 cases in
[Google MiniMalloc's challenging suite](https://github.com/google/minimalloc/tree/9f5cf810fec4494df473c23cffd0567989e81b69/benchmarks/challenging)
in 1 MiB each, using Python alone. The other seven traces cover a
pipeline, audio processing, an ExecuTorch graph and four inference models.

| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum |
| --- | ---: | ---: | ---: |
| ArenaPlan | 7/7 | 11/11 | 11/11 |
| MiniMalloc minimize | 7/7 | 8/11 | 8/11 |
| MiniMalloc fit | — | 11/11 | 8/11 |
| TFLite Micro | 7/7 | 0/11 | 0/11 |
| ExecuTorch | 6/7 | 0/11 | 0/11 |
| idealloc (3 trials per input) | 21/21 | 0/33 | 0/33 |

**Minimum** means a legal layout matches the bytes required simultaneously.
The checker replays that argument for every planner. Taking the better of
MiniMalloc's two runs per case gives 9 minima on A–K. On D and J,
ArenaPlan used 963 and 966 KiB respectively. MiniMalloc used 1,024 KiB
on each. On J, 20 buffers need all 966 KiB at the same tick. The
[checked layout](docs/benchmarks.md#minimalloc-challenging-suite) fits
all 409 buffers in that space.

These results cover fixed, single-pool traces used during development.
ArenaPlan had 100,000 search steps on A–K. Each MiniMalloc mode had
five seconds per case. The other three planners received no capacity
parameter. We checked the sizes they returned against the same limit.
[See every case, timing, refusal and run setting](docs/benchmarks.md).

Replay the results and rerun ArenaPlan on all 18 inputs offline from a checkout.

```sh
python -m benchmarks.scorecard --rerun
```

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
