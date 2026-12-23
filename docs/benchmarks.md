# Planner comparison

[Full results](../benchmarks/results.md) show every measured run, including
planning time, peak resident memory and refusals. The
[retained JSON](../benchmarks/results.json) includes placements, instance
digests, source and tool identities, budgets and diagnostics. Rebuild the
table offline from the checkout with Python 3.12 or newer.

```sh
python -m benchmarks.compare table benchmarks/results.json
```

The [renderer](../benchmarks/compare.py) checks each recorded placement,
recomputes the original heights and the lower bound, and refuses changed
inputs or inconsistent heights. Timings and tool identities are observations
of the original run. A fresh measurement can vary.

## ArenaPlan results in bytes

| Trace | Original | Selected | Saved | Lower bound |
| --- | ---: | ---: | ---: | ---: |
| Three-stage pipeline | 9 | 7 | 2 | 7 |
| PCM downmix | 1,760 | 960 | 800 | 960 |
| ExecuTorch residual graph | 384 | 384 | 0 | 384 |
| Hello world float | 128 | 128 | 0 | 128 |
| Hello world int8 | 32 | 32 | 0 | 32 |
| Micro speech quantized | 5,968 | 5,968 | 0 | 5,968 |
| Person detection | 55,296 | 55,296 | 0 | 55,296 |

Each trace uses one pool. All five planners matched the bound on the
pipeline and audio block. On the other five inputs idealloc declined
16-byte alignment. ExecuTorch's greedy layout for the person detection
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
this measurement reports an unknown bound. These comparisons do not issue
an ArenaPlan optimality certificate.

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

Each trial starts a new process with a 60-second wall timeout. The clock
covers translation, planning and checking after framework imports. It
includes launching external binaries, hashing the idealloc executable
and any lazy imports during planning. **RSS** is the Linux worker process
peak in KiB, including interpreter and import costs. **Child** is the
largest terminated child peak, including any framework helper processes.
Those peaks need not be simultaneous. Other systems may omit RSS. One
sample per deterministic method and three independent one-iteration
idealloc runs illustrate the cost of these particular paths. They do
not establish a general speed ranking.

ArenaPlan uses `solve(auto=True, work_budget=1000)` without native tools.
MiniMalloc requests capacity minimization with a five-second limit.
A MiniMalloc refusal can also mean a solver timeout. TFLite Micro's
driver has five seconds. The idealloc process uses a single Rayon thread
and a 15-second limit. Unsupported shapes, rejected offsets, failed
processes and observed timeouts are distinguished in the report.
