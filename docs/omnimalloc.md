# OmniMalloc workloads and SuperMalloc comparison

The [runner](../benchmarks/omnimalloc_run.py) measures ArenaPlan on 25
generated problems and the eleven [MiniMalloc challenging inputs](benchmarks.md#minimalloc-challenging-suite).
Every problem uses one 1 MiB pool, byte alignment, positive sizes and
half-open lifetimes. No planner receives a baseline or a construction layout.

The [retained run](../benchmarks/omnimalloc.json) used CPython 3.14.4
on Linux ARM64 under WSL2. ArenaPlan used 100,000 search steps per input.
SuperMalloc had five seconds per call. The native settings change the
search policy as well as the amount of parallelism.

| Planner | Pinwheel minima | Tiling minima | A–K minima | Total fits | Total minima |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 21/21 | 4/4 | 11/11 | 36/36 | 36/36 |
| SuperMalloc, one thread | 4/21 | 4/4 | 0/11 | 8/36 | 8/36 |
| SuperMalloc, six threads | 15/21 | 4/4 | 9/11 | 29/36 | 28/36 |

The [previous ArenaPlan revision](https://github.com/symbiogenesis/ArenaPlan/commit/4a3a32f61a0848f9af9f018bbf542a1236a0d8bc)
proved 11 pinwheel minima and all four tiling minima at the same budget.
The other ten pinwheels were unresolved. In earlier development runs
SuperMalloc's single-thread fit count varied between seven and eight.
These counts describe fixed development problems and specific runs.

From a source checkout, measure ArenaPlan and replay the report offline.
Use an existing directory for the output file.

```sh
python -m benchmarks.omnimalloc_run table benchmarks/omnimalloc.json
python -m benchmarks.omnimalloc_run measure arena.json
python -m benchmarks.omnimalloc_run table arena.json
```

Select a group with `--suite`. The default `all` includes 36 cases.

| Suite | Buffers per case | Seeds | Cases |
| --- | --- | --- | ---: |
| `pinwheel` | 65, 129, 257, 513 | 42–44 | 12 |
| `holdout` | 65, 129, 257 | 45–47 | 9 |
| `tiling` | 64, 128, 256, 512 | 42 | 4 |
| `challenge` | 154–454 | Pinned A–K CSVs | 11 |

[OmniMalloc's generators](https://github.com/fpedd/omnimalloc/tree/1034107e63919c09701f9490f6de679ee613d567/src/python/omnimalloc/benchmark/sources)
subdivide a rectangle spanning time and addresses. A tiling split makes an
edge-to-edge cut. A pinwheel split surrounds a central tile with four blades.
Both produce a construction whose extent equals the peak demand.
The [fixture](../benchmarks/omnimalloc_inputs.json) stores each tile as
`[start, end, size, construction_offset]` in generator order, with the array
index as its ID. The runner checks the fixture digest, original layouts,
capacities and live peaks before discarding the offsets. The second set of
pinwheel seeds was held back during the initial budget experiment. All
these inputs are now public development cases.

## Include SuperMalloc

Build [OmniMalloc 1.0.0](https://pypi.org/project/omnimalloc/1.0.0/) from
source in a Python 3.15 environment with Python development headers,
CMake and a C++20 compiler. Only generating inputs and running SuperMalloc
require this package. The following commands regenerate the fixture into
a new file, check its SHA-256 against the pin, and compare two thread settings.

```sh
python -m pip install --no-binary omnimalloc "omnimalloc==1.0.0"
python -m benchmarks.omnimalloc_run generate generated.json
python -m benchmarks.omnimalloc_run measure results.json --threads 1 6 --seconds 5 --work-budget 100000
python -m benchmarks.omnimalloc_run table results.json
```

The reviewed release is Apache-2.0, published from
[commit 1034107](https://github.com/fpedd/omnimalloc/tree/1034107e63919c09701f9490f6de679ee613d567).
The runner checks the [Python search policy](https://github.com/fpedd/omnimalloc/blob/1034107e63919c09701f9490f6de679ee613d567/src/python/omnimalloc/allocators/supermalloc.py)
digest and records the platform-specific extension digest. Use only trusted
packages. For reproduction, the CPython 3.14 Linux ARM64 wheel used to
generate the fixture had SHA-256
`82093bee35a1ab590421a664fdd4b190dc7df875f46c554c7e42f47a28c9a051`.

ArenaPlan uses `solve(auto=True)` with a deterministic step budget.
SuperMalloc takes a time budget per call and no capacity argument.
Changing its thread count also changes which bounds it tries. With the
default three orderings, six threads allow an additional search at the
live-byte bound. Keep thread settings separate in comparisons.

The clock covers one public planning call per case and configuration,
excluding imports, input conversion, worker startup and the separate
ArenaPlan checks. Each SuperMalloc trial runs in a fresh process with a
wall limit of its budget plus 60 seconds. A solver may return a placement
at its internal deadline. A worker timeout or crash yields no layout.
For timing distributions or variable native results, repeat `measure`
into separate reports. These different stopping rules limit speed comparisons.

## Interpret the report

* **optimal** means the placement fits and the independent checker certifies
  and replays equality with the simultaneous live-byte bound at full capacity.
* **fit** means a checked layout fits above that bound. A smaller layout may exist.
* **over** records a geometrically valid SuperMalloc layout exceeding 1 MiB,
  checked using the sum of buffer sizes as a loose ceiling.
* **unknown**, **timeout**, **failed**, **unsupported** and **rejected**
  count as unsolved. None establishes infeasibility.

The JSON retains offsets in input order, budgets, per-call timing, ArenaPlan
work and source identities. `table` recomputes each placement result from
the pinned problems and reruns the checker for optimality. It cannot
authenticate execution history, timing, hashes or missing results.

## Use as a candidate

Use the installed adapter with either `ap.solve` or `ap.plan`. For a
parsed `instance`, the following tries SuperMalloc before the built-in
automatic strategies.

```python
from functools import partial

import arenaplan as ap
from arenaplan.supermalloc import candidate

native = partial(candidate, threads=6, seconds=5)
result = ap.solve(instance, candidates=[native], auto=True, certify=True)
```

The callback checks the original capacity and
accepts one unreserved pool of movable positive single-interval buffers
without aliases or extra conflicts. Every size must be divisible by each
alignment. The adapter divides sizes by the least common multiple of the
alignments and multiplies returned offsets by that unit. It never rounds a
size or changes lifetime endpoints. The callback runs synchronously in the
caller and has only SuperMalloc's internal timeout. Explicit candidates
run even at zero built-in search budget. Pass 1–256 threads and 1–3,600
whole seconds. Use a trusted installation of the native package.

Run `python -m unittest tests.test_omnimalloc -v` to check the offline
fixtures, adapter contract, failures and replay.
