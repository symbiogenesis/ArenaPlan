# SPDX-License-Identifier: Apache-2.0
"""Saturated contour packing should scale with events, including shared endpoints."""

import random
import unittest
from unittest.mock import patch

from arenaplan import (
    _contour,
    check_placement,
    parse_instance,
    pool_heights,
    solve,
    verify_evidence,
)


def _trace(spans, height, unit=1):
    return parse_instance({
        "name": "full demand",
        "pools": [{"id": "p", "capacity": height * unit}],
        "buffers": [{"id": str(i), "allowed_pools": ["p"], "alignment": unit,
                     "size": h * unit, "intervals": [[a << 28, b << 28]]}
                    for i, (a, b, h) in enumerate(spans)],
    })


class AdaptiveContourTests(unittest.TestCase):
    def test_fold_and_expand_above_the_ordinary_input_limit(self):
        # Each stage has three different sets of overlapping intervals,
        # all demanding nine units. One more unit spans the entire pipeline.
        stage = [(0, 1, 7), (0, 2, 2), (1, 2, 4), (1, 3, 3), (2, 3, 6)]
        spans = [(3 * k + a, 3 * k + b, h) for k in range(104) for a, b, h in stage]
        spans.append((0, 312, 1))
        unit = 3 << 25
        model = _trace(spans, 10, unit)
        height = model.pools[0].capacity
        candidate, work = _contour.propose(model, height, 100000)
        self.assertEqual(pool_heights(model, candidate), {"p": height})
        self.assertEqual(work, len(spans))  # 104 local groups of five, then one merged block.
        self.assertEqual(_contour.propose(model, height, work), (candidate, work))
        for budget in (0, 1, work - 1):
            partial, used = _contour.propose(model, height, budget)
            self.assertLessEqual(used, budget)
            self.assertIsNone(partial)

        result = solve(model, auto=True, certify=True, replay_budget=0)
        self.assertEqual(verify_evidence(model, result, work_budget=0)["status"], "checked optimal")

    def test_adaptive_budget_depends_on_maximal_live_sets(self):
        # Gaps in time and changing but non-maximal loads are irrelevant.
        constant = [(0, 6, 2), (1, 2, 4), (3, 5, 4), (9, 10, 6)]
        uneven = [*constant[:-1], (9, 10, 5)]
        for spans, expected in ((constant, 4096), (uneven, 512)):
            model = _trace(spans, 6)
            with patch.object(_contour, "_pack", wraps=_contour._pack) as pack:
                candidate, _ = _contour.propose(model, 6, 10000)
            self.assertEqual(pack.call_args_list[0].args[2], expected)
            self.assertFalse(check_placement(model, candidate))
        self.assertEqual(_contour.propose(_trace(uneven * 130, 780), 780, 100000), (None, 0))

    def test_full_groups_preserve_members_under_cutoffs(self):
        rng = random.Random(731)  # noqa: S311 - deterministic synthetic profiles
        for _ in range(30):
            # Split parallel lanes at independent times. Sharing some of
            # the boundaries creates both nested and crossing groups.
            spans = []
            height = 0
            for _lane in range(5):
                size = rng.randrange(1, 7)
                height += size
                ticks = [0, *sorted(rng.sample(range(1, 40), 7)), 40]
                spans.extend((a, b, size) for a, b in zip(ticks, ticks[1:]))
            model = _trace(spans, height)
            blocks = _contour._maximal([_contour._Block(a, b, h, ((str(i), 0),))
                                        for i, (a, b, h) in enumerate(spans)])
            self.assertTrue(_contour._full(blocks, height))
            for budget in (3, 42, 256):
                folded, used = _contour._fold_full(blocks, budget)
                self.assertLessEqual(used, budget)
                self.assertTrue(_contour._full(folded, height))
                self.assertCountEqual([k for b in folded for k, _ in b.members],
                                      [b.id for b in model.buffers])
                for b in folded:
                    for k, base in b.members:
                        child = blocks[int(k)]
                        self.assertTrue(b.start <= child.start < child.end <= b.end)
                        self.assertTrue(0 <= base <= b.size - child.size)
                candidate, work = _contour.propose(model, height, budget)
                self.assertLessEqual(work, budget)
                if candidate is not None:
                    self.assertFalse(check_placement(model, candidate))
