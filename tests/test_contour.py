# SPDX-License-Identifier: Apache-2.0
"""Search proposals remain subject to the original byte-level checker."""

import random
import unittest
from dataclasses import replace
from unittest.mock import patch

from arenaplan import (
    _contour,
    _search,
    check_placement,
    parse_instance,
    pool_heights,
    solve,
)


def _trace(intervals, unit=1):
    peak = max(sum(h for start, end, h in intervals if start <= t < end) for t, _, _ in intervals)
    return parse_instance({
        "name": "intervals",
        "pools": [{"id": "p", "capacity": unit * peak}],
        "buffers": [{"id": str(i), "intervals": [[start, end]], "alignment": unit,
                     "size": h * unit, "allowed_pools": ["p"]}
                    for i, (start, end, h) in enumerate(intervals)],
    })


class ContourTests(unittest.TestCase):
    def test_tight_capacity_without_a_baseline(self):
        for unit in (1, 3, 1 << 30):
            instance = _trace([(3, 9, 5), (5, 11, 8), (7, 13, 2), (1, 4, 9)], unit)
            self.assertIsNone(solve(instance, auto=True, work_budget=1)["placement"])
            result = solve(instance, auto=True, work_budget=5)
            self.assertEqual(result, solve(instance, auto=True, work_budget=5))
            evidence = result["evidence"]
            self.assertEqual(evidence["selected_candidate"], "contour")
            self.assertEqual(evidence["search_work"], 5)
            self.assertEqual(evidence["status"], "checked feasible")
            self.assertFalse(evidence["search_complete"])
            self.assertEqual(pool_heights(instance, result["placement"]), {"p": 15 * unit})

    def test_mixed_alignment_does_not_require_a_byte_scan(self):
        unit = 1 << 20
        instance = _trace([(0, 1, 12 * unit + 64), (0, 1, 8 * unit)])
        x, y = instance.buffers
        instance = replace(instance, buffers=(replace(x, alignment=64), replace(y, alignment=4096)))
        for auto in (False, True):
            result = solve(instance, work_budget=3, auto=auto)
            self.assertEqual([row["offset"] for row in result["placement"]], [8 * unit, 0])
            self.assertEqual(result["evidence"]["search_work"], 3)
            self.assertFalse(check_placement(instance, result["placement"]))

    def test_scope_and_independent_rechecks(self):
        instance = _trace([(0, 1, 3), (1, 4, 3), (2, 3, 1)])
        first, *others = instance.buffers
        for b in (replace(first, size=0), replace(first, alignment=2),
                  replace(first, intervals=()), replace(first, fixed_offset=0),
                  replace(first, alias_of="1")):
            model = replace(instance, buffers=(b, *others))
            self.assertEqual(_contour.propose(model, 4, 32), (None, 0))
        for model in (replace(instance, conflicts=(("0", "1"),)),
                      replace(instance, pools=(replace(instance.pools[0], reserved=((0, 1),)),))):
            self.assertEqual(_contour.propose(model, 4, 32), (None, 0))
        with patch("arenaplan._contour.propose", return_value=([], 1)):
            result = _search.exact(instance, {"p": 4}, None, 1, stop_at_bound=True)
            self.assertIsNone(result.placement)
            self.assertEqual(result.work, 1)
            self.assertFalse(result.complete)
            self.assertFalse(result.at_bound)
        with patch("arenaplan._contour.propose", return_value=(None, 1)):
            result = _search.exact(instance, {"p": 4}, None, 4, stop_at_bound=True)
            self.assertEqual(result.work, 4)
            self.assertTrue(result.at_bound)
            self.assertFalse(result.from_contour)
            self.assertEqual(result.contour_work, 1)
            self.assertFalse(check_placement(instance, result.placement))

    def test_mixed_alignment_when_every_block_size_preserves_it(self):
        instance = _trace([(3, 9, 5), (5, 11, 8), (7, 13, 2), (1, 4, 9)], 12)
        mixed = replace(instance, buffers=tuple(replace(b, alignment=a) for b, a in
                                                zip(instance.buffers, (2, 3, 4, 6), strict=True)))
        candidate, work = _contour.propose(mixed, 180, 8)
        self.assertGreater(work, 0)
        self.assertEqual(pool_heights(mixed, candidate), {"p": 180})

    def test_reinsertion_keeps_the_best_complete_order(self):
        intervals = [(3, 7, 5), (0, 3, 9), (4, 9, 5), (7, 9, 7), (1, 7, 6), (1, 7, 9)]
        instance = _trace(intervals)
        blocks = _contour._compress([_contour._Block(*row, ((str(i), 0),))
                                     for i, row in enumerate(intervals)], False)
        self.assertEqual(_contour._repair(blocks, 25, len(blocks) - 1), (None, 0))
        for budget, expected in ((len(blocks), 27), (100, 25)):
            offsets, work = _contour._repair(blocks, 25, budget)
            self.assertLessEqual(work, budget)
            self.assertEqual(max(offsets[b.id] + b.size for b in instance.buffers), expected)
        roomy = replace(instance, pools=(replace(instance.pools[0], capacity=28),))
        # Force the two peak attempts to fail. With only enough work for
        # the first complete order, protect the caller's tighter limit.
        with patch("arenaplan._contour._pack", return_value=(None, 0)):
            loose = _search.exact(roomy, {"p": 28}, None, len(blocks), stop_at_bound=True)
            tight = _search.exact(roomy, {"p": 25}, None, len(blocks), stop_at_bound=True)
        self.assertTrue(loose.from_contour)
        self.assertFalse(loose.at_bound)
        self.assertEqual(pool_heights(roomy, loose.placement), {"p": 27})
        self.assertIsNone(tight.placement)
        self.assertFalse(tight.complete)

    def test_group_moves_escape_a_single_move_plateau(self):
        intervals = [(0, 1, 5), (0, 3, 8), (1, 2, 15), (1, 3, 6), (1, 5, 8),
                     (2, 3, 2), (2, 4, 9), (2, 6, 3), (3, 6, 16), (4, 5, 6),
                     (4, 6, 5), (5, 6, 5), (5, 6, 9)]
        for unit in (1, 3, 1 << 35):
            instance = _trace(intervals, unit)
            target = instance.pools[0].capacity
            roomy = replace(instance, pools=(replace(instance.pools[0], capacity=39 * unit),))
            blocks = [_contour._Block(start, end, size * unit, ((str(i), 0),))
                      for i, (start, end, size) in enumerate(intervals)]
            # A cutoff during a group move must retain a complete order.
            for budget, expected in ((512, 39), (650, 39), (1000, 38)):
                with self.subTest(unit=unit, budget=budget):
                    offsets, work = _contour._repair(blocks, target, budget)
                    self.assertLessEqual(work, budget)
                    self.assertEqual((offsets, work), _contour._repair(blocks, target, budget))
                    rows = [{"id": b.id, "pool": "p", "offset": offsets[b.id]} for b in instance.buffers]
                    self.assertEqual(pool_heights(roomy, rows), {"p": expected * unit})

    def test_cost_stop_is_optional_and_does_not_claim_exhaustion(self):
        instance = _trace([(0, 2, 2), (1, 3, 3)])
        limits = {"p": 5}
        seed = _search.greedy(instance, limits)
        stopped = _search.exact(instance, limits, seed, 32, stop_at_bound=True)
        self.assertEqual(stopped.placement, seed)
        self.assertTrue(stopped.at_bound)
        self.assertFalse(stopped.complete)
        self.assertEqual(stopped.work, 0)
        full = _search.exact(instance, limits, seed, 32)
        self.assertTrue(full.complete)
        self.assertEqual([row["offset"] for row in full.placement], [0, 2])

    def test_merges_gaps_and_repeated_budgets(self):
        # Exercise both reductions, clipped searches and temporal splits
        # against original intervals with shared endpoints and idle gaps.
        rng = random.Random(9031)  # noqa: S311 - deterministic test data
        for _ in range(100):
            rows = []
            for _ in range(rng.randrange(3, 24)):
                start = rng.randrange(12) + rng.choice((0, 0, 30))
                rows.append((start, start + rng.randrange(1, 6), rng.randrange(1, 7)))
            instance = _trace(rows, unit=4)
            peak = instance.pools[0].capacity
            for budget in (0, len(rows) // 2, 64):
                candidate, work = _contour.propose(instance, peak, budget)
                self.assertLessEqual(work, budget)
                if candidate is not None:
                    self.assertEqual(pool_heights(instance, candidate), {"p": peak})
