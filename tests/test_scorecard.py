# SPDX-License-Identifier: Apache-2.0
"""Guard the published scorecard and distinguish a fit from a proven minimum."""

import csv
import unittest
from statistics import median
from unittest.mock import mock_open, patch

import arenaplan as ap
from benchmarks import compare, scorecard


class TestScorecard(unittest.TestCase):
    def test_paired_first_fit_comparison(self):
        from benchmarks import challenge

        with (compare.HERE / "first_fit.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        guide = (compare.ROOT / "docs/benchmarks.md").read_text(encoding="utf-8")
        suites = {"A–K": list(challenge.PINS), "Seven small traces": [k for k, *_ in compare.corpus()]}
        self.assertEqual(len(rows), 180)
        improvements = {"first_fit": 0, "planning": 0}
        for suite, names in suites.items():
            cases = [[r for r in rows if r["case"] == name] for name in names]
            for runs in cases:
                self.assertEqual([int(r["round"]) for r in runs], list(range(1, 11)))
                self.assertEqual({r["fit"] for r in runs}, {"0" if suite == "A–K" else "1"})
            cells = [suite]
            for metric, scale, decimals, unit in (("first_fit", 1000, 2, "µs"), ("planning", 1_000_000, 3, "ms")):
                timings = []
                for build in ("previous", "native"):
                    key = f"{build}_{metric}_ns"
                    timings.append([median(int(r[key]) for r in runs) for runs in cases])
                    value = median(timings[-1]) / scale
                    cells.append(f"{value:.{decimals}f} {unit}")
                improvements[metric] += sum(after < before for before, after in zip(*timings, strict=True))
            self.assertIn("| " + " | ".join(cells) + " |", guide)
        self.assertEqual(improvements, {"first_fit": 18, "planning": 14})

    def test_large_first_fit_medians(self):
        with (compare.HERE / "large_first_fit.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        guide = (compare.ROOT / "docs/large-intervals.md").read_text(encoding="utf-8")
        self.assertEqual(len(rows), 72)
        for n in (511, 512, 513, 600, 640, 1000, 2048, 16384, 16385):
            cells = [f"{n:,}"]
            for mode in ("short", "simultaneous"):
                runs = [r for r in rows if int(r["buffers"]) == n and r["lifetimes"] == mode]
                self.assertEqual([int(r["round"]) for r in runs], [1, 2, 3, 4])
                self.assertEqual(len({r["height"] for r in runs}), 1)
                for build in ("previous", "native"):
                    ns = median(int(r[f"{build}_first_fit_ns"]) for r in runs)
                    cells.append(f"{ns / 1_000_000:.3f}")
            self.assertIn("| " + " | ".join(cells) + " |", guide)

    def test_worker_peak_excludes_launcher_and_retains_legacy_fallback(self):
        with patch("builtins.open", mock_open(read_data="VmRSS: 42 kB\nVmHWM:\t 2048 kB\n")):
            self.assertEqual(compare._worker_peak(), 2048)
        with patch("builtins.open", side_effect=FileNotFoundError):
            self.assertIsNone(compare._worker_peak())
        run = dict(search_work=1, planning_ns=2000, child_kib=0, host_kib=65536)
        self.assertIn("64.0 | —", scorecard._costs("ArenaPlan", [run], "planning_ns"))
        worker = dict(run, worker_kib=2048)
        self.assertIn("2.0 | —", scorecard._costs("ArenaPlan", [worker], "planning_ns"))
        with self.assertRaisesRegex(ValueError, "worker_kib"):
            scorecard._costs("ArenaPlan", [worker, run], "planning_ns")

    def test_readme_matches_replayed_and_recomputed_scorecard(self):
        table = scorecard.render(rerun=True, summary=True)
        self.assertIn("| ArenaPlan | 11/11 | 11/11 | 5.29 ms | 7/7 | 0.26 ms |", table)
        self.assertIn("| MiniMalloc fit | 11/11 | 8/11 |", table)
        self.assertIn("| idealloc | 0/33 | 0/33 | 15.06 ms | 21/21 | 9.28 ms |", table)
        self.assertIn(table, (compare.ROOT / "README.md").read_text(encoding="utf-8"))

    def test_benchmark_guide_matches_detailed_scorecard(self):
        table = scorecard.render()
        self.assertIn("| ArenaPlan | 7/7 | 11/11 | 11/11 |", table)
        self.assertIn("| MiniMalloc fit | 7/7 | 11/11 | 8/11 |", table)
        _, large, small = table.split("#### ")
        self.assertTrue(large.startswith("MiniMalloc challenging suite A–K"))
        self.assertRegex(large, r"\| ArenaPlan \| .* \| 144 \(93,725\) steps \|")
        self.assertRegex(large, r"\| idealloc \| .* \| 1 iteration \|")
        self.assertTrue(small.startswith("Seven smaller traces"))
        self.assertRegex(small, r"\| MiniMalloc fit \| .* \| 0 backtracks \|")
        self.assertRegex(small, r"\| ExecuTorch \| .* \| 5 \(32\) placements \|")
        self.assertIn(table, (compare.ROOT / "docs/benchmarks.md").read_text(encoding="utf-8"))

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
                         "2.00 | 5,000.00 | 4.0 | 2.5 | 7 (500) backtracks")
        runs[0]["backtracks"] = False
        with self.assertRaisesRegex(ValueError, "backtracks"):
            scorecard._costs("MiniMalloc", runs, "worker_ns")

    def test_rerun_checks_extents_and_only_requires_claimed_optima(self):
        # A grid witness now proves the previously unresolved alignment hole.
        buffers = [{"id": key, "size": 1, "alignment": 4, "intervals": [[0, 1]],
                    "allowed_pools": ["arena"]} for key in ("a", "b")]
        instance = ap.parse_instance({"name": "hole", "buffers": buffers,
                                      "pools": [{"id": "arena", "capacity": 5}]})
        scorecard._rerun(instance, 1000, {"height": 5})
        with self.assertRaisesRegex(ValueError, "extents"):
            scorecard._rerun(instance, 1000, {"height": 4})
        scorecard._rerun(instance, 1000, {"height": 5, "optimality": {}})
        with self.assertRaisesRegex(ValueError, "search work"):
            scorecard._rerun(instance, 1000, {"height": 5, "search_work": 0})
        # The odd cycle needs three bytes, but its largest clique has size two.
        cycle = ap.parse_instance({
            "name": "odd cycle", "pools": [{"id": "arena", "capacity": 3}],
            "buffers": [{"id": k, "size": 1, "allowed_pools": ["arena"]} for k in "abcde"],
            "conflicts": [list(pair) for pair in ("ab", "bc", "cd", "de", "ea")],
        })
        scorecard._rerun(cycle, 1000, {"height": 3})
        with self.assertRaisesRegex(ValueError, "optimality"):
            scorecard._rerun(cycle, 1000, {"height": 3, "optimality": {}})
