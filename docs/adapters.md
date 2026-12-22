# Optional adapters

ArenaPlan ships its own [adapter code](../arenaplan/adapters.py) and
[interface pins](../arenaplan/native/interfaces.json). The frameworks
themselves are external. The Python tests exercise interface fixtures.
Validate your actual export and runtime separately.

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
against the pinned v1.5.1 interface. The reviewed Linux and macOS wheels
match. The Windows x86-64 wheel uses different line endings and is refused.
The check covers that file only.

The callback preserves the frontend's spec identities, pool assignments,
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
