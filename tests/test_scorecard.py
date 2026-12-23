# SPDX-License-Identifier: Apache-2.0
"""Guard the published scorecard and distinguish a fit from a proven minimum."""

import unittest

import arenaplan as ap
from benchmarks import compare, scorecard


class TestScorecard(unittest.TestCase):
    def test_readme_matches_replayed_and_recomputed_scorecard(self):
        table = scorecard.render(rerun=True)
        self.assertIn("| ArenaPlan | 7/7 | 11/11 | 11/11 |", table)
        self.assertIn(table, (compare.ROOT / "README.md").read_text(encoding="utf-8"))

    def test_rerun_checks_extents_and_only_requires_claimed_optima(self):
        # Concurrent one-byte objects aligned to four leave an unavoidable hole.
        buffers = [{"id": key, "size": 1, "alignment": 4, "intervals": [[0, 1]],
                    "allowed_pools": ["arena"]} for key in ("a", "b")]
        instance = ap.parse_instance({"name": "hole", "buffers": buffers,
                                      "pools": [{"id": "arena", "capacity": 5}]})
        scorecard._rerun(instance, 1000, {"height": 5})
        with self.assertRaisesRegex(ValueError, "extents"):
            scorecard._rerun(instance, 1000, {"height": 4})
        with self.assertRaisesRegex(ValueError, "optimality"):
            scorecard._rerun(instance, 1000, {"height": 5, "optimality": {}})
