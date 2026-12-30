# Optional adapters

ArenaPlan ships its own [adapter code](../arenaplan/adapters.py) and
[interface pins](../arenaplan/native/interfaces.json). The frameworks
themselves are external. See the [measured comparison](benchmarks.md),
[MiniMalloc run](minimalloc.md) and [TFLite Micro model replays](models.md)
for the pinned integrations. The offline tests use retained traces and
interface fixtures.

## MiniMalloc

With the pinned MiniMalloc Python binding installed, wrap the solver
you already use.

```python
import minimalloc as mm
from arenaplan.adapters import MiniMallocSolver

solver = MiniMallocSolver(mm, mm.Solver(), work_budget=10000)
solution = solver.solve(problem)
evidence = solver.last_evidence
```

The wrapper preserves buffer order, fixed offsets, positive integer
alignment, inactive gaps and half-open lifetimes. It translates signed
times without changing overlap and refuses overflow. Hints remain
advisory. Partial spatial occupancy within a gap is unsupported.
A failed or invalid baseline yields `None` with diagnostics. The solver
keeps its own timeout. The work budget bounds additional search.

`minimalloc_from_csv(text, mm, capacity)` accepts the pinned CSV columns,
including an **inclusive** end time. `minimalloc_to_csv(original, solution)`
adds or replaces the offset column. Duplicate, unknown or ambiguous
columns and rows with the wrong number of fields are rejected.

## ExecuTorch

```python
from executorch.exir.memory_planning import MemoryPlanningAlgorithmSuite
from arenaplan.adapters import executorch_algorithm

algorithm = executorch_algorithm(work_budget=10000)
suite = MemoryPlanningAlgorithmSuite(algo_list=[algorithm])
```

The factory checks the exact source bytes of `exir/memory_planning.py`
against the [pinned v1.7.0 interface](../arenaplan/native/interfaces.json). The reviewed Linux and macOS wheels
match. The Windows x86-64 wheel uses different line endings and is refused.
The check covers that file only.

The callback accepts the pinned suite's ordered device lists as well as
sets. It preserves the list order for upstream greedy tie breaking and
refuses duplicate identities. See the [paired CPU exports](benchmarks.md#workloads-and-execution).
It preserves the frontend's spec identities, pool assignments,
reserved input prefixes and extra padding. It accepts direct storage views
with known roots and offsets. Chained views, overlapping concurrent
siblings, external roots, unbounded shapes and incomplete lifetimes raise
`UnsupportedAdapterError` with details in `algorithm.last_evidence`.
The suite applies the selected decisions.

Both Python adapters account separately for zero-size endpoints when
computing the arena heights their frameworks return. The core optimizer
charges zero occupied bytes for such buffers.

## TFLite Micro

On a host with a C++17 `c++` compiler and HTTPS access, run
`python -m arenaplan demo-tflm --json`. This opt-in command downloads the
pinned license and headers from GitHub, checks every SHA-256, then compiles
and runs the [example](../arenaplan/native/tflm_demo.cpp) in a temporary
directory. The directory is removed on exit. To retain the build, compiled
example and logs, pass a dedicated directory to
`arenaplan.adapters.tflm_demo(output=path)` using a `pathlib.Path`.
The caller owns that directory and must exclude concurrent writers.

The [CheckedOfflinePlanner](../arenaplan/native/tflm_checked_plan.h)
consumes immutable host-planned rows in `AddBuffer` order. It checks sizes,
inclusive endpoints, alignment, bounds, coexistence and fixed offsets.
Keep the rows alive for the planner's lifetime and check registration
statuses and `ready()` before using offsets. A registration mismatch
invalidates the planner. It uses no heap or initialization scratch.

The example compares a constructed 48-byte reservation with a 32-byte
reusable arena and rejects malformed plans. It exercises the planner
interface only. Model inference, persistent runtime allocation and
whole-device memory are outside the demonstration.

## SuperMalloc

The [optional Python candidate](omnimalloc.md#use-as-a-candidate) uses
OmniMalloc 1.0.0 on single-pool problems with one interval per buffer.
It checks byte units, identities and capacities and loads the native
module only on explicit invocation. The [comparison](omnimalloc.md)
runs each native trial in a separate process.

## idealloc

The [Rust bridge](../arenaplan/native/idealloc/bridge.rs) calls the external
[coreba algorithm](https://github.com/pxanthopoulos/idealloc/tree/3b7eb67f234905ebccb90e252b220189770c9dcb).
In a private checkout of that exact revision from the linked mirror, copy the bridge to
`coreba/src/bin/arenaplan-idealloc.rs`, then build from the workspace root
with `cargo build --locked --release -p coreba --bin arenaplan-idealloc`.
If automatic binary discovery is disabled, declare that binary and path
in `coreba/Cargo.toml`. Review the native dependencies and record the
binary's SHA-256 separately. The Python package installs no Rust toolchain.

```python
from pathlib import Path
from arenaplan import plan
from arenaplan.idealloc import IdeallocCandidate

def try_idealloc(instance, baseline, executable, reviewed_sha256):
    candidate = IdeallocCandidate(Path(executable), reviewed_sha256,
                                   Path("build/idealloc"), timeout=30, iterations=1)
    result = plan(instance, baseline, candidates=[candidate])
    return result, candidate.last_evidence
```

To include the bridge in the CLI candidate selection, supply the
executable and a previously reviewed digest. The invocation below tries
the automatic portfolio and saves a checked result for
[optional native certification](certificates.md#use-saved-inputs-from-the-cli).

```sh
python -m arenaplan plan --instance examples/instance.json --baseline examples/baseline.json \
  --auto --idealloc "$BRIDGE" --idealloc-sha256 "$BRIDGE_SHA256" \
  --iterations 1 --native-timeout 15 --native-output build/idealloc --json > result.json
```

The same native flags work with `solve`. Iterations range from 1 to 100
and timeouts from 1 to 300 seconds. The defaults are one iteration and
30 seconds. The bridge's diagnostic record appears under the idealloc
entry of `evidence.candidates`. See the [retained measurements](../benchmarks/results.md)
for three independent runs on each eligible case.

Each job needs a positive size and one nonempty half-open interval in a
single unreserved pool. Extra conflicts, aliases and fixed offsets are
unsupported. Doubled endpoint ranks preserve overlap and adjacency in the
solver's open discrete intervals. The adapter caps input at 4,096 jobs
and 2,147,483,647 total bytes before conversion.

The [adapter](../arenaplan/idealloc.py) uses the least common multiple
of all alignments as one job unit. Every size must be a multiple of that
unit. For example, alignments of 2 and 3 bytes require every size to be
a multiple of 6. A 12-byte buffer then occupies two units. The adapter
multiplies returned offsets by 6 and checks the original byte capacities
and alignments. No size is rounded. Unit-aligned inputs keep their byte
sizes. The diagnostic field `unit_bytes` records the conversion.

This restriction preserves the existence of a fit. In any legal layout,
moving every start down to the preceding unit boundary preserves the
order and separation of each pair of simultaneous jobs, since every
length is a whole number of units. The resulting layout fits within
the original capacity even when the capacity ends between boundaries.

Search is stochastic. The candidate checks the executable digest, bounds
execution time, restores buffer identities and checks returned offsets
against the original instance. A failed or invalid proposal leaves the
checked baseline in place. Only run executables you trust to run locally.
The timeout and placement checks do not sandbox native code.

Use `arenaplan.idealloc.compare` with the same executable, digest and output
directory for the synthetic comparison against first fit and small exact
instances. These traces establish no savings for your workload.
