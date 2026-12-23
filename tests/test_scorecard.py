# SPDX-License-Identifier: Apache-2.0
"""Guard the published scorecard and distinguish a fit from a proven minimum."""

import unittest

import arenaplan as ap
from benchmarks import compare, scorecard


class TestScorecard(unittest.TestCase):
    def test_readme_matches_replayed_and_recomputed_scorecard(self):
        table = scorecard.render(rerun=True)
        self.assertIn("| ArenaPlan | 7/7 | 11/11 | 11/11 |", table)
        self.assertIn("| MiniMalloc fit | 7/7 | 11/11 | 8/11 |", table)
        self.assertIn("| A–K | ArenaPlan | 144 (93,725) steps |", table)
        self.assertIn("| 7 traces | MiniMalloc fit | 0 backtracks |", table)
        self.assertIn("| 7 traces | ExecuTorch | 5 (32) placements |", table)
        self.assertIn("| A–K | idealloc | 1 iteration |", table)
        self.assertIn(table, (compare.ROOT / "README.md").read_text(encoding="utf-8"))

    def test_costs_include_unsuccessful_attempts_and_keep_process_peaks_separate(self):
        runs = [
            {"status": status, "backtracks": work, "planning_ns": 1000, "worker_ns": ms * 1_000_000,
             "host_kib": host, "child_kib": child}
            for status, work, ms, host, child in [
                ("checked feasible", 0, 2, 4096, 0),
                ("no result", 500, 5000, 1024, 2560),
                ("checked feasible", 7, 1, 2048, 0),
            ]
        ]
        self.assertEqual(scorecard._costs("MiniMalloc", runs, "worker_ns"),
                         "7 (500) backtracks | 2.00 (5,000.00) | 4.0 | 2.5")
        runs[0]["backtracks"] = False
        with self.assertRaisesRegex(ValueError, "backtracks"):
            scorecard._costs("MiniMalloc", runs, "worker_ns")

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
        with self.assertRaisesRegex(ValueError, "search work"):
            scorecard._rerun(instance, 1000, {"height": 5, "search_work": 0})
