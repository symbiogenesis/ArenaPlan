# Planner comparison

The [README comparison](../README.md#benchmarks) covers seven small
traces and the full eleven-case MiniMalloc challenging suite. Both
sets use one pool and fixed lifetimes. We used the cases while
developing the algorithms. A minimum is a property of a particular
instance. The comparison cannot establish an overall planner ranking,
target performance or savings on a composed FreeHold workload.

From a checkout with Python 3.12 or newer, replay all three sets of
measurements offline. The first command also reruns all 18 ArenaPlan
solves, checks the resulting extents and step counts, and replays the optimality claims.
Omit `--rerun` to verify only the saved results.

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

## Reading the scorecard

The two tables answer different questions. The arena is the memory
the target needs for the supplied buffers. The planning cost describes
the host that produced the offsets. The target can use the offsets
without running the planner.

Each configuration ran once per input, except for three independent
idealloc trials. The README takes the median and maximum over individual
attempts in each suite, including rejected, oversized and missing layouts.
Only returned layouts contribute to the arena range. Worker and child
RSS are separate maxima over the same attempts. A dash means the worker
recorded no child peak.

| Planner | What one unit of work means |
| --- | --- |
| ArenaPlan | A [search step](planning.md#selecting-candidates-and-budgeting-work) can cover a whole greedy pass, a contour placement, a repair decision or an exact search extension. Preprocessing, two-stack recognition and checking are outside this count. |
| MiniMalloc | The solver's `get_backtracks()` counts exhausted search branches, including all capacity probes in minimize mode. Zero means it never backtracked. The solver still placed buffers. |
| TFLite Micro and ExecuTorch | One returned buffer offset in a single greedy pass. The count includes offsets later rejected by the capacity check. It omits internal comparisons. |
| idealloc | The bridge requests one iteration per trial on one Rayon thread. The count is a configuration setting. |

Comparing work counts across algorithms can be misleading. For example,
on the seven small traces ArenaPlan charged one step for its initial
greedy pass. The separately bounded two-stack candidate supplied the
selected layouts for Hello World float and person detection.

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
| Three extra orders | 131 | 69 | 0 | 99,495 | 2.985% |
| Extra orders and blocker repair | 195 | 5 | 0 | 96,044 | 6.350% |

The figures sum the two heights across all cases. The mean of individual
percentage savings with repair was 6.268%. A repack can cost more CPU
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

J took 1,287.30 ms. Its 93,725 steps comprised one greedy attempt, two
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
| A | 12 / 42.55 | 114,659 / 2,691.22 | 114,679 / 2,812.73 | 10.00 | 10.27 | 15.56 |
| B | 20 / 30.12 | 101,625 / 2,121.15 | 101,645 / 2,063.86 | 13.36 | 10.64 | 14.84 |
| C | 33 / 37.16 | 29,605 / 409.97 | 780 / 54.82 | 13.25 | 14.17 | 15.05 |
| D | 137 / 40.34 | 10,457 / 1,663.99 | 30,119 / 5,001.46 | 13.58 | 17.11 | 16.03 |
| E | 422 / 45.24 | 153,368 / 1,912.36 | 304,992 / 5,000.46 | 11.86 | 11.08 | 16.56 |
| F | 144 / 44.79 | 50,659 / 2,738.74 | 50,679 / 2,624.89 | 20.36 | 16.69 | 19.02 |
| G | 190 / 54.52 | 4,581 / 599.63 | 4,601 / 613.26 | 15.96 | 17.68 | 20.04 |
| H | 709 / 71.95 | 4,826 / 918.32 | 4,846 / 943.31 | 14.36 | 16.09 | 19.34 |
| I | 170 / 50.67 | 13,006 / 2,202.74 | 13,026 / 2,302.12 | 19.00 | 23.79 | 22.21 |
| J | 93,725 / 1,287.30 | 1,193 / 577.55 | 15,297 / 5,001.76 | 22.13 | 30.43 | 25.14 |
| K | 84 / 75.67 | 7,648 / 298.55 | 7,668 / 366.83 | 24.34 | 26.15 | 24.95 |

On J, MiniMalloc fit returned a layout sooner than ArenaPlan and used
58 KiB more. MiniMalloc minimize returned no layout on D, E or J.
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
1,291,264 to 1,478,656 for idealloc. This describes those configurations.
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

From the repository root, regenerate the audio and residual traces with
the following commands. The recorded Linux build used Python 3.14.4 for
ExecuTorch 1.5.1 at revision `3b60683923245cf472b7323426920e15623ba361`
and PyTorch 2.14.0 CPU. Use a matching runtime build for the native
bindings. The [adapter](adapters.md#executorch) checks the planning source
digest before use.

```sh
python -m benchmarks.audio
uv venv --python 3.14.4 build/exir
uv pip install --python build/exir/bin/python --torch-backend cpu torch==2.14.0 executorch==1.5.1
build/exir/bin/python -m benchmarks.executorch_run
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

The recorded run used a Qualcomm Snapdragon X2 Elite Extreme X2E94100,
16 visible WSL Linux ARM64 processors, CPython 3.15.3 except where noted
above, and GCC 15.2.0 for MiniMalloc and TFLite Micro. The retained
idealloc build used coreba `3b7eb67f234905ebccb90e252b220189770c9dcb`
with the same [bridge source](../arenaplan/native/idealloc/bridge.rs)
and an integration-specific dependency lock. Its executable digest is
recorded. A fresh upstream lock build can have a different digest.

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
README clock starts after parsing the common input and importing the
framework. It covers planner-specific translation, planning and the
worker's placement check, including external binary launches, hashing the
idealloc executable and lazy imports. It excludes worker startup, parent
cross-checks, certification and replay. The reports store this duration
in `planning_ns` in `results.json` and `other_planners.json`, and in
`worker_ns` in `challenge.json`. The latter retains its original
`planning_ns` field for the public solve call alone.

Linux reports peak resident memory in KiB. The worker peak includes the
interpreter and imported libraries. The child peak is the largest for a
terminated child, including any framework helpers. These peaks can occur
at different times. Other systems may omit RSS.

ArenaPlan uses `solve(auto=True)` without native tools and budgets 1,000
steps per smaller trace and 100,000 per A–K input. Each MiniMalloc mode
has its own five-second limit per input. TFLite Micro's driver has five
seconds. The idealloc process uses a single Rayon thread and a 15-second
limit. Different stopping rules and limited samples make these timings
specific to the measured configurations.
