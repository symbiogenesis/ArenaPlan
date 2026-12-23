# SPDX-License-Identifier: Apache-2.0
"""Regression checks for the contour sweep and insertion rank scan."""

import unittest

from arenaplan import _contour


class ContourStateTests(unittest.TestCase):
    def test_failed_split_restores_crossings_and_heights(self):
        # On the first branch the left subproblem succeeds and the right
        # fails. A later branch must be free to cross the old cut again.
        spans = [(0, 2, 3), (0, 4, 2), (0, 1, 2), (0, 3, 4),
                 (1, 3, 2), (3, 4, 6), (2, 4, 3)]
        blocks = [_contour._Block(*span, ((str(i), 0),)) for i, span in enumerate(spans)]
        self.assertEqual(_contour._pack(blocks, 11, 8, False), (None, 8))
        offsets = {"0": 8, "1": 0, "2": 6, "3": 2, "4": 6, "5": 2, "6": 8}
        self.assertEqual(_contour._pack(blocks, 11, 9, False), (offsets, 9))
