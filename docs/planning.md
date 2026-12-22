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
A candidate must respect every baseline height. The planner minimizes
the sum of heights and breaks ties by pool ID and offset in input buffer
order. This objective can choose a different layout with equal heights.

`--work-budget` counts candidate tuples. Its default is 100000 for
`solve` and zero for `plan` and `demo`. File candidates and the optional
two-stack producer run separately. Python callbacks execute synchronously
and must supply their own resource limits. Treat callbacks as code you
are willing to run.

`--certify` requests a lower-bound check or independent exhaustive
replay. `--replay-budget` defaults to 100000 tuples. A feasible layout
can survive a failed optimality attempt. Inspect `evidence.certification`
for that attempt. Exact claims always apply to the **recorded pool limits**.
In particular, `solve` can establish limits using its first feasible layout.
An alternative that trades space between pools may lie outside those limits.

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

For a single unreserved pool with unit alignment and one positive-size
interval per buffer, connect two intervals if they overlap and neither
contains the other. If this crossing graph is bipartite, each color
forms a set of nested or disjoint lifetimes. Pack one color upward from
zero and the other downward from the peak sum of simultaneously live
bytes. The two stacks fit because their combined live size never exceeds
that peak. The ordinary checker validates the candidate independently.

Use `--two-stack --two-stack-max-objects N` with `plan`. The explicit
bound limits the quadratic recognition step. The method declines fixed
locations, views, extra conflicts, unsupported shapes and odd cycles.
A refusal leaves the baseline available. It says nothing about whether
another method can reach the same peak. Request `--certify` separately
for the exact replay claim.

`python -m arenaplan structure-corpus --two-stack-max-objects 512 --json`
reports eligibility and spans on synthetic inputs. For the mathematical
argument and harder cases, see the
[original structural analysis](https://github.com/symbiogenesis/FreeHold/blob/056e221f458b884ddd6fc1cedc7c46444468a9bf/docs/implementation/static-memory/structure.md).
