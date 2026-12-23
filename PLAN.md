# ArenaPlan development plan

ArenaPlan should find useful layouts on real workloads and let callers
independently check each claim. Keep the Python library and CLI usable with
the standard library alone. Native solvers, frameworks and proof tools stay
optional.

The sections below retain the original acceptance criteria. Each item links
to its implementation record. See the [planning guide](docs/planning.md)
for current behavior and the [contributor guide](CONTRIBUTING.md) for validation.

## 1. Correctness and first placement (P0)

These cases were reproduced at `6e0293a`. Regression coverage is in
[the core tests](tests/test_core.py) and [the CLI tests](tests/test_cli.py).

- [x] **P0.1 Find a first layout without scanning byte offsets.** Give
  [`solve`](arenaplan/core.py) one 1 MiB pool and three 4-byte buffers,
  all live over `[0, 1)` with alignment 1. The old search exhausted
  100,000 tuples while two buffers remained at offset zero. The existing
  [first-fit helper](arenaplan/idealloc.py) finds offsets 0, 4 and 8.
  Generalize deterministic first fit beyond the idealloc input subset.
  Try aligned gaps, respect reservations, fixed locations, views, conflicts
  and allowed pools, and check every proposal independently. The default
  solver should return a checked 12-byte layout on this case without a
  native tool. Test large buffers as well. Document greedy work and budget
  accounting, including zero budget. A failed heuristic leaves search
  available and cannot establish infeasibility.

  [Core](tests/test_core.py) and [CLI](tests/test_cli.py) regressions cover
  12 bytes at MiB capacity and zero work. See [gap search and accounting](docs/search.md).

- [x] **P0.2 Reject malformed replay evidence.** A one-byte height previously
  compared equal to JSON `true` or `1.0`. Deleting `baseline_placement`
  also bypassed the baseline check while a non-regression claim remained.
  Require integer heights for exactly the declared pools. Version the
  claim format so replay can distinguish baseline-preserving results from
  standalone claims. Recheck the baseline, its heights and the limits
  together. Reject type substitutions and missing or inconsistent fields,
  including removal of the entire baseline from a baseline-scoped result.
  Preserve valid standalone feasibility, optimality and infeasibility
  replay. Replay checks the mathematical claim. It cannot authenticate
  the producer.

  [Strict replay tests](tests/test_core.py) and [v2 format
  rules](docs/formats.md) cover removed fields and numeric substitutions.

- [x] **P0.3 Make optimization scope explicit.** Keep `plan`'s guarantee
  that no pool grows beyond the supplied baseline. Offer an explicit
  global search in the API and CLI that can trade space between pools up
  to their capacities. Show the mode and actual limits in text and JSON.
  Replay must use the same limits, and a replay cutoff must preserve a
  checked layout without claiming optimality.

  Use pools A and B with capacities 9 and 1. Reserve `[0, 1)` in A.
  A single 1-byte buffer with alignment 8 can use either pool. Previously
  `solve` could freeze its first layout's limits and certify 9 bytes.
  Both rows below should replay with their respective scopes, regardless
  of which placement a future heuristic tries first.

  | Scope | Limits (A, B) | Placement | Minimum total extent |
  | --- | --- | --- | --- |
  | Preserve a baseline at A offset 8 | (9, 0) | A offset 8 | 9 bytes |
  | Search full capacities | (9, 1) | B offset 0 | 2 bytes, including A's reservation |

  [API regressions](tests/test_core.py) and [CLI scope
  checks](tests/test_cli.py) replay both rows and exercise cutoffs.

## 2. Scalable planning (P1)

- [x] **P1.1 Prune exact search.** Add branch-and-bound, conflict-aware
  ordering and stronger lower bounds. Compare results with independent
  exhaustive replay on small cases covering aliases, reservations,
  multiple pools and disjoint lifetimes. Show fewer search steps on
  reproducible larger cases under the same objective and limits. Preserve
  deterministic cutoffs and keep replay independent of search pruning.

  [Differential tests](tests/test_search.py) and [step
  counts](docs/search.md#work-and-reproducible-comparisons) cover the
  independent oracle and larger inputs.

- [x] **P1.2 Select candidates automatically.** Combine greedy placement,
  [two-stack placement](docs/planning.md#two-stack-placement),
  [idealloc](docs/adapters.md#idealloc) when configured, and bounded
  exact search. Report eligibility, work, rejection reasons and the
  selected layout. Exercise unsupported shapes, missing tools, timeouts
  and invalid proposals. Each must leave a checked incumbent available
  whenever one exists.

  [Automatic
  selection](docs/planning.md#selecting-candidates-and-budgeting-work),
  [failure tests](tests/test_cli.py) and [native
  runs](docs/certificates.md#native-verification-record).

## 3. Real workloads and comparisons

- [x] **B1 Build a reproducible corpus.** Include real inference models
  and non-ML traces such as packet processing or audio pipelines. Record
  provenance, redistribution terms, extraction steps, original layouts,
  lifetimes and assumptions. Keep synthetic stress cases identifiable.

  [Four inference models](docs/models.md), [instrumented PCM
  audio](benchmarks/audio.json) and [extraction
  notes](docs/benchmarks.md#workloads-and-execution).

- [x] **B2 Exercise real integrations.** Run the [framework adapters](docs/adapters.md)
  with pinned MiniMalloc and ExecuTorch installations and an actual
  TFLite Micro model. Validate the exported layout and compare runtime
  outputs with the original execution. Include a real idealloc bridge run
  and retain the fast offline fixture tests.

  [MiniMalloc](docs/minimalloc.md),
  [ExecuTorch](benchmarks/executorch_run.py), [TFLite Micro](docs/models.md)
  and [idealloc](docs/adapters.md#idealloc) ran with pinned interfaces.

- [x] **B3 Publish comparable results.** Compare ArenaPlan with MiniMalloc,
  ExecuTorch, TFLite Micro and idealloc on inputs each supports. Use the
  same constraints and objective for each comparison. Report per-pool
  bytes, savings against the original layout, planning time, peak host
  memory and gap to a checked optimum or lower bound. Label unknown
  gaps, unsupported cases and timeouts. Record tool revisions, hardware,
  budgets and repeated runs for stochastic methods. Provide a command
  that regenerates the tables from retained results.

  [Measurements](benchmarks/results.md), [retained
  layouts](benchmarks/results.json) and [regeneration
  commands](docs/benchmarks.md).

## 4. Verification

- [x] **V1 Connect placement checks to the model.** Specify legal layouts
  for the [full input format](docs/planning.md#input-format). Prove the
  general checker's decisions correspond to that specification and
  document how the shipped implementation is tied to the proved code.
  Identify any parsing or translation steps that remain trusted.

  [General Rocq checker theorem](arenaplan/proofs/MemoryPlannerPlacement.v)
  and [18 concrete Python decisions](tests/test_placement_proof.py). [Python
  agreement](docs/placement-proof.md) is established per compiled case.
  General Python refinement remains unproved.

- [x] **V2 Connect actual SAT queries to the proof.** Extend the
  [finite selection model](arenaplan/proofs/MemoryPlannerCertificates.v)
  through domain construction, objective bounds and DIMACS emission.
  Show that satisfying assignments correspond to legal layouts within
  the query's limits in both directions. Bind [LRAT replay](docs/certificates.md)
  to those exact bytes and test altered formulas, bounds and proofs.

  [Concrete query validator](docs/query-proof.md), [altered byte, bound and
  clause checks](tests/test_query_proof.py) and [native
  replay](docs/certificates.md#native-verification-record). The theorem
  applies to queries accepted by the bounded validator. Larger encodings
  remain trusted.

- [x] **V3 Check realistic resource sizes.** Address the unary arithmetic
  limits in [resource proofs](docs/contracts.md#rocq-models). Replay
  MiB-scale byte counts and time bounds without scaling away units.
  Include failing examples one byte or one tick over budget.

  [Binary arithmetic proof](arenaplan/proofs/MemoryPlannerResources.v), [MiB
  and deadline replay](docs/contracts.md#rocq-models) and [rejection
  tests](tests/test_resources.py).

- [x] **V4 Cross-check implementations.** Run the Python checker, HoldFast
  checker and native consumers on shared cases within their supported
  subsets. Include invalid offsets, aliases, conflict edges, endpoint
  changes and late device completion. Save disagreements as regression
  cases and distinguish unsupported inputs from rejected placements.

  [Cross-check report](docs/cross-check.md) covers 21 Python, 21 HoldFast and
  11 TFLite Micro decisions, with six generated C consumer runs.

- [x] **V5 Extend HoldFast coverage with its maintainers.** Share fixtures
  for multiple pools, reservations and multiple intervals per buffer.
  Track implementation and proof work in HoldFast. Check agreement on
  the expanded subset before documenting support in ArenaPlan.

  The [seven fixtures](examples/cross-check/expanded.json) are shared with
  local HoldFast commit `62731afe`. [Expanded replay](docs/cross-check.md#holdfast-expansion-fixtures)
  agreed on all 21 decisions. HoldFast passed Windows and Linux validation.
  The expanded checker and proof commits remain local to HoldFast.

## 5. Independent releases

- [x] **R1 Document contributions.** Add a contributor guide covering
  local setup, offline tests, optional dependencies, proof replay and
  evidence expected for changes to the planner or adapters.

  [Contributor guide](CONTRIBUTING.md).

- [x] **R2 Automate validation.** Test the supported Python versions from
  [package metadata](pyproject.toml) across Linux, Windows and macOS.
  Exercise the CLI from installed wheels and source distributions.
  Give native integrations and Rocq replay dedicated jobs with explicit
  prerequisites and visible skips.

  [Validation workflow](.github/workflows/validate.yml) builds once for the
  platform matrix and sends native DIMACS bytes to the proof job. All 19
  [tag validation jobs](https://github.com/symbiogenesis/ArenaPlan/actions/runs/51233613602)
  passed, including Python 3.12–3.15 on Linux, Windows and macOS.

- [x] **R3 Version the interchange formats.** Publish JSON schemas for
  instances, placements and evidence. Document compatibility and
  migration rules, including the P0 scope changes. Test supported older
  reports and clear refusal of unsupported versions.

  [JSON schemas and migration](docs/formats.md) and [schema and compatibility
  tests](tests/test_schemas.py).

- [x] **R4 Expose native options in the CLI.** Allow callers to supply
  idealloc, CaDiCaL and LRAT checker executables and resource limits.
  Demonstrate candidate selection, certificate production and replay
  from saved inputs. Verify that the default installation still works
  offline without these binaries.

  [Native commands and recorded
  results](docs/certificates.md#use-saved-inputs-from-the-cli), [CLI
  fixtures](tests/test_cli.py) and [offline
  replay](tests/test_certificates.py).

- [x] **R5 Prepare and publish a release.** Maintain a changelog and
  automate tagged builds. Verify the wheel and source archive include
  licenses, native sources and proofs. Install each in a clean environment,
  replay the documented examples, then publish an approved release to
  PyPI and verify installation by version.

  [ArenaPlan 0.1.0](https://pypi.org/project/arenaplan/0.1.0/) was published
  from [v0.1.0](https://github.com/symbiogenesis/ArenaPlan/tree/v0.1.0).
  All 21 [release jobs](https://github.com/symbiogenesis/ArenaPlan/actions/runs/51235058515)
  passed. [Clean installation](scripts/check_release.py) and example replay
  passed for both archives. Linux and Windows verified both PyPI hashes and
  replayed the examples after installing `arenaplan==0.1.0` without a cache.

  | Distribution | SHA-256 |
  | --- | --- |
  | `arenaplan-0.1.0-py3-none-any.whl` | `9337bf6ce81dabb87702c2fd3f46c610b4d4cadd6fb35572efb06c15f5b2577d` |
  | `arenaplan-0.1.0.tar.gz` | `034e8e19117a51e28d8b3eb141005f5c37a29f397de515b37f029e1219eb888d` |

## 6. Interactive layout viewer

- [x] **U1 Explain placement decisions visually.** Load an instance and
  its baseline and selected layouts. Show time against byte offset per
  pool, with linked before-and-after views. Selecting a buffer should
  reveal its lifetimes, conflicts, aliases and alignment gaps. Distinguish
  reservations from unused space. Demonstrate the [pipeline](examples/instance.json)
  shrinking from 9 to 7 bytes and highlight the overlap when decode
  stays live one tick longer. Keep visualization optional.

  [Viewer and delayed-decode demo](docs/viewer.md) with [offline
  tests](tests/test_viewer.py).

## Project boundaries

ArenaPlan owns portable planning, checking, evidence and comparison tools.
[FreeHold](https://github.com/symbiogenesis/FreeHold) owns production
admission, physical placement policy and qualification on its actual system
workloads. [HoldFast](https://github.com/symbiogenesis/HoldFast) owns
verified lifetime extraction, its independent checker and target-side
consumption. An ArenaPlan result depends on the supplied lifetimes and
constraints. Program coverage, device quiescence and target execution
require separate evidence.
