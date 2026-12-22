# ArenaPlan development plan

ArenaPlan should find useful layouts on real workloads and let callers
independently check each claim. Keep the Python library and CLI usable with
the standard library alone. Native solvers, frameworks and proof tools stay
optional.

Start with [the three P0 cases](#1-correctness-and-first-placement-p0).
Then improve search, measure real workloads, strengthen verification and
prepare a public release. The sections below give the proposed order.
Documentation, CI and the layout viewer can progress alongside that work.

Each open item states how to tell when it is done. When closing an item,
link the relevant test, proof, measurement or release record. The
[planning guide](docs/planning.md) describes current behavior.

## 1. Correctness and first placement (P0)

These cases were reproduced at `6e0293a`. Add regression coverage in
[the core tests](tests/test_core.py) and [the CLI tests](tests/test_cli.py).

- [ ] **P0.1 Find a first layout without scanning byte offsets.** Give
  [`solve`](arenaplan/core.py) one 1 MiB pool and three 4-byte buffers,
  all live over `[0, 1)` with alignment 1. The current search exhausts
  100,000 tuples while two buffers remain at offset zero. The existing
  [first-fit helper](arenaplan/idealloc.py) finds offsets 0, 4 and 8.
  Generalize deterministic first fit beyond the idealloc input subset.
  Try aligned gaps, respect reservations, fixed locations, views, conflicts
  and allowed pools, and check every proposal independently. The default
  solver should return a checked 12-byte layout on this case without a
  native tool. Test large buffers as well. Document greedy work and budget
  accounting, including zero budget. A failed heuristic leaves search
  available and cannot establish infeasibility.

- [ ] **P0.2 Reject malformed replay evidence.** A one-byte height currently
  compares equal to JSON `true` or `1.0`. Deleting `baseline_placement`
  also bypasses the baseline check while a non-regression claim remains.
  Require integer heights for exactly the declared pools. Version the
  claim format so replay can distinguish baseline-preserving results from
  standalone claims. Recheck the baseline, its heights and the limits
  together. Reject type substitutions and missing or inconsistent fields,
  including removal of the entire baseline from a baseline-scoped result.
  Preserve valid standalone feasibility, optimality and infeasibility
  replay. Replay checks the mathematical claim. It cannot authenticate
  the producer.

- [ ] **P0.3 Make optimization scope explicit.** Keep `plan`'s guarantee
  that no pool grows beyond the supplied baseline. Offer an explicit
  global search in the API and CLI that can trade space between pools up
  to their capacities. Show the mode and actual limits in text and JSON.
  Replay must use the same limits, and a replay cutoff must preserve a
  checked layout without claiming optimality.

  Use pools A and B with capacities 9 and 1. Reserve `[0, 1)` in A.
  A single 1-byte buffer with alignment 8 can use either pool. Today
  `solve` can freeze its first layout's limits and certify 9 bytes.
  Both rows below should replay with their respective scopes, regardless
  of which placement a future heuristic tries first.

  | Scope | Limits (A, B) | Placement | Minimum total extent |
  | --- | --- | --- | --- |
  | Preserve a baseline at A offset 8 | (9, 0) | A offset 8 | 9 bytes |
  | Search full capacities | (9, 1) | B offset 0 | 2 bytes, including A's reservation |

## 2. Scalable planning (P1)

- [ ] **P1.1 Prune exact search.** Add branch-and-bound, conflict-aware
  ordering and stronger lower bounds. Compare results with independent
  exhaustive replay on small cases covering aliases, reservations,
  multiple pools and disjoint lifetimes. Show fewer search steps on
  reproducible larger cases under the same objective and limits. Preserve
  deterministic cutoffs and keep replay independent of search pruning.
- [ ] **P1.2 Select candidates automatically.** Combine greedy placement,
  [two-stack placement](docs/planning.md#two-stack-placement),
  [idealloc](docs/adapters.md#idealloc) when configured, and bounded
  exact search. Report eligibility, work, rejection reasons and the
  selected layout. Exercise unsupported shapes, missing tools, timeouts
  and invalid proposals. Each must leave a checked incumbent available
  whenever one exists.

## 3. Real workloads and comparisons

- [ ] **B1 Build a reproducible corpus.** Include real inference models
  and non-ML traces such as packet processing or audio pipelines. Record
  provenance, redistribution terms, extraction steps, original layouts,
  lifetimes and assumptions. Keep synthetic stress cases identifiable.
- [ ] **B2 Exercise real integrations.** Run the [framework adapters](docs/adapters.md)
  with pinned MiniMalloc and ExecuTorch installations and an actual
  TFLite Micro model. Validate the exported layout and compare runtime
  outputs with the original execution. Include a real idealloc bridge run
  and retain the fast offline fixture tests.
- [ ] **B3 Publish comparable results.** Compare ArenaPlan with MiniMalloc,
  ExecuTorch, TFLite Micro and idealloc on inputs each supports. Use the
  same constraints and objective for each comparison. Report per-pool
  bytes, savings against the original layout, planning time, peak host
  memory and gap to a checked optimum or lower bound. Label unknown
  gaps, unsupported cases and timeouts. Record tool revisions, hardware,
  budgets and repeated runs for stochastic methods. Provide a command
  that regenerates the tables from retained results.

## 4. Verification

- [ ] **V1 Connect placement checks to the model.** Specify legal layouts
  for the [full input format](docs/planning.md#input-format). Prove the
  general checker's decisions correspond to that specification and
  document how the shipped implementation is tied to the proved code.
  Identify any parsing or translation steps that remain trusted.
- [ ] **V2 Connect actual SAT queries to the proof.** Extend the
  [finite selection model](arenaplan/proofs/MemoryPlannerCertificates.v)
  through domain construction, objective bounds and DIMACS emission.
  Show that satisfying assignments correspond to legal layouts within
  the query's limits in both directions. Bind [LRAT replay](docs/certificates.md)
  to those exact bytes and test altered formulas, bounds and proofs.
- [ ] **V3 Check realistic resource sizes.** Address the unary arithmetic
  limits in [resource proofs](docs/contracts.md#rocq-models). Replay
  MiB-scale byte counts and time bounds without scaling away units.
  Include failing examples one byte or one tick over budget.
- [ ] **V4 Cross-check implementations.** Run the Python checker, HoldFast
  checker and native consumers on shared cases within their supported
  subsets. Include invalid offsets, aliases, conflict edges, endpoint
  changes and late device completion. Save disagreements as regression
  cases and distinguish unsupported inputs from rejected placements.
- [ ] **V5 Extend HoldFast coverage with its maintainers.** Share fixtures
  for multiple pools, reservations and multiple intervals per buffer.
  Track implementation and proof work in HoldFast. Check agreement on
  the expanded subset before documenting support in ArenaPlan.

## 5. Independent releases

- [ ] **R1 Document contributions.** Add a contributor guide covering
  local setup, offline tests, optional dependencies, proof replay and
  evidence expected for changes to the planner or adapters.
- [ ] **R2 Automate validation.** Test the supported Python versions from
  [package metadata](pyproject.toml) across Linux, Windows and macOS.
  Exercise the CLI from installed wheels and source distributions.
  Give native integrations and Rocq replay dedicated jobs with explicit
  prerequisites and visible skips.
- [ ] **R3 Version the interchange formats.** Publish JSON schemas for
  instances, placements and evidence. Document compatibility and
  migration rules, including the P0 scope changes. Test supported older
  reports and clear refusal of unsupported versions.
- [ ] **R4 Expose native options in the CLI.** Allow callers to supply
  idealloc, CaDiCaL and LRAT checker executables and resource limits.
  Demonstrate candidate selection, certificate production and replay
  from saved inputs. Verify that the default installation still works
  offline without these binaries.
- [ ] **R5 Prepare and publish a release.** Maintain a changelog and
  automate tagged builds. Verify the wheel and source archive include
  licenses, native sources and proofs. Install each in a clean environment,
  replay the documented examples, then publish an approved release to
  PyPI and verify installation by version.

## 6. Interactive layout viewer

- [ ] **U1 Explain placement decisions visually.** Load an instance and
  its baseline and selected layouts. Show time against byte offset per
  pool, with linked before-and-after views. Selecting a buffer should
  reveal its lifetimes, conflicts, aliases and alignment gaps. Distinguish
  reservations from unused space. Demonstrate the [pipeline](examples/instance.json)
  shrinking from 9 to 7 bytes and highlight the overlap when decode
  stays live one tick longer. Keep visualization optional.

## Project boundaries

ArenaPlan owns portable planning, checking, evidence and comparison tools.
[FreeHold](https://github.com/symbiogenesis/FreeHold) owns production
admission, physical placement policy and qualification on its actual system
workloads. [HoldFast](https://github.com/symbiogenesis/HoldFast) owns
verified lifetime extraction, its independent checker and target-side
consumption. An ArenaPlan result depends on the supplied lifetimes and
constraints. Program coverage, device quiescence and target execution
require separate evidence.
