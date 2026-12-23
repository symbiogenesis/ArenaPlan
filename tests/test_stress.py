# SPDX-License-Identifier: Apache-2.0
"""Feasible constructions, independent replay and probe isolation."""

import json
import tracemalloc
import unittest
from unittest.mock import patch

import arenaplan as ap
from benchmarks import stress


class TestStress(unittest.TestCase):
    def test_layouts_are_valid_before_planning(self):
        for family in stress.FAMILIES:
            for index in range(12):
                case = stress.generate(family, 857, index)
                self.assertEqual(case, stress.generate(family, 857, index))
                inst = case.instance
                self.assertFalse(ap.check_placement(inst, case.witness))
                self.assertLessEqual(stress._floor(inst), sum(ap.pool_heights(inst, case.witness).values()))
                self.assertTrue(inst.conflicts)
                self.assertTrue(all(pool.reserved for pool in inst.pools))
                self.assertEqual(sum(b.fixed_offset is not None for b in inst.buffers), 1)
                self.assertGreater(len({b.alignment for b in inst.buffers}), 1)
                self.assertTrue(any(len(b.allowed_pools) > 1 for b in inst.buffers))
                self.assertEqual(any(len(b.intervals) > 1 for b in inst.buffers), family == "relay")
                views = [b for b in inst.buffers if b.alias_of is not None]
                self.assertEqual(len(views), 4)
                for view in views:
                    root = next(b for b in inst.buffers if b.id == view.alias_of)
                    self.assertGreater(view.alias_offset, 0)
                    self.assertGreater(view.intervals[-1][1], root.intervals[-1][1])

    def test_probe_is_finite_and_receives_no_offsets(self):
        with patch.object(ap, "solve", wraps=ap.solve) as solve:
            selected = stress.select(47, 2, 3)
        self.assertEqual(solve.call_count, 3)
        for call in solve.call_args_list:
            self.assertEqual(len(call.args), 1)
            self.assertNotIn("candidates", call.kwargs)
            self.assertEqual(call.kwargs["work_budget"], stress.PROBE_STEPS)
            self.assertEqual(call.kwargs["replay_budget"], 0)
            self.assertFalse(call.kwargs["certify"])
            self.assertTrue(call.args[0].name.startswith("tiles-"))
        self.assertEqual(selected, stress.select(47, 2, 3))
        with self.assertRaises(ValueError):
            stress.generate("relay", 47, 2, 1)
        with self.assertRaises(ValueError):
            stress.select(47, 2, 0)

    def test_saved_cases_replay_without_search_and_freeze_without_probe(self):
        report = json.loads(json.dumps(stress.measure(count=1, budget=64)))
        with patch.object(ap, "solve", side_effect=AssertionError("unexpected solve")):
            text = stress.render(report)
        self.assertIn("p95 ms", text)
        self.assertIn("| tiles |", text)
        self.assertIn("| relay |", text)
        with patch.object(stress, "select", side_effect=AssertionError("unexpected probe")):
            frozen = stress.measure(budget=0, frozen=report)
        self.assertEqual([r["trial"] for r in report["cases"]], [r["trial"] for r in frozen["cases"]])
        self.assertEqual(stress.render(frozen).count("0/1"), 2)
        for row in frozen["cases"]:
            self.assertEqual(row["result"]["evidence"]["status"], "unknown")
            with patch.dict(row["result"]["evidence"], status="checked infeasible"), self.assertRaises(ValueError):
                stress.render(frozen)

    def test_rejects_changes_to_results_and_identifiers(self):
        report = stress.measure(count=1)
        row = next(r for r in report["cases"] if r["result"]["placement"])
        for values in ({"family": "other"}, {"index": False}, {"elapsed_ns": -1},
                       {"peak_python_bytes": 1234}, {"trial": report["probes"]}):
            with self.subTest(values=values), patch.dict(row, values), self.assertRaises(ValueError):
                stress.render(report)
        evidence = row["result"]["evidence"]
        for values in ({"search_work": True}, {"search_work": 501}, {"instance_digest": "altered"}):
            with self.subTest(values=values), patch.dict(evidence, values), self.assertRaises(ValueError):
                stress.render(report)
        row["result"]["placement"][0]["offset"] = 10**6
        with self.assertRaises(ValueError):
            stress.render(report)

    @unittest.skipIf(tracemalloc.is_tracing(), "tracing is already enabled")
    def test_memory_pass_is_separate_and_optional(self):
        report = stress.measure(count=1, probes=1, memory=True, budget=0)
        self.assertFalse(tracemalloc.is_tracing())
        self.assertTrue(all(row["peak_python_bytes"] > 0 for row in report["cases"]))
        self.assertIn("Peak Python bytes", stress.render(report))


if __name__ == "__main__":
    unittest.main()
