# Finding a fit with small address domains

When the ordinary automatic strategies have no fit, a small set of
legal addresses can make it practical to track every remaining choice
for each root. [Finite-domain search](../arenaplan/_finite.py) uses
bitsets for this task. It proposes a complete placement to the usual
checker. It cannot certify an optimum or an impossible fit.

## Constructing the domains

Each bit represents one possible pool and root offset. The pass uses
the [same aligned starts](search.md#first-fit) as the rest of the
planner. All views travel with their root. A fixed view pins the
corresponding root, and every view contributes pool and alignment
restrictions. The generator skips reserved spans directly. Empty
families need only their first valid address because they obstruct
no other family.

For each pair of families, the pass compares the members that must
remain disjoint, including explicit conflict edges. A live view
protects its actual byte range. For each location of one family the
pass records which locations of its neighbor remain compatible. It
uses binary searches on sorted pool and offset pairs to convert
forbidden ranges into bit masks.

## Propagation and search

Suppose A has two possible locations. If both would conflict with
location 3 of B, the planner can drop location 3 of B immediately.
The union of the two compatibility masks gives all of B's choices
that have support in A. When a family loses options, the pass checks
its neighbors again. This process is called arc consistency.
An empty domain rules out that branch. A nonempty domain for every
family still leaves the possibility of a conflict among three or
more choices.

The search branches on the family with the fewest remaining choices,
breaking ties by the number of undecided neighbors and then size.
It tries locations that leave the most options for the tightest
neighbor, then those that remove the smallest combined fraction of
neighbor choices. Ties favor higher addresses to complement the
earlier low-address greedy passes. With no undecided neighbor it
prefers a low address.

Each trial fixes one location and propagates the decision. The pass
records which decisions contributed to each domain reduction. If a
domain empties, it can skip decisions outside the conflict and jump
back to an earlier responsible choice. This is conflict-directed backjumping.

After `max(32, 2 × family_count)` trials without a fit, the pass can
restart from the propagated initial domains. It tries large buffers
first with the least cumulative loss of options, then with high
addresses first. It also tries high-degree roots first and large roots
at low addresses. A final pass uses the original order for the remaining
budget. All attempts share the same compatibility tables, step allowance
and cap on support checks.

Once every domain is a singleton, the search keeps that
fit and spends any remaining allowance on one compaction pass.
It considers families in increasing address order, moving each to
its lowest compatible start within the chosen pool.

## Bounds and verification

The pass skips inputs above 64 roots, 96 buffers, 8 pools, 512 live
intervals or 64 reserved spans per pool. It stops building domains
above 256 locations in one family or 4,096 in total. A sparse domain
can qualify even with a large byte capacity. Compatibility tables
are limited to 160,000 translated ranges. Ranking and propagation
have a separate cap of 2,000,000 support checks.

The first propagation, each attempted branch and each compaction
attempt cost one search step apiece. The caller checks every returned
layout against the original constraints and pool limits. A cutoff or
an exhausted search yields no proposal. Only the independent
[certificate and replay](planning.md#certification-and-replay) path
can establish infeasibility.

Run `python -m unittest tests.test_finite -v` for differential checks
against Cartesian replay, a displaced pinned view, sparse 63-bit
addresses and three [stress cases](stress.md) selected before this
pass was introduced. The regression tests give only the instance
to the search and check each returned layout independently.
