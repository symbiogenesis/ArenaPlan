# SPDX-License-Identifier: Apache-2.0
"""Regression checks for the contour sweep and insertion rank scan."""

import random
import unittest
from unittest.mock import patch

from arenaplan import _contour


class ContourStateTests(unittest.TestCase):
    def test_incremental_paths_equal_full_sweeps_before_every_insertion(self):
        rng = random.Random(86)  # noqa: S311 - deterministic test cases
        ranks = _contour._ranks
        for _ in range(15):
            blocks = []
            for i in range(14):
                start = rng.randrange(10)
                blocks.append(_contour._Block(start, start + rng.randint(1, 5),
                                              rng.randint(1, 20), ((str(i), 0),)))
            neighbors = [bytes(b.start < x.end and x.start < b.end for x in blocks) for b in blocks]

            def sweep(order):
                levels = [0] * len(blocks)
                placed = []
                for i in order:
                    base = max((levels[j] for j in placed if neighbors[i][j]), default=0)
                    levels[i] = base + blocks[i].size
                    placed.append(i)
                return levels

            def checked(row, size, order, below, above, limit):
                self.assertEqual(below, sweep(order))
                self.assertEqual(above, sweep(reversed(order)))
                return ranks(row, size, order, below, above, limit)

            # An unattainable target exercises group removals and cutoffs.
            with patch.object(_contour, "_ranks", checked):
                best, used = _contour._rebuild(blocks, neighbors, 0, 240, sweep)
            self.assertEqual(used, 240)
            self.assertIsNotNone(best)

    def test_failed_split_restores_crossings_and_heights(self):
        # On the first branch the left subproblem succeeds and the right
        # fails. A later branch must be free to cross the old cut again.
        spans = [(0, 2, 3), (0, 4, 2), (0, 1, 2), (0, 3, 4),
                 (1, 3, 2), (3, 4, 6), (2, 4, 3)]
        blocks = [_contour._Block(*span, ((str(i), 0),)) for i, span in enumerate(spans)]
        self.assertEqual(_contour._pack(blocks, 11, 8, False), (None, 8))
        offsets = {"0": 8, "1": 0, "2": 6, "3": 2, "4": 6, "5": 2, "6": 8}
        self.assertEqual(_contour._pack(blocks, 11, 9, False), (offsets, 9))

    def test_rollback_lowers_base_of_block_starting_inside_removed_span(self):
        # Placing block 5 over [0, 3) raises block 3's base to 5 at tick 2.
        # Undoing that branch must let block 3 start at byte 2 again.
        spans = [(0, 5, 2), (4, 6, 3), (0, 2, 5), (2, 5, 4), (5, 6, 7), (0, 3, 3)]
        blocks = [_contour._Block(*span, ((str(i), 0),)) for i, span in enumerate(spans)]
        self.assertEqual(_contour._pack(blocks, 10, 7, False), (None, 7))
        offsets = {"0": 0, "1": 7, "2": 2, "3": 2, "4": 0, "5": 7}
        self.assertEqual(_contour._pack(blocks, 10, 8, False), (offsets, 8))

    def test_rank_scan_matches_each_overlapping_cut(self):
        order = [2, 3, 1, 0]
        below = [10, 6, 4, 9]
        above = [2, 6, 8, 5]
        for mask in range(1 << len(order)):
            neighbors = bytes((mask >> j) & 1 for j in range(len(order)))
            for limit in (None, 2, 10, 13, 14, 16, 20):
                expected = []
                for p in range(len(order) + 1):
                    if p < len(order) and not neighbors[order[p]]:
                        continue
                    base = max((below[j] for j in order[:p] if neighbors[j]), default=0)
                    top = max((above[j] for j in order[p:] if neighbors[j]), default=0)
                    path = base + 3 + top
                    if limit is None or path <= limit:
                        expected.append((p, base, path))
                actual = list(_contour._ranks(neighbors, 3, order, below, above, limit))
                self.assertEqual(actual, expected)
