# Checked PyPTO and dsa-solver comparisons

[The benchmark driver](../benchmarks/pypto.py) measures the sum of pool
heights at fixed capacities. It runs ArenaPlan with `auto=True`, without
an incumbent, and can compare the same input with an explicitly configured
[dsa-bench](https://github.com/tonibohnlein/dsa-solver/tree/a3a3bd161e643c5f86b9a6d52837736477d5d17f).
The optional tool and its Apache-2.0 corpus remain upstream. No benchmark
command downloads software.

## Run the two suites

Without `--source`, the driver uses the eleven [pinned A–K inputs](benchmarks.md)
already in this checkout. For the PyPTO suite, point it at the following
revision of dsa-solver. Run these commands from the ArenaPlan repository root.

```sh
git clone https://github.com/tonibohnlein/dsa-solver.git build/dsa-solver
git -C build/dsa-solver checkout a3a3bd161e643c5f86b9a6d52837736477d5d17f
python -m benchmarks.pypto measure build/pypto.json --source build/dsa-solver
python -m benchmarks.pypto table build/pypto.json --source build/dsa-solver
python -m benchmarks.pypto measure build/dsa-ak.json
python -m benchmarks.pypto table build/dsa-ak.json
```

The ArenaPlan work budget defaults to 1,000 steps per PyPTO case and
100,000 per A–K case. Set `--work-budget` to change it. Measurement records
the global lower-bound certificates for all qualifying layouts and
demand-overflow certificates when ArenaPlan can independently prove that
an input has no fit. The table command needs only the source inputs and
saved report. It checks offsets, heights and case identities again and
replays each proof at the original capacities. Both commands use a zero
Cartesian replay budget. A search failure on its own remains `unknown`.

Both commands accept plain JSON or a gzip-compressed `.json.gz` file.
With the pinned checkout above, replay the two retained native comparisons
without building dsa-bench.

```sh
python -m benchmarks.pypto table benchmarks/pypto-seed0.json.gz --source build/dsa-solver
python -m benchmarks.pypto table benchmarks/pypto-seed1.json.gz --source build/dsa-solver
```

## Results at the recorded capacities

ArenaPlan reached 179 checked minima and proved the remaining 34 inputs
infeasible. The initial greedy pass found 172 minima, the pressure order
found five more and the last-use order found two. The following counts
use 1,000 ArenaPlan steps or 1,000 native iterations. Each minimum was
independently checked against the same peak-byte objective.
The [first](../benchmarks/pypto-seed0.json.gz) and
[second](../benchmarks/pypto-seed1.json.gz) reports record CPython 3.14.4
on Linux ARM64 under WSL2, the executable digest and all checked layouts.

With the same 1,000-step search and zero Cartesian replay budget, the
[previous revision](https://github.com/symbiogenesis/ArenaPlan/commit/4a3a32f61a0848f9af9f018bbf542a1236a0d8bc)
returned 101 checked minima, 78 additional feasible layouts and 34
unknowns. Of the 179 fits, seven are now smaller by a combined 5,792
bytes and 172 have the same total height. The stronger proofs account
for most of the increase in checked minima.

| Native policy | Fits per seed | Minima at seed 0 | Minima at seed 1 |
| --- | ---: | ---: | ---: |
| First fit | 179 | 172 | 172 |
| Local search | 179 | 178 | 179 |
| PyPTO structured search | 179 | 178 | 179 |
| TVM hill climb | 179 | 178 | 178 |
| XLA heap | 2 | 2 | 2 |

The XLA policy declined 211 inputs as unsupported. The other four
policies reported no fit on the same 34 inputs. ArenaPlan's proof
checks establish those negative results. Both local and structured
search matched all 179 minima in one run, so the one-case difference
at seed 0 depends on the seed.

## What the comparison preserves

The driver verifies a SHA-256 digest over the sorted relative paths and
file hashes of the [422 PyPTO and PyPTO-Lib captures](https://github.com/tonibohnlein/dsa-solver/blob/a3a3bd161e643c5f86b9a6d52837736477d5d17f/benchmarks/README.md).
It normalizes CRLF to LF. A missing, extra or modified JSON input fails
the check. The driver selects the `hard_v1` member of each of 209 pairs,
plus four unpaired fixtures. Only those 213 cases enter the comparison.
Of these, 78 have four fixed memory pools and 23 have a reserved region.

* Pool IDs and buffer IDs are separate numeric namespaces. Exported names
  can repeat. Capacities, alignments, reservations, half-open byte ranges
  and half-open live intervals are already in the required units.
* Every separation becomes an explicit conflict, even for disjoint
  lifetimes. The `hard_v1` policy includes experimental cross-pipe
  separations. Alias classes and pipeline groups are already materialized
  as buffers and constraints in the [schema-v1 captures](https://github.com/tonibohnlein/dsa-solver/blob/a3a3bd161e643c5f86b9a6d52837736477d5d17f/docs/structured_problem_schema_v1.md).
  The importer refuses unhandled constraints, including nonempty
  colocations, temporal exclusions and pins.
* **Both tools receive a peak-byte objective.** This is an explicit
  projection of the original cost objective. Of the selected inputs, 26
  retain 949 soft reuse penalties in total. The driver removes these from
  both problems and records the count per input. It keeps all hard
  separations. The native peak objective uses the largest individual
  pool height as a secondary tie-breaker. The table compares total bytes
  only. No result measures synchronization cost, pipeline performance
  or the original soft objective.

## Add native runs

For the upstream C++17 executable, initialize its JSON submodule and
disable its optional MiniMalloc build. Use a trusted build and supply
its reviewed SHA-256 in `DSA_SHA256`. The example assumes a single-configuration
build on Linux.

```sh
git -C build/dsa-solver submodule update --init third_party/json
cmake -S build/dsa-solver -B build/dsa-tools -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_TESTING=OFF -DDSA_ENABLE_MINIMALLOC_BASELINE=OFF
cmake --build build/dsa-tools --target dsa-bench --parallel 3
sha256sum build/dsa-tools/dsa-bench
python -m benchmarks.pypto measure build/pypto-native.json --source build/dsa-solver \
  --dsa-bench build/dsa-tools/dsa-bench --dsa-sha256 "$DSA_SHA256" \
  --solver first-fit --solver local-search --solver pypto-structured-search \
  --solver tvm-hill-climb --solver xla-heap --iterations 1000 --seed 0
python -m benchmarks.pypto table build/pypto-native.json --source build/dsa-solver
```

Omit `--source` from both measurement and replay commands to compare
A–K. With a configured executable, `--solver` defaults to `local-search`.
The [TVM hill-climbing](https://github.com/tonibohnlein/dsa-solver/blob/a3a3bd161e643c5f86b9a6d52837736477d5d17f/docs/tvm_hill_climb.md)
and [OpenXLA spatial best-fit](https://github.com/tonibohnlein/dsa-solver/blob/a3a3bd161e643c5f86b9a6d52837736477d5d17f/docs/xla_heap.md)
policies are dsa-solver reimplementations. Unsupported constraints remain
visible in the report. Repeat measurements with distinct seeds and files
for stochastic policies.

Each native call gets a fresh process and a 15-second wall timeout. The
driver checks the returned numeric IDs, pool assignments and offsets,
then checks its computed total against the tool's report. Upstream
`best_effort_no_fit` diagnostics contain no replayable solution. Keep
these separate from verified fits and from infeasibility proofs.
The paired columns count only inputs on which both methods fit.

The JSON records the benchmark and package source hashes, executable digest,
seed, budgets, per-case timings, checked placements, proofs and diagnostics. Elapsed
time includes the native process launch and temporary file I/O for external
methods and the public solve call for ArenaPlan. Both include the additional
placement check and exclude subsequent proof collection and replay. Work steps, native
iterations and wall times have different accounting. Only layouts and
their derived byte counts can be replayed. Timings, process identities and
non-results are observations of the individual measurement.
