# Planning and replay

## Input format

An [instance](../examples/instance.json) is a JSON object. Every quantity
is an integer in the range 0 through 2⁶³ − 1. Identifiers are nonblank
strings. Unknown fields and duplicate JSON keys are refused.

| Field | Meaning |
| --- | --- |
| `name` | Instance identifier |
| `pools` | Nonempty array of pools. Each has a unique `id`, byte `capacity` and optional `reserved` list of half-open byte ranges |
| `buffers` | Array of buffers with unique `id`, byte `size` and a nonempty `allowed_pools` list |
| `conflicts` | Optional pairs of buffer IDs that must occupy disjoint bytes even if their time intervals do not intersect |
| `assumptions` | Optional list of caller-supplied premises carried into evidence |

For each buffer, `alignment` defaults to 1. Positive alignments need
not be powers of two. `fixed_pool` and `fixed_offset` independently
constrain placement. An offset is measured from the start of its pool.

`intervals` is a union of nonempty half-open tick ranges. In `[[0, 2],
[4, 6]]` the buffer can be reused during ticks 2 and 3. Adjacent ranges
are merged. **Omitted intervals mean no time conflicts.** For a pure
conflict graph, specify every relevant pair explicitly. For a device
buffer, include all accesses through safe reuse.

A direct view names a root buffer in `alias_of` and a relative byte
`alias_offset`, default 0. It must fit inside that root and share its pool.
Views of the same backing may overlap by design. Alias chains and explicit
conflicts within a single alias family are refused.

A [placement](../examples/baseline.json) is an array with exactly one
`{"id": ..., "pool": ..., "offset": ...}` row per buffer. The checker
validates identities, allowed pools, fixed locations, alignment, capacity,
reservations, aliases and overlap. Zero-sized buffers retain an explicit
address within capacity and charge no occupied bytes. In Python,
`check_placement(instance, placement)` returns a list of findings.
An empty list means the layout passed.

## Selection and evidence

| Command | Purpose |
| --- | --- |
| `check --instance I --candidate P` | Check one supplied placement |
| `plan --instance I --baseline P` | Keep a checked layout and optionally try repeated `--candidate FILE` arguments, `--two-stack` or bounded search |
| `solve --instance I` | Search for a first layout, then spend the remaining budget improving it |
| `verify --instance I --evidence R` | Recheck a complete JSON result against the supplied instance |

Each pool's height is the furthest occupied or reserved byte endpoint.
The planner minimizes the sum of heights. Among the candidates it sees,
it breaks ties by pool ID and offset in input buffer order. The outer `evidence.objective` gives the
mode and numerical `pool_limits`. Text output includes both.

When the caller supplies [reuse penalties](reuse.md), a lower reuse
cost wins byte ties. In limited mode only, the caller's explicit limits
allow a cheaper reuse score to win even if the layout uses more bytes.
The CLI accepts `--reuse-penalties pairs.json` on `solve` and `plan`.
The file contains an array of triples such as `[["decode", "encode", 7]]`.
The JSON result reports the costs separately from the byte certificate.

| Mode | Python | CLI | Ceiling in each pool |
| --- | --- | --- | --- |
| Baseline | `plan(instance, baseline)` | `plan --instance I --baseline P` | Checked height of that baseline |
| Total only | `plan(instance, baseline, allow_pool_regression=True)` | `plan --instance I --baseline P --allow-pool-regression` | Physical capacity. Growth requires a strictly smaller total |
| Global | `solve(instance, mode="global")` | `solve --instance I --mode global` | Physical capacity |
| Limited | `solve(instance, mode="limited", pool_limits=limits)` | `solve --instance I --mode limited --pool-limits L` | Explicit JSON object with every pool ID and an integer limit at most its capacity |

Global is the default for `solve`. A first placement does not change the
limits. For instance, reserve byte 0 in a 9-byte pool A and allow a
1-byte buffer aligned to 8 in A or a 1-byte pool B. Keeping a baseline
at A offset 8 forces B's ceiling to zero and costs 9 bytes. Global
search can use B offset zero and pay only 2 bytes including A's
reservation. Both [claims replay](../tests/test_core.py) with the same
constraints and their own ceilings.

### When a pool may grow

The default `plan` preserves the budget of **each** pool. This matters
when, for example, the current image has reserved zero bytes in B even
though the hardware has room for one. Keeping the old budget lets a
replacement fit within each previously reserved span.

Use `plan --auto --allow-pool-regression` only if you can change those
reservations. It checks the baseline first, retains it as a fallback
and can make the same 9-to-2 byte trade as global search. Even an
equal-total move cannot grow a pool. Capacity, allowed pools, fixed
locations, alignment, reservations, aliases and conflicts still apply.
The CLI shows increases and the JSON records mode `total-only`.
Spell out CLI option names in full. The flag by itself enables no
search. Supply candidates, `--auto` or
a positive work budget. To specify different hard limits without a
baseline, use `solve --mode limited`.

Keep per-pool protection for FreeHold island budgets. Its
[requirements](https://github.com/symbiogenesis/FreeHold/blob/main/docs/requirements-register.md#83-the-static-memory-plan)
protect each island's span and admitted timing bounds for locality and
power optimizations (R-08-012d/f). R-08-012c separately requires island
containment. R-08-014 and R-08-015 cover interference and authorized
reuse. ArenaPlan enforces the supplied placement constraints. FreeHold
still checks the physical mapping, owner, timing and admission.

## Selecting candidates and budgeting work

`plan` checks the supplied baseline before it calls any producer. Without
optional work it keeps that layout. Both Python functions accept
`candidates=` for explicit proposals, including the optional
[SuperMalloc adapter](omnimalloc.md#use-as-a-candidate). Candidates run
in order. Positive search budgets start with one deterministic greedy
attempt. [Gap selection and branch-and-bound](search.md) work on roots
and their direct views together. Every proposal must pass the ordinary
placement check and the current limits before it can replace a layout.

`solve` selects strategies automatically by default. A plain `plan`
checks the baseline and any supplied candidates. Give `plan` a positive
work budget, `--auto`, `auto=True` or nonempty reuse costs to request
automatic search. In Python, `auto=False` keeps first fit and branch
and bound with full tie resolution when the budget allows it. An explicit
CLI `--two-stack` uses the requested object limit and disables automatic
candidate selection.

Automatic search also tries [two-stack placement](#two-stack-placement)
with a 512-object recognition limit. Configure an optional
[idealloc bridge](adapters.md#idealloc) with `idealloc=candidate` or
`--idealloc PATH --idealloc-sha256 HEX`. A missing executable, unsupported
input, invalid proposal or timeout leaves the best checked layout intact.
No native executable is selected automatically. For eligible intervals
automatic mode also tries [contour packing and repair](search.md#automatic-interval-packing).
When the bound remains open it can try [additional orders and blocker
repair](search.md#additional-orders-and-blocker-repair) on the general
model, including multiple pools and aliases.
For tightly constrained inputs it can [propagate remaining choices](finite.md).
For [large interval inputs](large-intervals.md) it can place by peak
pressure or sweep by release time, avoiding a dense conflict graph.
It can stop at a lower bound on total bytes without enumerating equal-cost
layouts. The evidence then distinguishes `cost_bound_reached` from
`search_complete`. Only independent certification can claim optimality.
Except for the large interval cutoff, the last stage uses any remaining
search budget for branch and bound.
Read `evidence.candidates`
for eligibility, work, status, rejection details and proposed heights,
`selected_candidate` for the winner and `placement` for the selected rows.
The last search record's optional `strategies` lists the work, outcome
and any checked heights of individual strategies.

* `--work-budget` defaults to 100000 for `solve`, `--auto` or nonempty
  reuse costs and zero otherwise. A greedy attempt costs one unit even on failure. Each
  surviving partial root assignment in exact search costs one more.
  `search_work` includes these, contour and interval placements, extra
  greedy orders, repair trials and finite-domain steps. Bound computation
  and reuse refinement have separate limits. Zero skips all automatic proposals and
  exact search. A zero-budget `solve` with no other producer is unknown.
* For other producers, `work` counts calls. Files, the separately bounded
  two-stack recognizer, explicitly configured idealloc and Python callbacks
  are outside `search_work`. Explicit producers still run with zero search
  budget. Python callbacks run synchronously and must bound their own
  resource consumption. Only run code you trust.
* Search completion is diagnostic. A failed heuristic or interrupted
  search never establishes infeasibility. If exact search finishes without
  a placement, `solve` asks the independent checker to rule out a fit.

## Certification and replay

`--certify` first checks if the layout reaches a provable lower bound.
The checker can use forced extents, a tick at which a set of buffers
must coexist, or a set whose members conflict pairwise. Each such set
needs disjoint storage. Only positive-sized roots contribute to the sum,
so a view cannot double-count its backing. Add the union of the reserved
bytes once. Use the larger of this sum and the forced extent in each
pool. Different pools may peak at different ticks, but their witnesses
can include only buffers forced into those pools. A single global witness
may include movable buffers and bounds the sum over all pools.

For a forced pool, [alignment witnesses](../arenaplan/_packing.py) can
prove more than the live byte sum. If all starts are multiples of `g`,
round each size up to that grid and subtract the largest padding. Only
the final buffer can avoid its trailing padding. Take the maximum with
the original bound because reservations can occupy padding. For example,
ten concurrent 3-byte buffers aligned to 4 require at least 39 bytes.

For up to 14 mutually conflicting roots and 16 reserved ranges, the
planner can also try every address order with a subset dynamic program.
For each subset only its smallest reachable end matters. All later
buffers can still start where they did with a larger end. Fixed offsets
and reservations act as obstacles. Evidence names the packing rule and
the roots. Replay checks that they must coexist and recomputes their
bound independently of discovery. Older proofs keep their original rule.

For movable roots the planner tries [coupled pool bounds](pool-bounds.md).
It can choose separate peak ticks and also keep each root in the same
pool across live sets while relaxing its offset. Each proof records
the ticks needed to recompute the bound under the stated ceilings.

An infeasibility proof needs one witness whose demand **strictly exceeds**
the relevant pool limit or the sum of all limits. Equality can prove
optimality for a feasible layout and cannot rule out a fit.

The checker validates the saved IDs against the original roots and pool
restrictions and checks activity at the stated tick or every clique pair.
It recomputes reservations and forced extents. Replay requires no repeat
of the clique search. A found clique need not be the largest one.
If the bound falls short, the gap is unresolved and the checker tries
independent Cartesian replay. `--replay-budget` defaults to 100000 complete tuples.
Replay does not reuse search pruning. A certification cutoff keeps
`checked feasible` and records the inconclusive attempt in
`evidence.certification`. When replaying a saved optimality claim, a
cutoff returns `unknown` for the requested optimum and preserves the
independently checked witness under `feasible_placement` and in the
CLI's `placement`. The Python replay API accepts a budget of zero to
try only work that requires no enumeration.

See [formats and migration](formats.md) for the v2 claim and the
supported legacy cases. Baseline claims require the original checked
layout, its recomputed integer heights, the non-regression statement and
matching limits. Global and limited claims cannot carry baseline fields.

| Status | Interpretation |
| --- | --- |
| `checked feasible` | The placement passed the independent feasibility check |
| `checked optimal` | Within the recorded limits no layout has a smaller sum of heights |
| `checked infeasible` | Replay ruled out all layouts within the recorded limits |
| `unknown` or `unsupported` | No checked conclusion for the requested claim |

Use `--json` for the full evidence, per-input and package SHA-256 digests,
and diagnostics. `verify` recomputes the placement or exact claim from the
instance. It does not authenticate who produced the result or attest to
the recorded source files. Hashes alone establish no origin.

Planning commands return exit code 0 when there is a placement, 1 when
there is none, and 2 on invalid command arguments or unreadable required
inputs. A checked infeasibility result has no placement. `verify` returns
0 for any successfully replayed checked claim, including infeasibility.

## Two-stack placement

For a single unreserved pool with one interval per positive-size buffer
and every size a multiple of every alignment, connect two intervals if they overlap and neither
contains the other. If this crossing graph is bipartite, each color
forms a set of nested or disjoint lifetimes. Pack one color upward from
zero and the other downward from the peak sum of simultaneously live
bytes. The two stacks fit because their combined live size never exceeds
that peak. Each base is a sum or difference of whole sizes and therefore
satisfies every alignment. The pool capacity need not be a multiple of
the common unit. The ordinary checker validates the candidate independently.

Use `--two-stack --two-stack-max-objects N` with `plan`. The explicit
bound limits the quadratic recognition step. Breadth-first traversal
scans neighbors in ID order as needed, so it can stop at the first odd
cycle and uses linear space even on a dense crossing graph.
The method declines fixed
locations, views, extra conflicts, unsupported shapes and odd cycles.
A refusal leaves the baseline available. It says nothing about whether
another method can reach the same peak. Request `--certify` separately
for the exact replay claim.

`python -m arenaplan structure-corpus --two-stack-max-objects 512 --json`
reports eligibility and spans on synthetic inputs. For the mathematical
argument and harder cases, see the
[original structural analysis](https://github.com/symbiogenesis/FreeHold/blob/056e221f458b884ddd6fc1cedc7c46444468a9bf/docs/implementation/static-memory/structure.md).
