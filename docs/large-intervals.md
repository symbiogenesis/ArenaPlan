# Large interval plans

The [interval planner](../arenaplan/_large_intervals.py) handles a single
unreserved pool with movable positive-size roots, one interval per root
and no extra conflicts. Alignments can differ, including non-powers of two.
Every pass works in bytes and rounds starts up to the individual alignment.
The ordinary placement checker validates each proposed layout.

## Automatic search

Above 512 buffers the first greedy attempt counts overlaps by sweeping time.
A release precedes an acquisition at a shared tick. With at most 200,000
overlapping pairs, the planner stores each buffer's neighbors and reproduces
size-first placement by consulting only those neighbors. Denser inputs use
a forward time sweep without storing the overlap graph.

After [contour packing](search.md#automatic-interval-packing), automatic
search can try additional passes on 257–16,384 buffers. The
`large-intervals` strategy spends one search step per attempted placement.
It starts a pass only when the remaining budget covers every buffer. A
failed pass can stop early. Each complete pass lowers the ceiling for the
next one. Reaching the lower bound stops the strategy.

* When every buffer shares a tick, the planner can append the next buffer
  from whichever alignment class requires the least padding. Ties favor
  larger alignment. This pass supports up to 16 different alignments.
* On a sparse graph, the sweep also records the highest live demand during
  each lifetime. Up to six orders use this demand to prioritize buffers
  near the peak. Two orders first place roots whose size plus twice their
  alignment is at least 1/32 of peak demand. Smaller roots then fill the
  remaining holes. The passes vary which lifetime endpoint breaks ties
  and whether to choose the first or the tightest aligned gap among
  already placed neighbors. Together these orders scan at most 800,000
  neighbor entries.
* The forward and reverse time sweeps keep a queue of releases and a
  size-ordered list of free spans. A release merges adjacent free spans.
  The planner inspects up to eight holes starting at the requested size.
  If padding prevents every fit, it jumps to the first hole large enough
  for the worst possible padding. The free list holds at most 16,384
  spans. The initial greedy sweep on larger inputs may forget a small
  hole when this limit is reached.

There are at most nine extra passes. Above 512 buffers automatic search
ends before general pairwise search. With 257–512 buffers it can also
stop after a large interval attempt if it has a layout and contour packing
spent no work. A failed attempt says nothing about infeasibility, and a
fit above the lower bound carries no approximation guarantee. See
[certification and replay](planning.md#certification-and-replay) for the
separate checks behind an optimality claim.

## Synthetic comparison

We compared the automatic planner with the previous size-first greedy
pass on 40 synthetic cases with 600 buffers each. Seeds 10–19 generate
each row. The first three rows use mixed alignments. The fourth reuses
the first row's sizes and lifetimes at byte alignment. The cases have
loose capacities and no supplied baseline. Both columns sum the checked
heights across separate cases.

| Lifetimes and sizes | Size first (bytes) | Automatic (bytes) | Smaller | Checked minima |
| --- | ---: | ---: | ---: | ---: |
| Up to 30 ticks | 48,552 | 45,799 | 10 | 0 |
| Up to 85 ticks | 107,542 | 102,962 | 10 | 0 |
| Mostly short with a few large objects | 17,241 | 16,933 | 7 | 0 |
| Up to 30 ticks, byte alignment | 47,701 | 44,952 | 9 | 6 |
| **Total** | **221,036** | **210,646** | **36** | **6** |

The automatic planner tied the other four cases. The comparison measures
the effect of extra planning work on these generated layouts. Run this
Python snippet from the checkout to repeat it with the [test fixture](../tests/test_interval_greedy.py).

```python
import random
import arenaplan as ap
from arenaplan import _search
from tests.test_interval_greedy import _case

for family in ("short", "wide", "mixed", "byte"):
    before = after = wins = minima = 0
    for seed in range(10, 20):
        rng = random.Random(seed)
        rows = []
        for i in range(600):
            start = rng.randrange(600)
            if family == "mixed":
                length = rng.randint(1, 200 if i % 20 == 0 else 13)
                size = rng.choice([1, 1, 1, 1, 3, 5, 10, 100]) * rng.randint(1, 4)
            else:
                length = rng.randint(1, 85 if family == "wide" else 30)
                size = rng.randint(5, 300)
            align = rng.choice([1, 2, 4, 8, 16, 32, 7])
            rows.append((start, start + length, size, 1 if family == "byte" else align))
        instance = _case(rows)
        control = _search._interval_greedy(instance, instance.pools[0].capacity)
        old = ap.pool_heights(instance, control)["p"]
        result = ap.solve(instance, auto=True, work_budget=100000, certify=True, replay_budget=0)
        replay = ap.verify_evidence(instance, result, work_budget=0)
        assert replay["status"] in ("checked feasible", "checked optimal")
        new = replay["pool_heights"]["p"]
        before += old
        after += new
        wins += new < old
        minima += replay["status"] == "checked optimal"
    print(family, before, after, wins, minima)
```

The [tests](../tests/test_large_intervals.py) also cover a tight 15-byte
layout on 640 buffers, a common live tick on 1,000 buffers, reuse after
simultaneous releases and mixed alignments at very large byte scales.
