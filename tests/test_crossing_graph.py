# SPDX-License-Identifier: Apache-2.0
"""The crossing recognizer preserves ID-ordered BFS and its odd-cycle witnesses."""

import unittest
from unittest.mock import patch

from arenaplan import _stacks, parse_instance, structure


def _case(intervals):
    # Reverse the input to distinguish ID order from traversal of the input.
    return structure.convert(parse_instance({
        "name": "crossings", "pools": [{"id": "p", "capacity": len(intervals)}],
        "buffers": [{"id": f"{i:02}", "size": 1, "allowed_pools": ["p"], "intervals": [intervals[i]]}
                    for i in reversed(range(len(intervals)))],
    }), max_objects=len(intervals))


class TestCrossingGraph(unittest.TestCase):
    def test_equal_nested_and_adjacent_intervals_do_not_cross(self):
        case = _case([(0, 4), (1, 5), (2, 5), (4, 6), (6, 7), (0, 4)])
        self.assertEqual(_stacks.two_colouring(case), {
            "bipartite": True, "lower": ["00", "03", "04", "05"],
            "upper": ["01", "02"], "odd_cycle": None,
        })

    def test_dense_and_chordless_odd_cycles(self):
        for intervals, expected in (
            ([(i, i + 100) for i in range(100)], ["01", "00", "02"]),
            ([(0, 3), (2, 5), (4, 7), (6, 9), (1, 8)], ["02", "01", "00", "04", "03"]),
        ):
            case = _case(intervals)
            with patch.object(_stacks, "crossing_pairs", side_effect=AssertionError):
                self.assertEqual(_stacks.two_colouring(case), {
                    "bipartite": False, "lower": None, "upper": None, "odd_cycle": expected,
                })
            edges = set(_stacks.crossing_pairs(case))
            for i, node in enumerate(expected):
                self.assertIn(tuple(sorted((expected[i - 1], node))), edges)
