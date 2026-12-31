# Gap placement and exact search

The [search code](../arenaplan/_search.py) operates on the parsed instance
and the componentwise limits chosen by the caller. It proposes layouts
for the [independent checker](../arenaplan/core.py). Search completeness
alone never authorizes a checked optimality or infeasibility claim.

## First fit

A root and all direct views move together. The allowed pools are the
intersection of their pool restrictions. A fixed view pins the root at
the view's offset minus its displacement. A view at displacement `d` with
alignment `a` requires a root address congruent to `-d` modulo `a`.
Combining congruences gives one arithmetic progression or an empty domain,
even for non-power-of-two alignments.

First fit prioritizes fixed offsets, then fewer eligible pools, then larger
roots. Input order resolves remaining ties by the first member of each
family. In each pool, a reservation or a conflicting placed buffer occupying
`[l, r)` forbids a positive-size member of size `s` at displacement `d`
from using root addresses in `[l - s + 1 - d, r - d)`. The search skips
those ranges directly, rounding up to the next aligned root address. For a
reservation, checking the entire root covers all its views. For competing
buffers, only member pairs with overlapping lifetimes or explicit conflict
edges contribute. This allows a live view to protect just its own bytes.
Zero-sized families still need addresses within pool capacity.

The heuristic takes the first gap in each pool and picks the least increase
in height, then the smallest pool ID and offset. Failure leaves any checked
incumbent intact. For instance, with five bytes, two coexisting buffers of
sizes 3 and 2, and alignment 4 for the latter, placing the larger buffer
first at zero leaves no aligned gap. Backtracking finds offsets 2 and 0.

For one unreserved pool of positive, single-interval buffers without
views, pinned offsets or explicit conflicts, [first fit](../arenaplan/_search.py)
scans occupied spans directly. Sorting by decreasing size is stable.
It rounds each skipped span's end up to the new buffer's alignment.
Automatic search can defer constructing domains until after contour
packing because every buffer can start at zero in isolation and the
live peak covers every individual size. [Differential tests](../tests/test_interval_greedy.py)
compare both paths, including tight limits and interrupted searches.

## HoldFast first fit

ArenaPlan uses [compiled HoldFast](#native-first-fit) for the built-in
`greedy` candidate on simple intervals. One call to the [extension](../arenaplan/native/module.c)
passes all buffers and the effective pool limit to HoldFast. A complete
proposal returns to the independent placement checker in input order.
A failed fit costs one search step and leaves other strategies available.
A zero search budget skips this pass. Views, reservations, fixed offsets,
explicit conflicts and multiple pools use the general family search.

A platform wheel includes the extension. [Source builds](../CONTRIBUTING.md#build-the-native-extension)
compile the checked-in C files once. The planner never invokes a compiler
or loads a sibling checkout during a normal solve. The [benchmark comparison](benchmarks.md#native-first-fit)
measures the first pass and the complete solve separately.

The [generated Python bindings](../arenaplan/_decisions.py) still implement
[general search rules](../arenaplan/holdfast/search.hf) and
[credit calculations](../arenaplan/holdfast/credit.hf) that require unbounded
integers. First fit no longer generates Python `Advance` or `Fits` functions.
The optional [evaluator adapter](../arenaplan/holdfast/__init__.py) calls
HoldFast on the [mathematical specification](../arenaplan/holdfast/first_fit.hf)
to compare with the compiled implementation. Above 512 buffers both use
the [large interval strategies](large-intervals.md).

### Compare with the evaluator

Use a trusted [HoldFast checkout](https://github.com/symbiogenesis/HoldFast/tree/5dd1cf4e47ef55385b40f38872fb4c3c173e7489)
with Python 3.15.3 and its [native parser prerequisites](https://github.com/symbiogenesis/HoldFast/blob/5dd1cf4e47ef55385b40f38872fb4c3c173e7489/tools/README.md#native-tooling).
The driver imports Python code from that checkout. From ArenaPlan on
Windows with WSL configured, run

```sh
python -B scripts/check_holdfast.py --holdfast-root ../HoldFast
```

Use the same checkout to propose a layout directly in `plan` or `solve`.
Setting the search budget to zero disables the built-in searches so
you can inspect the HoldFast proposal on its own.

```sh
python -m arenaplan solve --instance examples/instance.json --holdfast-root ../HoldFast --work-budget 0 --json
python -m arenaplan plan --instance examples/instance.json --baseline examples/baseline.json --holdfast-root ../HoldFast --json
```

The candidate appears as `holdfast` in the JSON evidence. A missing
checkout, unsupported shape or failed evaluation records a rejection.
A valid baseline or another candidate can still win. Inspect
`evidence.selected_candidate` to see which placement was used.

The [driver](../scripts/check_holdfast.py) compares the result with the
packaged native pass, including failure to find a gap. The default [pipeline](../examples/instance.json)
uses seven bytes. Pass `--instance FILE` for another portable instance.
A disagreement, unsupported input or evaluator error fails the command.
If both searches run out of space, the result is `unknown`. Another order
may fit. Set `ARENAPLAN_HOLDFAST_ROOT` to the trusted checkout when running
`python -m unittest tests.test_holdfast` to include the [evaluator tests](../tests/test_holdfast.py).

To use the candidate with the [Python example](../README.md#python-api),
make the trusted checkout's `tools` directory importable in the HoldFast
environment and pass the evaluator explicitly.

```python
import toolchain
from arenaplan.holdfast import HoldFastCandidate

result = ap.plan(instance, baseline, candidates=[HoldFastCandidate(toolchain.evaluate)])
```

A rejected proposal or evaluation failure leaves the checked baseline
available. The default planner needs no HoldFast checkout.

### First-fit proof

The [first-fit laws](../arenaplan/proofs/FirstFit.hf) share a checked
HoldFast module with the candidate. Qualification translates them together
and replays the following results in Rocq without additional axioms.

* `fits_spec` characterizes acceptance by size, alignment and capacity.
* `Progress` and `Minimal` show that a step from an aligned offset gives the
  least aligned offset at or after it that avoids one occupied span.
  `advance_spec` bounds where a step can move. `Stable` shows that later
  steps preserve clearance of earlier spans.
* `scan_spec` extends that result to any list sorted by starting address.
  Lifetimes and byte ranges are half-open. Alignment must be positive.
* `fit_exists` proves that scanning from zero and testing the final
  offset succeeds exactly when this buffer fits among the fixed spans.
  It uses `Down`, which transfers acceptance to earlier aligned offsets.
* `bounded_fits` and `bounded_advance` show that saturating arithmetic
  preserves these decisions under the [native input bounds](#native-first-fit).

The [search proof](../arenaplan/proofs/Search.hf) checks the least
point on the displaced alignment grid, growth for empty and nonempty roots,
half-open boundary tests and the exact pressure and alignment formulas.
It checks that the padding reaches the next grid point, that omitting the
largest padding gives a lower bound when only the last item can skip its
padding, that the fallback hole is wide enough and that the sparse pass
budget charges both visits to every edge.
The first-fit proof models the ordered scan in Rocq. It trusts the translation
and leaves the evaluator, adapter, generated C and machine code
outside its scope. First fit can still miss a layout. In five bytes,
placing a three-byte buffer at zero leaves no room for a simultaneous
two-byte buffer aligned to four. Placing the second buffer at zero and
the first at two works. The [regression test](../tests/test_holdfast.py)
checks that the feasible incumbent survives.

Use HoldFast's locked Linux environment with Rocq 9.3.1 and the checked
parser. After setting up the sibling checkout, run from ArenaPlan in
Linux or WSL.

```sh
hf_python=$(python3 -B -c '
from pathlib import Path
import sys
root = Path("../HoldFast").resolve()
sys.path.insert(0, str(root / "tools"))
from toolchain.toolenv import environment_dir
print(environment_dir(root, "linux") / "bin/python")
')
"$hf_python" -B scripts/check_holdfast.py --holdfast-root ../HoldFast --prove
```

The command compares the example, rebuilds the proof units, audits
`Print Assumptions` and runs `rocqchk`. Only a successful replay adds
`rocq_checked` to the report.

### Native first fit

[FirstFitU64](../arenaplan/holdfast/first_fit_u64.hf) and
[Sweep](../arenaplan/holdfast/sweep.hf) supply the default implementation.
The [generator](../scripts/generate_native.py) checks the source and C
digests in each lowering receipt, shares the common runtime header and
uses 64-bit `long long` types and constants on both LP64 and Windows.
The generated exports check the word widths and entry signatures at build
time. The [tests](../tests/test_interval_greedy.py) exercise the native
boundary, limited capacities and rejection of invalid layouts.

To regenerate, use the [pinned compiler](../scripts/holdfast-revision)
and [proof environment](#first-fit-proof) on LP64 Linux or WSL. Initialize
the pinned CheriAsm package with HoldFast's runner first. Omit `--write`
to check the packaged files byte for byte.

```sh
"$hf_python" -B scripts/generate_native.py --holdfast-root ../HoldFast --write
"$hf_python" -B scripts/generate_holdfast.py --holdfast-root ../HoldFast --write
python -m pip install -e .
```

For an independent rebuild with the original LP64 exports, use a C11
compiler on `PATH` as `cc`. The driver compares the rebuilt candidate with
the evaluator and packaged extension.

```sh
"$hf_python" -B scripts/check_holdfast.py --holdfast-root ../HoldFast --native --prove
ARENAPLAN_HOLDFAST_ROOT=../HoldFast ARENAPLAN_HOLDFAST_NATIVE=../HoldFast \
  ARENAPLAN_HOLDFAST_PROVE=../HoldFast "$hf_python" -B -m unittest -v tests.test_holdfast
```

The optional `--holdfast-root PATH --holdfast-native` combination adds a
separately compiled candidate named `holdfast-native` and enables the
[subset](#native-subset-packing) and [finite-domain](#native-finite-domain-search)
kernels. Use it to test a trusted checkout. Ordinary interval planning
requires neither flag.

```sh
"$hf_python" -m arenaplan solve --instance examples/instance.json --holdfast-root ../HoldFast --holdfast-native --work-budget 0 --json
```

To use native decisions without the evaluator in Python, make the trusted sibling
checkout's `tools` directory importable in that environment, for example
with `PYTHONPATH=../HoldFast/tools`. Reuse the candidate across calls
to the [Python API](../README.md#python-api).

```python
from pathlib import Path
from toolchain.sync_lowering import lower_file
from arenaplan.holdfast import NativeHoldFastCandidate

candidate = NativeHoldFastCandidate(Path("../HoldFast"), lower_file)
result = ap.plan(instance, baseline, candidates=[candidate])
```

This optional candidate builds and loads a temporary shared library in the
current process. The packaged extension and the rebuilt candidate use the
same frame format. Up to 512 buffers, each 42-byte record holds size,
alignment, start, end and result offset as little-endian 64-bit words and
one 16-bit link. A stable bottom-up merge sort orders the buffers by
decreasing size. The two index tables use four bytes of each unwritten
offset. HoldFast links the sorted queue before writing any offsets, then
reuses each popped link for the occupied list in ascending address order.

The scan returns both the first aligned gap and its insertion predecessor.
Whenever a blocker advances the proposed offset, that offset exceeds the
blocker's starting address and all earlier starting addresses. The scan
can therefore remember the last start below the offset and insert there
without a second traversal. It stops at the first gap large enough for
the buffer.

A successful call returns the buffer count. A smaller return value identifies
the first buffer that failed to fit by its original index. The value 513
signals an invalid frame or input. The adapter discards partial results.

From 513 through 16,384 buffers, the sparse entry uses a 40-byte record
without the link. Separate 32-bit index arrays take 20 bytes per buffer.
The edge workspace reserves eight bytes per pair up to 200,000 pairs.
A bottom-up merge sort orders row indices by start. Each row visits later
starts strictly before its end. Each pair contributes one directed edge
to the buffer that will be placed second. The next pass replaces the
destination with a link to the previous edge for that buffer.

When the first 633 rows in start order share a tick, they already account
for 200,028 overlapping pairs. HoldFast can switch directly to the time
sweep without writing any edges. It tests the other end of every lifetime
against the 633rd start using the half-open interval rule. Otherwise the
graph builder switches to the sweep on the 200,001st pair.

The planner then sorts rows by decreasing size and original index. For each
row it sorts only the already placed blockers by address and scans their
gaps. A candidate is checked before it can block a later row. The return
value is the count or a failing index as above, 16385 for the dense sweep
or 16386 for invalid input.

For dense inputs the first call leaves two orders in the same workspace.
Acquisitions sort by start, descending alignment, descending size and input
index. Releases sort by end. A second call runs the [HoldFast time
sweep](../arenaplan/holdfast/sweep.hf). It checks every row and requires
each event order to contain exactly one in-range index per buffer in
strict order, including index tie breaks, before any write. Releases
win ties. Live buffers form
a doubly linked list in address order. Each nonempty gap is identified by
its predecessor and indexed by width and address. Binary search finds the
first hole of sufficient width. After eight failed alignment probes, the
search jumps to the first hole that can absorb the worst padding. Each
release coalesces both neighboring holes before the next acquisition.
Insertions shift the affected index entries backward from the end of the
list. Removals copy forward from the next slot. Both operations copy the
encoded bytes directly, preserving the index order at either word width.

Above 16,384 buffers both placement strategies use 64-bit indices.
HoldFast computes the required frame size. Each row takes 40 bytes plus
40 bytes for its five index slots. The remaining workspace holds either
200,000 edge pairs or the address links and gap index, whichever needs
more room. The dense and invalid status codes become 2⁶⁴ − 3 and
2⁶⁴ − 2 so both compact status codes can identify failed rows.

The sweep reuses the checked release table as a min-heap. It releases
buffers in order of end tick, then address. At 16,384 free spans, the
sweep keeps a new span only if it is strictly wider than the smallest
one. Among equal minima it evicts the lowest address. For a split it
offers the leading fragment first. A discarded hole leaves a permanent
boundary at each neighboring live buffer. Releasing that buffer later
cannot recover the discarded bytes. The host checks the final placement
in every case.

Numeric input fields are at most 2⁶³ − 1. Rounding up can take an offset
above that value. Adding the size can then exceed the `u64` limit.
Saturating at 2⁶⁴ − 1 preserves refusal because every valid capacity is
smaller. The [tests](../tests/test_holdfast.py) cover both boundaries,
a full pool, malformed frames, out-of-frame write guards and two deliberately incorrect
pure functions. The proof covers the mathematical saturation rules.
The correspondence to the separate `u64` source and the compiled library
is tested by comparison. No native timing claim follows from this check.

### Native subset packing

When you select `--holdfast-native`, the search reuses the compiled library
to compute [subset bounds](../arenaplan/holdfast/subset.hf) for groups of
up to fourteen buffers with up to sixteen reservations. This works even
when fixed offsets exclude the first-fit proposal. Each subset entry stores
the smallest end address for that subset. For every possible last buffer,
HoldFast rounds the preceding end up to the next aligned address and skips
obstacles in address order. The final bound also covers the last fixed byte.
Two words preserve exact results even when no pool could hold the group.

The host supplies the sorted obstacles and checks the result range.
If a native call fails, search records the rejection and resumes with
the offline recurrence. Certification always uses the independent
[forward replay](../arenaplan/core.py). The qualification command compares
both searches with replay on small triples, mixed fixed and free groups,
large sizes, non-power-of-two alignments and the group limits.

### Native finite-domain search

With `--holdfast-native`, automatic search also calls the
[finite-domain solver](../arenaplan/holdfast/finite.hf) when repair has
found no fit and the instance meets the [domain limits](finite.md#bounds-and-verification).
The host builds the legal addresses and pairwise compatibility masks.
HoldFast propagates exclusions, ranks choices, tracks conflicts across
backtracking, restarts and compacts the final layout. The host expands
views and checks the proposal against the original constraints. An
invalid native response records a rejection and retries offline. Exhaustion
of either search supplies no proof of infeasibility.

Qualification compares the exact proposal and work count with the offline
search on small triples, [stress inputs](finite.md#bounds-and-verification)
at ten different budgets and domains across every 64-bit mask boundary.
The [native tests](../tests/test_holdfast.py) check truncated frames,
invalid tables, workspace reuse and failure recovery.

### Qualify the first-fit decisions

Use the [native environment](#native-first-fit) and run the entire check
with a trusted HoldFast checkout. The reference revision for this command
is [5dd1cf4e](https://github.com/symbiogenesis/HoldFast/tree/5dd1cf4e47ef55385b40f38872fb4c3c173e7489).
HoldFast's [code license](https://github.com/symbiogenesis/HoldFast/blob/5dd1cf4e47ef55385b40f38872fb4c3c173e7489/COPYRIGHT.md)
is Apache-2.0. Qualification checks the [compiler revision](../scripts/holdfast-revision)
and requires a clean HoldFast `tools/` directory before import and after
replay. To advance the pin, update that file and the checkout links,
regenerate the bindings, then repeat the qualification.

```sh
"$hf_python" -B scripts/check_holdfast.py --holdfast-root ../HoldFast --qualify
```

This includes the example comparison, native build, [first-fit proof](#first-fit-proof)
and [placement replay](cross-check.md) with the HoldFast consumer probe.
The [qualification cases](../scripts/qualify_holdfast.py) also compare
the packaged, evaluated and freshly compiled results with an independent search over every
aligned start. The search marks occupied bytes at each live tick. It
covers every ordered triple with sizes and alignments in {1, 2}, one
lifetime per buffer from `[0, 1)`, `[0, 2)` or `[1, 2)`, and capacities from
one through six bytes. It checks both the exact offsets and failure to
find a gap. Separate cases exercise the packed, sparse and dense paths,
mixed orders across the 8-bit link and sparse cutoffs, the last sparse
edge and the first dense edge, the eighth and ninth alignment probes,
the switch to wide indices, tied releases, gap eviction, exact capacity,
one-byte shortfalls, regeneration, wide integer scores and preservation of a feasible baseline
after first fit fails. The host still owns search orchestration, general
constraint solving, certification, the public API and file handling.

For directed boundary cases, the command elaborates the exact
`u64` source bytes bound by the lowering receipt. It appends the HoldFast
theorem `ObservedDecisions` to those bytes and checks that the translated
implementation is unchanged after expanding shared word literals.
The theorem equates calls to `Advance` and `Fits` with their observed
native results, covering touching ranges, non-power-of-two alignment
and saturating addition. Rocq checks the theorem and its assumptions.
Reversing the final fit decision must fail HoldFast elaboration at that
specific assertion. The kernel also audits the base, length,
tag and read and write permissions of the returned spans for all three
placement entry points, the subset bound and finite search. The report includes counts and
source and lowered C digests. These observations establish agreement
on the test vectors. General correctness of machine code and performance
remain outside this qualification.

## Automatic interval packing

When the cheapest checked candidate still exceeds the search lower bound
or there is no fit yet, automatic search can try [contour packing](../arenaplan/_contour.py).
It accepts one unreserved pool, positive single-interval buffers, no fixed
offsets, aliases or extra edges, and sizes divisible by all alignments.
It works in bytes. The limits depend on whether every maximal live set
needs exactly the target height.

| Demand | Input buffers | Compressed blocks | Placements per packing pass |
| --- | ---: | ---: | ---: |
| Uneven | 512 | 256 | 512 |
| Full at every maximal live set | 2,048 | 320 | 4,096 |

With full demand, every unused byte at a maximal live set would prevent a
fit at the target. Treat a block as an edge between its start and end.
Groups connected to the rest only at their two endpoints have constant
demand inside that span. Try packing each such group at its own height,
then carry a successful group as one movable block with saved offsets.
The first pass can use these blocks. The second restarts from the original
buffers because keeping a group together can exclude a solution.

Grouping runs above 16 inputs when at least one step per input remains.
It uses up to 16 rounds, 16 blocks per group, 64 placement attempts per
group and 4,096 attempts overall, subject to the remaining budget.

1. Compress time to maximal live sets. A pair that coexists belongs to
   some maximal live set, so it still coexists after compression. Stack
   objects with equal lifetimes and let successive equal-size blocks
   reuse an address. These choices can exclude good layouts. Two passes
   vary when the reductions occur and which blocks are tried first.
2. Try to pack at the byte lower bound. At each tick, the next block
   must start above the highest occupied byte and leave enough room for
   all other unplaced live blocks. Split at a time boundary if no
   remaining block crosses it.
3. If neither pass succeeds, start a new order by selecting blocks at
   their lowest available addresses. An overlapping pair in this order
   forces the later block above the earlier one. Sweep in both directions
   to find blocks on a longest path of these constraints. Try moving
   those blocks to different ranks. Keep the best complete order across
   up to 32 moves, avoiding immediate reversals. For `n` blocks, spend
   at most `max(512, n²)` steps on this order.
4. If there is room in the budget to build another order, insert blocks
   by decreasing `size⁴ × duration`, favoring large, long-lived buffers.
   At each insertion, the longest paths below and above the block give
   the height needed at each rank. Choose the shortest such path. Then
   remove up to eight blocks on longest paths at a time and reinsert
   them largest first. A local generator with a fixed seed varies the
   groups and breaks ties reproducibly. A trial can exceed the best
   height by at most `floor(target / 128)` bytes to escape a local
   minimum. Discard partial trials and retain the best complete layout.
   This phase uses at most `4n²` steps.
5. Expand to the original buffer IDs and check the placement and limits.
   A failed or incomplete attempt proves nothing. Branch and bound can
   continue with any remaining budget.

The contour keeps the count of unplaced blocks crossing each cut and
caches each block's lowest base across decisions. A placement raises the
floor only during its lifetime. The search updates blocks already live
at the first tick and those starting later in that span. On rollback it
recomputes affected bases the next time it needs them.
During group repair, removal can shorten paths, so the search sweeps
both ways after removing the group. Each insertion can only lengthen
paths. The search propagates increases in each direction, using one bit
per compressed time slice to skip unrelated spans. The [path tests](../tests/test_contour_state.py)
compare both directions with full recomputation before every insertion.

All passes share the caller's budget. The repairs in steps 3 and 4 retain
the 512-input and 256-block limits. Each attempted contour placement,
including those inside a group, initial greedy repair placement
and candidate insertion rank costs one step. During group repair the
gap scan excludes ranks that cannot fit under the trial height limit.
An insertion with no surviving rank costs one step. `contour_work` counts
these steps within the final search attempt. Automatic mode can stop
at the lower bound without resolving further ties. Python calls with
`auto=False` retain full tie resolution subject to their budget.

For simple interval inputs above 256 buffers, [large interval passes](large-intervals.md)
can try mixed alignments, varying demand and dense overlaps after the
contour. Above 512 buffers automatic search ends with these passes so
that it can skip the quadratic general search. For 257–512 buffers it
can also stop here with a checked fit when the contour was ineligible.
An unfinished search still leaves any checked incumbent intact.

## Additional orders and blocker repair

If the cost bound remains open, [automatic search](../arenaplan/_portfolio.py)
can try up to six more first-fit orders. The first three prioritize fixed
addresses and then fewer eligible pools. All use the same aligned gaps as ordinary
first fit, including reservations, fixed locations and displaced views.

* **Pressure** prioritizes the largest live demand encountered during
  any use, then longer total use, earlier start and larger size. Each
  active family contributes its full root size once. A small live view
  can overstate that demand, so this estimate is used only for ordering.
* **Conflicts** prioritizes the most neighboring families, then larger
  size. One conflicting pair of members makes two families neighbors.
* **Last use** puts the latest final release first. Simultaneous releases
  keep their input order.
* **Weighted pressure** uses the same pool priorities, then decreasing
  `size² × (degree + 1) × peak⁴`. Here degree counts conflicting families
  and peak is the heaviest live demand during use.
* **Weighted alignment** uses decreasing
  `size⁴ × alignment × (degree + 1)² × peak⁴` across all eligible families.
  These two integer scores came from an offline grid search on the first
  60 mixed cases. They run alongside the original orders.
* **Pool assignment** retries the alignment order with the preferred
  pools from the [relaxed packing](pool-bounds.md). Each root can still
  use a different eligible pool if the suggested one has no gap.

The last three orders start at six families. Only a completed dynamic
program supplies pool suggestions. Small instances can reuse cached
conflict ranges translated to each proposed base, including view offsets.

When all seeds fail, move the first unplaced family ahead of its blockers
and retry up to 12 times. With complete layouts, start with the cheapest
and try each distinct seed. Find the families determining each pool's
height. For each one, follow the occupied ranges blocking earlier aligned
addresses or moves to other eligible pools. Follow up to two blockers
per family, including indirect ones, up to eight families in total.
Retry subsets and permutations of this group while the other families
stay fixed. Recompute blockers after each improvement.

For 6–128 positive movable roots in up to eight unreserved pools, without
views, [rank repair](../arenaplan/_reorder.py) can then change address
order. Repack each pool from low to high, placing each root at the first
aligned start after its conflicting predecessors. Follow the blockers
from the highest end. Try reinserting each root along this path at each
distinct rank among its neighbors in every eligible pool. A change can
free the entire chain above it. The search can leave a local minimum,
avoids immediately reversing a move, and keeps its best complete fit
over at most 64 moves.

With at least two families and four remaining steps after contour packing,
the default allowance is half the remaining steps, capped at six orders
plus `min(512, floor(16384 / buffer_count))` repairs. With a fit already
in hand, 6–128 buffers and at least four remaining steps per buffer, the
allowance can increase to cover up to `floor(131072 / buffer_count)`
steps. This leaves at least one step per buffer and one eighth of the
remaining budget for exact search. Each tried order, blocker repair,
initial rank packing or insertion rank costs one step. Any unused steps
remain available for branch and bound. Every proposed replacement goes
through the placement and limit checks.

The ideas draw on [TVM's conflict ordering](https://apache.googlesource.com/tvm/%2B/fb43fc85774b4d1e65a8ce7451fb09d00e648c45/src/tir/usmp/algo/greedy.cc)
and [Vela's blocker search](https://github.com/nxp-imx/ethos-u-vela/blob/lf-6.18.20_2.0.0/ethosu/vela/hillclimb_allocation.py).
See the [two-pool experiment](benchmarks.md#additional-workloads) for
the contribution of ordering and repair separately.

## Tight domains

If automatic search still has no fit after repair, it can try a
[finite-domain search](finite.md). With six or more families and at
least 12 steps left, it gets up to half the remaining steps. This pass
propagates compatibility between pairs of families before branching
on the family with the fewest surviving choices. A failed pass leaves
the original domains intact for branch and bound.

## Branch and bound

Exact search uses the same aligned gaps and lazily considers later legal
addresses. When alignment steps differ, it prioritizes fewer possible
starts among families with the same fixed-offset and pool priority, then
more conflicting neighbors and larger sizes. A partial assignment gives lower bounds on
the final sum of heights.

- Each pool must reach its last reservation, each assigned positive end
  and the earliest possible end of each positive root forced into it.
- Simultaneously live roots need disjoint bytes. So does any clique of
  pairwise conflicting roots. Add the stronger of the live peak and a
  discovered clique weight to the total reserved length. Apply this
  bound separately to forced roots in each pool and to all roots globally.
  Counting only roots avoids charging aliases twice.
- Take the maximum of applicable bounds. A larger offset in the same
  pool cannot decrease this bound. At equal cost, substitute the earliest
  possible pool and offset for each unassigned family to bound the tie
  break. In total-only mode, once the lower bound reaches the original
  total, discard branches that already exceed any original pool height.
  When the incumbent meets the cost bound, try families in input
  order to resolve ties sooner.

[Clique discovery](../arenaplan/_clique.py) starts with greedy choices by
size and degree. For up to 512 roots it can visit up to 8,192 search nodes
per graph. Coloring the remaining graph bounds the extra weight by the
sum of the largest size in each color class. A clique can use at most
one root of each color. For single intervals without extra edges the
live peak already suffices. A cutoff leaves the best checked clique
available and makes no claim that its weight is maximal.

The independent checker recomputes [lower bounds](planning.md#certification-and-replay)
from the original instance. Its Cartesian replay checks original buffer
tuples, including separate choices for each view, without search reductions.

## Checking large placements

For 16 or more buffers the checker can establish disjointness by sweeping
each pool's time events and checking explicit edges separately. Release
precedes acquire at a shared tick. Up to 128 live spans, a sorted list
suffices. The predecessor and successor of the new start are the only
neighbors that need checking. For a wider live set the sweep restarts
with a segment tree indexed by byte starts. It tests whether any earlier
live range ends above the new start while starting below its end.
For `m` lifetime intervals the sweep takes
`O(m log m)` time and `O(m)` storage, independent of the number of bytes.
An overlap, including one that may be legal between aliases, falls back
to pairwise checks for complete diagnostics in input order.

## Work and reproducible comparisons

The greedy attempt consumes one search unit, including a failed attempt.
Each surviving exact extension assigns a root and all its views and costs
one unit. A fresh empty layout costs one unit. Empty domains and bounds
can eliminate entire subtrees without an extension. A zero search budget
requests no new layout from these methods. See [planning and replay](planning.md)
for other candidate producers and the separate replay budget.

The counters measure deterministic decisions. They exclude preprocessing,
sorting, checking and callback time. Pairwise conflict checks can require
quadratic work and the exact search tree can still be exponential.

Run `python -m unittest tests.test_search -v` for the
[differential tests and measurements](../tests/test_search.py). The
following synthetic cases start without a greedy seed and minimize total
extent, breaking ties by input-order pool and offset, at full capacities.
The original unpruned product has `(capacity - size + 1) ** count` complete
tuples for each of these unit-aligned single-pool cases. The exact column
counts partial assignments through search exhaustion. Neither count
measures elapsed time or independent certificate replay.

| Synthetic case | Capacity | Unpruned tuples | Exact extensions | Selected bytes |
| --- | ---: | ---: | ---: | ---: |
| 12 one-byte buffers, buffer i live on [i, i+20) | 12 | 8,916,100,448,256 | 12 | 12 |
| 16 two-byte buffers, buffer i live on [i, i+4), byte 0 reserved | 11 | 10,000,000,000,000,000 | 357 | 9 |
