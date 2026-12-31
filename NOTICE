ArenaPlan
Copyright 2026 Edward Miller

Derived from FreeHold by Edward Miller at revision
056e221f458b884ddd6fc1cedc7c46444468a9bf
https://github.com/symbiogenesis/FreeHold/tree/056e221f458b884ddd6fc1cedc7c46444468a9bf

Original code, proof sources and data are licensed under Apache-2.0
(see LICENSE.md). Documentation is licensed under CC BY 4.0
(see LICENSE-docs.md). The license texts retain their own terms.

The planner core and contract extractor come from tools/vos/memory_planner.py
and tools/vos/memory_planner_contracts.py. ArenaPlan adapts the corresponding
resource, structure, adapter, JSON and CLI modules, interval and two-stack
helpers from tools/vos/static_memory*.py, and synthetic examples from
tools/vos/memory_planner_candidates.py for standalone use. It adapts the
tests under tools/tests to unittest, the TFLite Micro examples under
tools/memory-planner to a new namespace and build directory, the links in
proofs/MemoryPlanner{Contracts,Resources}.v, and the planner documentation
for a standalone package. The optional framework implementations are supplied
separately by their respective projects.

The optional idealloc bridge, candidate checks and comparison, the optional
LRAT driver, encoding and proof, and their tests derive from FreeHold at
cdeaaf6de2a090e1ac71315d62079b8abfced3b7. ArenaPlan adapts the Python
interfaces for caller-provided native tools. External solvers, checkers and
their dependencies are not distributed here.

The generated first_fit.c, sweep.c and holdfast_runtime.h under
arenaplan/native include HoldFast runtime primitives and hosted span
exports, Copyright 2026 Edward Miller, Apache-2.0. ArenaPlan adapts the
word types and literals for 64-bit Windows and shares the runtime header
between the two generated modules.
https://github.com/symbiogenesis/HoldFast/tree/5dd1cf4e47ef55385b40f38872fb4c3c173e7489

benchmarks/challenge.json includes the eleven challenging benchmark inputs
from Google MiniMalloc, Copyright 2023 Google LLC, under Apache-2.0.
Each CSV is represented as an array of lines with byte alignment recorded
separately. The measured layouts and run metadata were added by ArenaPlan.
https://github.com/google/minimalloc/tree/9f5cf810fec4494df473c23cffd0567989e81b69/benchmarks/challenging

benchmarks/omnimalloc_inputs.json contains inputs generated using
OmniMalloc 1.0.0 PinwheelSource and TilingSource, Copyright 2025-2026
Fabian Peddinghaus, Apache-2.0. ArenaPlan records the start, end, size
and construction offset of each tile in generator order.
https://github.com/fpedd/omnimalloc/tree/1034107e63919c09701f9490f6de679ee613d567
