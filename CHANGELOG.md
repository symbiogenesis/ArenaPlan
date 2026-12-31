# ArenaPlan changelog

## Unreleased

* The [five planner models](docs/contracts.md#replay-the-holdfast-models)
  and generated [placement](docs/placement-proof.md), [query](docs/query-proof.md)
  and [resource](docs/contracts.md#check-physical-backing-and-deadlines)
  cases now use HoldFast. The compiler emits kernel input during replay.
  The `resource-proof` JSON field changed from `rocq_source` to
  `holdfast_source`. The library's `emit_resource_certificate` now
  returns HoldFast. Save the text as a `.hf` file for
  [replay](docs/contracts.md#replay-the-holdfast-models).

* HoldFast checks the [first-fit and search laws](docs/search.md#first-fit-proof)
  and computes [credit and budget decisions](docs/contracts.md#rocq-models).
  Kernel replay covers ordered scans of arbitrary length and the relationship
  between forward and backward credit steps.

* HoldFast now generates the native bindings for the planner and runs the
  [placement consumer checks](docs/cross-check.md). The packaged sources
  and their Python adapter live together under `arenaplan/holdfast/`.

* [Native finite-domain search](docs/search.md#native-finite-domain-search)
  runs propagation, bounded restarts, conflict-directed backjumping and
  placement compaction in HoldFast when `--holdfast-native` is selected.

* [Native subset packing](docs/search.md#native-subset-packing) computes
  alignment bounds in HoldFast, including results above 64 bits. Qualification
  now checks the exact HoldFast revision before import and after replay.

* [HoldFast first fit](docs/search.md#holdfast-first-fit) supplies the
  default interval decisions through offline bindings. The same method
  now switches to a sparse graph or a dense time sweep on large inputs.
  HoldFast also computes alignment jumps and search priorities.
  ArenaPlan checks each layout before using it. The optional
  [Rocq replay](docs/search.md#first-fit-proof) verifies the earliest
  aligned gap for each buffer with all preceding placements fixed.
  [Native first fit](docs/search.md#native-first-fit) compiles the
  bounded HoldFast functions on LP64 Linux and WSL. For up to 512 buffers,
  one native call orders, indexes and places the whole input. A native
  sparse graph handles up to 200,000 overlapping pairs. Denser inputs
  use the native time sweep with coalescing and aligned gap selection.
  Above 16,384 buffers both paths use wide indices and the sweep
  tracks the same bounded set of gaps as the offline planner. Both `plan` and
  `solve` accept `--holdfast-root PATH` and optionally `--holdfast-native`.

* ArenaPlan now requires **Python 3.15 or newer**. Common commands defer
  loading optional adapters and contract tools. Interval checks and
  [contour packing](docs/search.md#automatic-interval-packing) use
  unpacking comprehensions to collect intervals and blocks.
* The [ExecuTorch adapter](docs/adapters.md#executorch) now checks the
  1.7.0 interface and runs with PyTorch 2.16.0 CPU. The
  [SuperMalloc guide](docs/omnimalloc.md#include-supermalloc) covers
  building OmniMalloc 1.0.0 for Python 3.15.
* [Interval packing](docs/search.md#automatic-interval-packing) reuses
  block heights across search steps and updates only overlapping blocks.
* Search and certification now skip loading the [alignment bounds](docs/planning.md#certification-and-replay)
  when buffers can be packed in any order without padding. This reduces
  first-solve time on the [18 benchmark inputs](docs/benchmarks.md#scorecard).
* `solve` and positive-budget `plan` now choose search strategies
  automatically. A plain `plan` still checks the supplied layout and
  candidates. Python callers can request exact tie resolution with
  `auto=False`. New strategies include [large interval packing](docs/large-intervals.md),
  [rank repair](docs/search.md#additional-orders-and-blocker-repair) and
  [finite-domain search](docs/finite.md).
* Added replayable [alignment](docs/planning.md#certification-and-replay)
  and [multi-pool](docs/pool-bounds.md) bounds. The optional
  [SAT encoder](docs/certificates.md) now uses binary arithmetic for
  larger queries.
* Callers can supply [weighted reuse costs](docs/reuse.md). The planner
  may spend extra memory on reuse only under explicit limited-solve
  ceilings. Added [feasible stress workloads](docs/stress.md) and
  benchmarks for query sizes and PyPTO reuse costs.

* Reduced [planning time and peak Python allocations](docs/benchmarks.md#python-allocations)
  on the 18 comparison inputs. The planner reuses a validated snapshot
  internally, defers domain construction for single intervals and
  updates affected paths during contour repair. Public calls still
  revalidate inputs, and candidate callbacks receive separate snapshots.
* Linux worker measurements now distinguish the peak of the worker
  executable from memory inherited from its launcher. The reports retain
  both counters alongside the separate child peak.
* The [README benchmarks](README.md#benchmarks) compare capacity fits,
  optimal layouts and median planning times. The [full scorecard](docs/benchmarks.md#scorecard)
  also shows arena sizes, work counts, maximum times and peak memory.
  Both MiniMalloc modes now run on all 18 inputs. Offline replay with
  `--rerun` also checks ArenaPlan's search steps.
* Automatic search now packs small groups with constant demand and
  expands the packing budget when every maximal live set fills the
  target. It also tries [three more orders and local repairs](docs/search.md#additional-orders-and-blocker-repair)
  across pools, including indirect blockers and displaced views.
* Bounded weighted clique search strengthens demand bounds. The checker
  can prove [infeasibility from excess demand](docs/planning.md#certification-and-replay)
  and validates saved demand witnesses without repeating discovery.
* Python `solve` accepts explicit candidates. The optional
  [SuperMalloc adapter](docs/omnimalloc.md) works with both `plan` and
  `solve`. Added reproducible OmniMalloc, [PyPTO and dsa-solver](docs/pypto.md)
  comparisons and a [two-pool experiment](docs/benchmarks.md#additional-workloads).
* [Automatic search](docs/search.md) can pack compressed interval blocks,
  repair bottlenecks and stop when the byte bound is met. Mixed alignments
  inform exact branching. A time sweep accelerates placement checks.
* [Certification](docs/planning.md#certification-and-replay) can prove
  optimality from simultaneous demand and explicit conflicts without
  Cartesian enumeration. Contract replay now checks JSON number types.
* Two-stack placement and the optional idealloc bridge accept aligned
  objects when every size is divisible by every alignment.
* [Planning with a baseline](docs/planning.md#when-a-pool-may-grow)
  retains per-pool protection by default. The optional
  `--allow-pool-regression` flag permits growth for a smaller total.
  CLI options now require full names to prevent accidental opt-ins.
* [Benchmarks](docs/benchmarks.md) now include the full MiniMalloc
  challenging suite and offline replay of the README comparison.
  [Group repair](docs/search.md#automatic-interval-packing) closes the
  34 KiB gap on J, giving all 18 inputs replayable minimum layouts.
  The challenging suite rejects missing proofs at peak demand and work
  counts outside the search budget.
* Exact search in total-only mode now breaks equal-cost ties among layouts
  that respect the original pool heights.

## 0.1.0 (2026-12-22)

* The standalone library and CLI check pool-relative layouts, preserve
  a supplied baseline and replay placement and optimization claims.
* [Planning](docs/planning.md) supports aligned-gap placement, bounded
  branch-and-bound, automatic candidate selection and explicit search
  limits. Versioned claims distinguish per-pool baseline protection from
  searches that can exchange space between pools.
* The [optional adapters](docs/adapters.md) cover MiniMalloc, ExecuTorch,
  TFLite Micro and idealloc. The [LRAT backend](docs/certificates.md)
  accepts separately built native tools.
* The [resource model](docs/contracts.md) now uses binary arithmetic.
  Regenerate previously emitted unary Rocq examples from the original
  resource input. The default CLI example uses full MiB counts.
* Rocq can replay [individual placement decisions](docs/placement-proof.md)
  and [small concrete SAT queries](docs/query-proof.md).
* The [cross-check driver](docs/cross-check.md) compares placement decisions
  with HoldFast and TFLite Micro. It detects HoldFast support for multiple
  pools, reserved spans and multiple lifetimes per buffer.
* The source archive includes an optional interactive layout viewer.
* [Release checks](CONTRIBUTING.md#check-a-release) inspect the source
  archive and wheel, replay examples from clean installations and compare
  the published files with the validated artifacts.
