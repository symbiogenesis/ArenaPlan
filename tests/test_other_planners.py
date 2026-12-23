# SPDX-License-Identifier: Apache-2.0
"""Check capacity classifications and the retained A–K comparator placements."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import arenaplan as ap
from benchmarks import compare
from benchmarks import other_planners as other


class TestOtherPlanners(unittest.TestCase):
    def test_sum_limit_allows_measuring_an_oversized_layout(self):
        buffers = [{"id": str(i), "size": 6, "allowed_pools": ["arena"], "intervals": [[i, i + 1]]}
                   for i in range(2)]
        instance = ap.parse_instance({"name": "adjacent", "buffers": buffers,
                                      "pools": [{"id": "arena", "capacity": 10}]})
        rows = [{"id": "1", "offset": 6, "pool": "arena"}, {"id": "0", "offset": 0, "pool": "arena"}]
        result = {"status": "checked", "placement": rows, "heights": {"arena": 12}, "planning_ns": 25}
        with patch.object(compare, "trial", return_value=result) as trial:
            run = other._trial(instance, "TFLite Micro", {})
        self.assertEqual(trial.call_args.args[1]["pools"][0]["capacity"], 12)
        self.assertEqual(run, {"status": "over", "height": 12, "planning_ns": 25, "offsets": [0, 6]})
        self.assertTrue(ap.check_placement(instance, rows))
        rows[0]["offset"] = 0
        self.assertEqual(other._audit(instance, rows), ("fit", 6))
        rows[0]["offset"] = 7
        with self.assertRaises(ap.PlannerError):
            other._audit(instance, rows)

    def test_retained_placements_and_trial_counts(self):
        report = json.loads(Path(other.__file__).with_suffix(".json").read_bytes())
        corpus = other.inputs(None)
        table = other.render(report, corpus)
        self.assertIn("| Fits |", table)
        self.assertIn("| At peak |", table)
        self.assertEqual(len(report["cases"]), 11)
        trials = report["cases"][0]["runs"]["idealloc"]
        self.assertEqual(len(trials), 3)
        with patch.dict(trials[0], status="failed", offsets=[]), self.assertRaises(ValueError):
            other.render(report, corpus)
        trials.pop()
        with self.assertRaises(ValueError):
            other.render(report, corpus)
