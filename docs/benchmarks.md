# Planner comparison

The [README comparison](../README.md#benchmarks) covers seven small
traces and the full eleven-case MiniMalloc challenging suite. Both
sets use one pool and fixed lifetimes. We used the cases while
developing the algorithms. A minimum is a property of a particular
instance. The comparison cannot establish an overall planner ranking,
target performance or savings on a composed FreeHold workload.

After [building the extension](../CONTRIBUTING.md#build-the-native-extension),
replay all three sets of measurements offline. The first command also reruns all 18 ArenaPlan
solves, checks the resulting extents and step counts, and replays the optimality claims.
Omit `--rerun` to verify only the saved results. Add `--summary` to the
scorecard command to print the compact README table.

```sh
python -m benchmarks.scorecard --rerun
python -m benchmarks.challenge table benchmarks/challenge.json
python -m benchmarks.other_planners table benchmarks/other_planners.json
python -m benchmarks.compare table benchmarks/results.json
```

The [scorecard](../benchmarks/scorecard.py) rechecks the original inputs,
placements, heights and lower bounds. The Python checker proves optimality
when legal offsets attain an independently computed lower bound. The same
test applies to all planners. It needs no Cartesian enumeration on the 18
proven ArenaPlan cases. The [Rocq placement model](placement-proof.md)
has a separate scope. Wall times, memory peaks, external work counters
and missing layouts describe the recorded runs. Remeasuring requires
the [original tools](#reproduce-the-measurements).

## Scorecard

### Memory needed on the target

A layout is at the minimum when its size matches the peak number of
bytes needed at once. The arena range includes every returned layout,
even those over the 1 MiB limit on A–K.

| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum | A–K arena (KiB) |
| --- | ---: | ---: | ---: | ---: |
| ArenaPlan | 7/7 | 11/11 | 11/11 | 963–1,024 |
| MiniMalloc minimize | 7/7 | 8/11 | 8/11 | 1,015–1,024 |
| MiniMalloc fit | 7/7 | 11/11 | 8/11 | 1,023–1,024 |
| TFLite Micro | 7/7 | 0/11 | 0/11 | 1,268–1,444 |
| ExecuTorch | 6/7 | 0/11 | 0/11 | 1,305–1,855 |
| idealloc | 21/21 | 0/33 | 0/33 | 1,263–1,444 |

### Planning cost

Work shows the median count, with the maximum in parentheses when
counts vary. [Work units](#reading-the-scorecard) differ by planner.

#### MiniMalloc challenging suite A–K (154–454 buffers)

| Planner | Median (ms) | Max (ms) | Worker (MiB) | Child (MiB) | Work |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 5.29 | 659.91 | 23.0 | — | 144 (93,725) steps |
| MiniMalloc minimize | 2,497.95 | 5,001.33 | 29.4 | — | 14,704 (343,028) backtracks |
| MiniMalloc fit | 1,695.00 | 2,847.81 | 29.2 | — | 13,006 (153,368) backtracks |
| TFLite Micro | 12.73 | 21.04 | 23.5 | 22.8 | 296 (454) placements |
| ExecuTorch | 18.45 | 52.44 | 433.3 | — | 296 (454) placements |
| idealloc | 15.06 | 20.65 | 26.0 | 25.3 | 1 iteration |

#### Seven smaller traces (3–32 buffers)

| Planner | Median (ms) | Max (ms) | Worker (MiB) | Child (MiB) | Work |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 0.26 | 0.65 | 22.0 | — | 1 step |
| MiniMalloc minimize | 2.19 | 5.05 | 24.7 | — | 8 (15) backtracks |
| MiniMalloc fit | 1.96 | 4.06 | 25.0 | — | 0 backtracks |
| TFLite Micro | 5.95 | 17.78 | 23.2 | 22.8 | 5 (32) placements |
| ExecuTorch | 1.47 | 2.54 | 432.1 | — | 5 (32) placements |
| idealloc | 9.28 | 15.81 | 25.1 | 24.6 | 1 iteration |

## Reading the scorecard

The arena table shows how much memory the target needs for the supplied
buffers. The planning cost tables show the time and memory the host
used to produce the offsets for each suite. The target can use the
offsets without running the planner.

Each configuration ran once per input, except for three independent
idealloc trials. The scorecard takes the median and maximum over individual
attempts in each suite, including rejected, oversized and missing layouts.
Only returned layouts contribute to the arena range. Worker and child
RSS are separate maxima over the same attempts. They can occur at different
times, so don't add them together. A dash means the worker recorded no
child peak.

The worker column uses Linux `VmHWM` from `/proc/self/status` after
planning. This measures the worker executable, including the interpreter
and imports. The JSON also retains the previous `host_kib` measurement
from `getrusage(RUSAGE_SELF)`. That counter can include the launcher's
resident memory before the fresh interpreter starts. For example, in
a local check with a 48 MiB allocation in the launcher, a fresh Python
process reported 65,144 KiB via `getrusage` and 15,312 KiB via `VmHWM`.
All planners were remeasured with the same counters. Compare worker RSS
within this run. For an ArenaPlan comparison across revisions, see
[Python allocations](#python-allocations).

| Planner | What one unit of work means |
| --- | --- |
| ArenaPlan | A [search step](planning.md#selecting-candidates-and-budgeting-work) can cover a whole greedy pass, a contour placement, a repair decision or an exact search extension. Preprocessing, two-stack recognition and checking are outside this count. |
| MiniMalloc | The solver's `get_backtracks()` counts exhausted search branches, including all capacity probes in minimize mode. Zero means it never backtracked. The solver still placed buffers. |
| TFLite Micro and ExecuTorch | One returned buffer offset in a single greedy pass. The count includes offsets later rejected by the capacity check. It omits internal comparisons. |
| idealloc | The bridge requests one iteration per trial on one Rayon thread. The count is a configuration setting. |

ArenaPlan's default search starts with [native HoldFast](search.md#native-first-fit).
That pass cost one search step per
input and supplied five of the seven small layouts. The two-stack candidate
supplied the layouts for Hello World float and person detection. On A–K,
the initial pass found no layout within 1 MiB on any input.
[Contour packing](search.md#automatic-interval-packing) found all 11 minima.
The timings include the full search and placement check. No external
candidate or checkout was supplied to ArenaPlan.

## Native first fit

We compared this build with the generated Python first fit in
`d0b291f` on the same host. In [ten paired rounds](../benchmarks/first_fit.csv)
the median first-fit time fell on every input. Both implementations
returned identical first-fit results, including failures, and selected
the same final layouts with the same winners and work counts.

| Suite | Python first fit | Native first fit | Previous full plan | Current full plan |
| --- | ---: | ---: | ---: | ---: |
| A–K | 455.10 µs | 86.05 µs | 5.526 ms | 4.805 ms |
| Seven small traces | 2.90 µs | 1.80 µs | 0.328 ms | 0.293 ms |

The [driver](../benchmarks/first_fit.py) alternates execution order by
input and round. Each fresh worker measures one complete plan through
the placement check, then warms up the greedy pass and times it 31 times
on the parsed input. The first-fit column includes packing the frame
and converting offsets to placement rows. It excludes validation and
later strategies. The CSV stores the median of the 31 calls and the
full planning time in nanoseconds. The table takes the median over ten
rounds for each input, then the median across inputs. The main scorecard
uses separate single trials. A [larger comparison](large-intervals.md#first-fit-around-the-size-limits)
covers the sparse graph and dense sweep up to 16,385 buffers.

Full planning includes changes to two-stack validation as well as native
first fit. Median planning time fell on 14 inputs. It rose by 0.058 ms on
audio, 0.038 ms on the residual graph and 0.167 ms on person detection.
Case J took 638.34 ms compared with 637.28 ms. Timing varied between
rounds, especially on the small traces. On J the first pass took less
than 0.1% of the full solve in both builds.

The [allocation measurements](../benchmarks/allocations.csv) include
the Python build in the `d0b291f` columns. Peak traced allocations for a
full solve fell on 15 inputs and stayed equal on three. Maximum worker
RSS rose from 23,300 to 23,536 KiB on A–K and from 22,192 to 22,516 KiB
on the small traces. Each RSS value comes from a single run per input
and includes interpreter and import costs.

To repeat the comparison from a built checkout, supply a trusted source
tree for the earlier implementation. The driver runs code from both trees.

```sh
mkdir -p build/python-first-fit
git archive d0b291f arenaplan benchmarks examples | tar -x -C build/python-first-fit
python -m benchmarks.first_fit build/python-first-fit > build/first_fit.csv
```

## Python allocations

The [allocation probe](../benchmarks/allocations.py) measures the peak
number of bytes simultaneously tracked by Python's `tracemalloc`. It
runs a warm-up solve on each parsed input, collects garbage, then
traces one more `solve(auto=True)` and the worker's `pool_heights` check.
Replay and the independent comparison to peak live demand run after
tracing stops. This excludes interpreter startup, initial imports and
native memory outside the traced Python allocators. Tracing overhead
is excluded from the wall-time comparison.

On the same ARM64 Linux host with CPython 3.15.3, [all 18 peaks](../benchmarks/allocations.csv)
fell from [revision 59485f5](https://github.com/symbiogenesis/ArenaPlan/commit/59485f5).
All selected offsets, search work counts and optimality receipts matched.

| Suite | Previous median bytes | Current median bytes | Previous max bytes | Current max bytes |
| --- | ---: | ---: | ---: | ---: |
| A–K | 892,919 | 395,395 | 1,517,244 | 583,473 |
| 7 traces | 23,172 | 15,013 | 99,308 | 49,541 |

Run the same probe on both source trees from the repository root.

```sh
python -m benchmarks.allocations
mkdir -p build/alloc-before
git archive 59485f5 arenaplan benchmarks examples | tar -x -C build/alloc-before
(cd build/alloc-before && PYTHONPATH=. python ../../benchmarks/allocations.py)
```

The [per-input data](../benchmarks/allocations.csv) also include a
separate worker RSS comparison. We reran ArenaPlan at 59485f5 using
its original worker with only the [`_worker_peak` reader](../benchmarks/compare.py)
added immediately after the two `getrusage` calls. Each input used
one fresh `compare.trial` process with the same budgets as the scorecard.
On A–K, the maximum `VmHWM` fell from 30,068 to 23,536 KiB. On the
smaller traces it fell from 28,788 to 22,516 KiB. This includes the
benefit of keeping unused adapters and launcher modules out of the worker.

For comparison, the legacy `host_kib` peak fell from 32,044 to 31,060 KiB
on A–K and from 27,492 to 24,932 KiB on the smaller traces. These peaks
include the launcher effect described above. The [scorecard](../benchmarks/scorecard.py)
uses the same worker-only counter for every planner.

## Additional workloads

* [OmniMalloc and SuperMalloc](omnimalloc.md) adds 21 pinwheels and four
  tilings with checked constructions. The comparison includes A–K again.
  Count only the 25 generated cases as new inputs.
* [PyPTO and dsa-solver](pypto.md) covers 213 captures with explicit
  separations, multiple pools and reserved regions. It preserves the hard
  constraints and compares the sum of pool heights. The report identifies
  soft penalties omitted from both planners' inputs.

Run `python -m benchmarks.portfolio` to isolate the extra orders and
repair on 200 synthetic cases. Each uses 40 buffers with mixed alignments
and pool restrictions, two 10,000-byte pools and 1,000 search steps.
The [driver](../benchmarks/portfolio.py) uses seed 1, starts from scratch
and independently checks every result. The control keeps the initial
greedy pass and exact search. Each variant spends any remaining steps
on the same exact search.

| Enabled strategies | Smaller than control | Equal | Larger | Sum of bytes | Aggregate saving |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control | — | — | — | 102,556 | — |
| Extra orders | 173 | 27 | 0 | 97,306 | 5.119% |
| Extra orders and repair | 199 | 1 | 0 | 94,102 | 8.243% |

The figures sum the two heights across all cases. The mean of individual
percentage savings with repair was 8.166%. The first 60 cases informed
two of the new ordering rules. On seed 2 from the same generator, the
new portfolio improved 170 layouts and tied 30 compared with the old
three-order and blocker search, reducing 93,510 bytes to 91,476 at the
same 1,000-step budget. A repack can cost more CPU
time than a single exact extension. The experiment measures layouts at
fixed decision budgets. Other inputs can favor spending more steps on
exact search.

## MiniMalloc challenging suite

Each [upstream CSV](https://github.com/google/minimalloc/tree/9f5cf810fec4494df473c23cffd0567989e81b69/benchmarks/challenging)
specifies positive byte sizes and half-open lifetimes. Each case has
1,024 KiB capacity and one-byte alignment. The
[retained run](../benchmarks/challenge.json) embeds the 11 CSVs, their
SHA-256 pins, returned offsets, proof receipts, elapsed times and solver
identities. The [driver](../benchmarks/challenge.py) checks both input
translations and validates successful layouts through both MiniMalloc
and ArenaPlan. No planner receives an incumbent or another solver's output.

All sizes below are in KiB. A dash in the minimize column means the
binding returned no solution within its run. It does not distinguish
refusal from timeout. Work counts deterministic ArenaPlan search steps.

| Case | Buffers | Live peak | ArenaPlan | MiniMalloc fit | MiniMalloc minimize | Work |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 154 | 1,024 | 1,024 | 1,024 | 1,024 | 12 |
| B | 170 | 1,024 | 1,024 | 1,024 | 1,024 | 20 |
| C | 203 | 1,015 | 1,015 | 1,023 | 1,015 | 33 |
| D | 213 | 963 | 963 | 1,024 | — | 137 |
| E | 215 | 1,024 | 1,024 | 1,024 | — | 422 |
| F | 296 | 1,024 | 1,024 | 1,024 | 1,024 | 144 |
| G | 308 | 1,024 | 1,024 | 1,024 | 1,024 | 190 |
| H | 316 | 1,024 | 1,024 | 1,024 | 1,024 | 709 |
| I | 374 | 1,024 | 1,024 | 1,024 | 1,024 | 170 |
| J | 409 | 966 | 966 | 1,024 | — | 93,725 |
| K | 454 | 1,024 | 1,024 | 1,024 | 1,024 | 84 |

On **J**, [moving groups of blocks](search.md#automatic-interval-packing)
reduced ArenaPlan's previous 1,000 KiB layout by 34 KiB. The proof
identifies 20 buffers live at tick 1,010,688. Their sizes sum to 989,184
bytes, exactly the highest occupied endpoint in the new layout. The
checker verifies both the live set and the offsets against the original
409 buffers. Taking MiniMalloc's smaller result from either mode gives
nine proven minima and two larger layouts (D and J).

J took 659.91 ms. Its 93,725 steps comprised one greedy attempt, two
512-step packing passes, 27,225 steps moving individual blocks and
65,475 steps building and repairing a second order. The other ten cases
reached their minima within 709 steps each.

### Work and wall time by case

The first three planner columns show **work / wall ms**. Work counts
ArenaPlan steps or MiniMalloc backtracks. The last three columns show
wall ms for one greedy pass or the median of three one-iteration
idealloc trials. Each greedy pass produced one offset per buffer.
All columns use the same [timing boundaries](#reproduce-the-measurements).

| Case | ArenaPlan | MiniMalloc fit | MiniMalloc minimize | TFLite Micro | ExecuTorch | idealloc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 12 / 2.58 | 114,659 / 2,847.81 | 114,679 / 2,799.83 | 21.04 | 12.86 | 11.99 |
| B | 20 / 2.36 | 101,625 / 2,224.68 | 101,645 / 2,063.58 | 10.03 | 12.83 | 11.84 |
| C | 33 / 2.74 | 29,605 / 395.26 | 780 / 52.23 | 11.89 | 13.86 | 12.39 |
| D | 137 / 3.65 | 10,457 / 1,695.00 | 30,099 / 5,000.99 | 9.53 | 18.20 | 13.89 |
| E | 422 / 4.72 | 153,368 / 1,954.36 | 343,028 / 5,000.68 | 14.00 | 17.89 | 12.92 |
| F | 144 / 5.29 | 50,659 / 2,559.29 | 50,679 / 2,750.76 | 12.73 | 20.21 | 17.32 |
| G | 190 / 5.58 | 4,581 / 598.76 | 4,601 / 679.06 | 13.78 | 18.45 | 15.56 |
| H | 709 / 12.08 | 4,826 / 998.69 | 4,846 / 1,009.24 | 11.72 | 52.44 | 15.40 |
| I | 170 / 7.93 | 13,006 / 2,451.16 | 13,026 / 2,497.95 | 13.39 | 28.93 | 19.22 |
| J | 93,725 / 659.91 | 1,193 / 609.28 | 14,704 / 5,001.33 | 12.67 | 33.96 | 18.79 |
| K | 84 / 7.68 | 7,648 / 319.75 | 7,668 / 450.42 | 13.86 | 30.69 | 18.16 |

On J, ArenaPlan took 50.63 ms longer than MiniMalloc fit and used
58 KiB less. MiniMalloc minimize returned no layout on D, E or J.
The three attempts still contribute to its time and backtrack counts.

### Planners without a capacity parameter

TFLite Micro and ExecuTorch used their greedy planners. The idealloc
bridge ran three independent one-iteration trials per input. These
generators receive sizes and lifetimes without a capacity parameter.
The [runner](../benchmarks/other_planners.py) checks their offsets
under a loose ceiling equal to the sum of sizes to measure the actual
extent. It counts a fit only if the layout passes the original 1 MiB
limit. [All 55 returned layouts](../benchmarks/other_planners.json)
exceeded it. Their measured extents ranged from 1,298,432 to 1,478,656
bytes for TFLite Micro, 1,336,320 to 1,899,520 for ExecuTorch and
1,293,312 to 1,478,656 for idealloc. This describes those configurations.
Longer stochastic runs or different heuristics could change the results.

## Seven smaller traces

[Full results](../benchmarks/results.md) show each measured run, including
planning time, peak resident memory and refusals. The
[retained JSON](../benchmarks/results.json) includes placements, instance
digests, source and tool identities, budgets and diagnostics.

### ArenaPlan results in bytes

| Trace | Original | Selected | Saved | Lower bound |
| --- | ---: | ---: | ---: | ---: |
| Three-stage pipeline | 9 | 7 | 2 | 7 |
| PCM downmix | 1,760 | 960 | 800 | 960 |
| ExecuTorch residual graph | 384 | 384 | 0 | 384 |
| Hello world float | 128 | 128 | 0 | 128 |
| Hello world int8 | 32 | 32 | 0 | 32 |
| Micro speech quantized | 5,968 | 5,968 | 0 | 5,968 |
| Person detection | 55,296 | 55,296 | 0 | 55,296 |

Each trace uses one pool. The [idealloc bridge](adapters.md#idealloc)
uses 16-byte units on the five aligned traces and restores byte offsets
before validation. ExecuTorch's greedy layout for the person detection
trace placed buffer 14 beyond the declared capacity. This comparison
rejected that layout. Other accepted results reached the same bound.
The four inference model baselines already match it.

The objective is the sum of pool extents under the supplied capacities.
Every planner receives the same ordered buffer sizes, lifetime overlaps,
alignment and capacities. For a generator without a capacity parameter,
the checker enforces that limit before admitting the result. None gets
a fallback layout in this comparison. The baseline is the reference for
savings. A rejection says nothing about feasibility. ArenaPlan's adapter
tests separately cover retaining a checked incumbent.

The **gap** is the selected total minus a lower bound. That bound adds
reserved bytes to the maximum simultaneous live bytes. Distinct live
buffers require disjoint storage. The sweep combines changes at a shared
endpoint so adjacent lifetimes can reuse bytes. If aliases are present
this measurement reports an unknown bound. Successful lower-bound
certificates are saved outside the measured planning time.

## Workloads and execution

* The [pipeline](../examples/instance.json) is a synthetic example with
  [separate offsets](../examples/baseline.json). The
  [MiniMalloc integration](minimalloc.md) executes the same byte operations
  with four different layouts.
* [Audio](../benchmarks/audio.json) records one synchronous block of a
  [PCM processor](../benchmarks/audio.py). The processor downmixes 160
  stereo frames, filters them and writes unsigned 8-bit samples. It records
  the first and last accesses to each scratch region, then converts the
  last tick to an exclusive end. The original program gives each stage
  a separate region. The replay uses the selected offsets inside one
  960-byte array. All 160 output bytes matched on the generated stereo
  sawtooth input. Filter state starts at zero for each block. Interpreter
  objects and external input and output are excluded.
* The [residual trace](../benchmarks/residual.json) comes from a constructed
  [ExecuTorch CPU graph](../benchmarks/executorch_run.py). The driver exports
  the same residual computation twice, once with ordinary greedy planning
  and once through ArenaPlan's suite callback. It uses ordered per-device
  tensor lists, the aligned sizes and the framework's inclusive last use
  plus one. Two offsets changed. Both serialized programs and eager
  execution agreed on three 4×8 float32 inputs, 384 output bytes each
  across the three trials. The table uses the ordinary upstream greedy
  algorithm on byte TensorSpecs for each supplied trace. Only the separate
  residual export test executes the graph.
* [Four TFLite Micro models](models.md) supply runtime allocation requests,
  original offsets and output comparisons from the pinned kernels. The
  model binaries stay upstream. The trace files describe their provenance,
  redistribution terms, stimuli and allocator assumptions.

The constructed programs and trace data are Apache-2.0. All results are host
observations of specific inputs. They exclude model quality, hardware
deadlines and whole-system memory. The larger [search stress cases](search.md)
are synthetic and separate from this table.

## Reproduce the measurements

The comparison uses the original [residual trace](../benchmarks/residual.json),
exported with Python 3.14.4, ExecuTorch 1.5.1 and PyTorch 2.14.0 CPU.
We timed the [ExecuTorch 1.7.0 planner](adapters.md#executorch) with
PyTorch 2.16.0 CPU on that same input. To regenerate the traces from the
repository root, save the new export separately so the original instance
digest remains available for offline replay.

```sh
python -m benchmarks.audio
uv venv --python 3.15 build/exir
uv pip install --python build/exir/bin/python --torch-backend cpu torch==2.16.0 executorch==1.7.0
build/exir/bin/python -m benchmarks.executorch_run --output build/exir/residual.json
```

Follow the instructions for the [model traces](models.md), [TFLM
greedy driver](tflm-benchmark.md), [MiniMalloc environment](minimalloc.md)
and [idealloc bridge](adapters.md#idealloc). Supply the trusted bridge
path and its reviewed digest. Omit any optional tool argument to get
`not configured` rows for that method. The harness never downloads tools.

```sh
python -m benchmarks.compare measure build/measurements.json \
  --minimalloc-python build/minimalloc/env/bin/python \
  --executorch-python build/exir/bin/python --tflm build/integration/tflm \
  --idealloc "$BRIDGE" --idealloc-sha256 "$BRIDGE_SHA256" --repetitions 3
```

We benchmarked the native build on 2026-12-31 from a Windows drive
mounted in WSL. The ArenaPlan reports record the SHA-256 hashes of the
sources and the compiled extension. The build used the checked-in C from
[HoldFast 5dd1cf4e](../scripts/holdfast-revision), setuptools 84.2.1 and
GCC 15.2.0 with `-O3`.
The host used a Qualcomm Snapdragon X2 Elite Extreme X2E94100 with 16
visible WSL Linux ARM64 processors. All workers ran CPython 3.15.3.
We used GCC 15.2.0 for MiniMalloc and TFLite Micro. The retained
idealloc build used coreba `3b7eb67f234905ebccb90e252b220189770c9dcb`
with the same [bridge source](../arenaplan/native/idealloc/bridge.rs)
and the upstream dependency lock, built as in the [validation
workflow](../.github/workflows/validate.yml). Its executable digest is recorded.
Other builds can have a different digest.

To remeasure the challenging suite, use the same environments. The first
command accepts a pinned checkout at `build/minimalloc-src` by default.
The second reads the embedded data or the same checkout with `--source`.

```sh
build/minimalloc/env/bin/python -m benchmarks.challenge measure build/challenge.json
build/minimalloc/env/bin/python -m benchmarks.other_planners measure build/other_planners.json \
  --source build/minimalloc-src --executorch-python build/exir/bin/python \
  --tflm build/integration/tflm --idealloc "$BRIDGE" --idealloc-sha256 "$BRIDGE_SHA256"
```

Each trial starts a fresh worker with a 60-second wall timeout. The
planning timer starts after parsing the common input and importing the
framework. It covers planner-specific translation, planning and the
worker's placement check, including external binary launches, hashing the
idealloc executable and lazy imports. It excludes worker startup, parent
cross-checks, certification and replay. The reports store this duration
in `planning_ns` in `results.json` and `other_planners.json`, and in
`worker_ns` in `challenge.json`. The latter retains its original
`planning_ns` field for the public solve call alone.

The native extension, built-in search and contour modules load with
`import arenaplan` before the timer starts. ArenaPlan checks whether padding or obstacles
could raise the lower bound before loading the [alignment bounds](../arenaplan/_packing.py).
All 18 inputs skip that import. Each buffer size is a multiple of every
alignment in its input, and none of the inputs has fixed offsets or
reserved ranges. Workers load optional adapters only for the methods
that use them.

Linux reports peak resident memory in KiB. The scorecard uses
`worker_kib` for all methods and falls back to `host_kib` for older
reports without `VmHWM`. It rejects a mixture of both conventions.
`child_kib` is the largest `getrusage(RUSAGE_CHILDREN)` peak for a
terminated child, including framework helpers and potentially inherited
pages. The worker and child peaks can occur at different times.
Other systems may omit RSS.

ArenaPlan uses `solve(auto=True)` with built-in native first fit and budgets 1,000
steps per smaller trace and 100,000 per A–K input. Each MiniMalloc mode
has its own five-second limit per input. TFLite Micro's driver has five
seconds. The idealloc process uses a single Rayon thread and a 15-second
limit. Different stopping rules and limited samples make these timings
specific to the measured configurations.
