# Lower bounds across memory pools

The [pool bounds](../arenaplan/_pool_bounds.py) can tighten the minimum
sum of pool heights when a root can use several pools. Both methods use
positive-size roots with recorded live intervals. They ignore views,
extra conflict edges and roots without lifetimes. Dropping constraints
can only lower the minimum. The placement checker still checks all
constraints on every candidate.

## A separate tick for each pool

Suppose a 7-byte root uses A at tick 0 and a 5-byte root uses B at tick 1.
A third root needs 3 bytes at both ticks and can use either pool. The
largest total at any tick is 10 bytes. The two forced peaks sum to 12.
The movable root needs its 3 bytes alongside the peak in whichever pool
it uses. The layout therefore needs at least 15 bytes in total.

An `independent-pool-ticks-v1` receipt records one tick per pool in
declaration order. Count a root once if it is live at the chosen tick of
**every** pool it can use. A fixed pool restricts that set to one pool.
Group these roots by the pool that a hypothetical layout gives them.
Within each group all the counted roots coexist and avoid reserved
regions. Adding their sizes and all pools' reserved lengths therefore
bounds the sum of heights from below.

For two pools the planner tries all pairs of retained ticks when the
product fits its budget. For larger products it starts at a shared
peak and improves one tick at a time for up to three rounds. Replay
checks the chosen ticks directly against the original instance.

## Keep the pool and allow fresh offsets

Consider a 9-byte movable root at tick 0. At tick 1 each pool has a
5-byte forced root. The preceding test can show 10 bytes. The 9-byte
root must fit entirely in one pool, so the actual minimum is at least
9 + 5 = 14 bytes.

An `independent-pool-dp-v1` receipt records an increasing list of sampled
ticks. The checker solves a relaxed problem by dynamic programming.
Each root retains its pool across the samples, even through gaps in
its lifetime. It may change offsets at each sample. A real static layout
uses the same offsets every time, so it always induces a path through
this relaxed problem.

1. At a tick, try all allowed assignments of the live roots that agree
   with prior choices for continuing roots.
2. Within each pool, compute the smallest extent for its assigned live
   set. Try each possible last root in address order. Place it at the
   earliest aligned start after the minimum extent for the remaining
   set, skipping reservations and respecting fixed offsets. An earlier
   end of the prefix can never delay this start. The empty set has
   extent zero. Apply the last reserved endpoint as a separate floor on
   the pool height so that holes before that endpoint remain usable.
3. Reject assignments exceeding a declared pool limit. Combine the
   remaining heights with the previous peaks by taking the maximum
   separately in each pool.
4. Group states by the assignments of roots needed at later ticks.
   Within one group discard a vector if another needs no more memory
   in any pool. Both allow the same future choices. Discarding a vector
   solely because its current sum is larger could lose a better final
   sum.
5. Minimize the sum of final peaks. If all paths fail, record one byte
   above the sum of the limits to indicate infeasibility within those
   limits. A surviving assignment may guide placement, but the relaxed
   offsets alone cannot establish a static fit.

Replay rebuilds the live sets and recomputes this bound from the ticks,
the instance and the objective's pool limits. It uses no search decisions
or saved pool assignments. The checker accepts optimality only if a
checked placement reaches the bound. Infeasibility requires a bound
strictly above the sum of limits.

## Cost and scope

These checks have their own deterministic limits and consume no Cartesian
replay tuples. Discovery covers 2–8 pools, up to 512 buffers, 1,024
root intervals, 64 reserved regions per pool and 256 sampled ticks.
Tick selection budgets one million root visits. The dynamic program can
be exponential in the number of simultaneously live roots. It permits
at most 18 live roots eligible for any one pool and 32,768 assignments
or generated height vectors at one tick. It separately budgets one
million units for subset extensions, reservation scans, pool assignments,
height updates and higher-dimensional dominance checks. A cutoff discards
the unfinished dynamic program and leaves any complete tick bound intact.

Run `python -m unittest tests.test_pool_bounds -v` for [tests](../tests/test_pool_bounds.py)
that compare the bounds with exhaustive pool choices and fresh offset
enumeration on small inputs. They also exercise reservation holes, mixed
alignments, fixed pins, gapped lifetimes, replay and cutoffs.
