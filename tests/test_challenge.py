# SPDX-License-Identifier: Apache-2.0
"""Offline coverage of MiniMalloc CSV comparison and replay."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import arenaplan as ap
from arenaplan import adapters
from benchmarks import challenge, compare
from tests.test_adapters import Solution, mini_module

# Nonzero time origin and reuse at a shared endpoint, as in the upstream CSVs.
CSV = b"id,lower,upper,size\n0,5,8,4\n1,8,12,2\n2,8,10,2\n"


class TestRetainedChallenge(unittest.TestCase):
    def test_replay_every_input_and_placement_without_native_dependencies(self):
        path = Path(challenge.__file__).with_suffix(".json")
        report = json.loads(path.read_bytes())
        table = challenge.render(report)
        self.assertEqual(len(report["cases"]), 11)
        for case in report["cases"]:
            self.assertEqual(case["runs"]["ArenaPlan"]["height"], case["peak_bytes"], case["csv"])
            for run in case["runs"].values():
                self.assertEqual("optimality" in run, run["height"] == case["peak_bytes"])
        self.assertEqual(len(table.splitlines()), 13)
        self.assertIn("| A | 154 | 1,048,576 |", table)
        self.assertIn("| K | 454 | 1,048,576 |", table)


class TestChallenge(unittest.TestCase):
    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = challenge._file(self.source, "A")
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(CSV)
        self.enterContext(patch.object(challenge, "PINS", {"A": hashlib.sha256(CSV).hexdigest()}))

    def _measure(self):
        mm = mini_module()
        mm._minimalloc = SimpleNamespace(__file__=__file__)
        mm.from_csv_file = lambda path: adapters.minimalloc_from_csv(Path(path).read_text(), mm, 0)
        mm.SolverParams = SimpleNamespace
        mm.ValidationResult = SimpleNamespace(GOOD="good")
        mm.validate = Mock(return_value="good")
        modes = []

        def solver(params):
            modes.append((params.minimize_capacity, params.timeout))
            answer = None if params.minimize_capacity else Solution([0, 0, 2], 4)
            return SimpleNamespace(solve=lambda problem: answer, get_backtracks=lambda: 23 if answer is None else 0)

        mm.Solver = solver

        def trial(method, raw, options):
            return compare._measure(method, ap.parse_instance(raw), options)

        with patch.dict(sys.modules, {"minimalloc": mm}), patch.object(compare, "trial", trial):
            report = challenge.measure(self.source)
        self.assertEqual(modes, [(False, 5), (True, 5)])
        self.assertEqual(mm.validate.call_count, 3)  # Worker checks native result, parent checks both.
        return json.loads(json.dumps(report))

    def test_embedded_csv_offsets_and_zero_work_proofs(self):
        report = self._measure()
        case, = report["cases"]
        self.assertEqual(case["peak_bytes"], 4)
        self.assertEqual(case["runs"]["MiniMalloc fit"]["offsets"], [0, 0, 2])
        self.assertEqual(case["runs"]["MiniMalloc fit"]["backtracks"], 0)
        self.assertEqual(case["runs"]["MiniMalloc min"]["backtracks"], 23)
        for run in case["runs"].values():
            self.assertGreaterEqual(run["worker_ns"], run["planning_ns"])
        table = challenge.render(report, self.source)
        self.assertIn("| A | 3 | 4 | 4 (optimal) | 4 (optimal) | no result |", table)
        self.path.write_bytes(CSV.replace(b"0,5,", b"0,6,"))
        with self.assertRaisesRegex(ValueError, "local CSV"):
            challenge.render(report, self.source)
        self.path.unlink()
        self.assertEqual(challenge.render(report), table)
        case["csv_lines"][1] = "0,6,8,4"
        with self.assertRaisesRegex(ValueError, "pinned"):
            challenge.render(report)

    def test_reject_inconsistent_claims_and_corrupt_offsets(self):
        report = self._measure()
        case, = report["cases"]
        run = case["runs"]["MiniMalloc fit"]
        for field, value in [("offsets", [0, 0, 0]), ("offsets", [0, 0]),
                             ("height", 4.0), ("optimality", {}), ("status", "no result")]:
            with self.subTest(field=field), patch.dict(run, {field: value}), self.assertRaises(ValueError):
                challenge.render(report)
        with patch.dict(case, peak_bytes=5), self.assertRaises(ValueError):
            challenge.render(report)
        with patch.dict(report["settings"], alignment_bytes=True), self.assertRaises(ValueError):
            challenge.render(report)
        absent = case["runs"]["MiniMalloc min"]
        with patch.dict(absent, status="checked infeasible"), self.assertRaises(ValueError):
            challenge.render(report)
        report["cases"].clear()
        with self.assertRaises(ValueError):
            challenge.render(report)

    def test_at_peak_layout_requires_its_saved_proof(self):
        report = self._measure()
        del report["cases"][0]["runs"]["ArenaPlan"]["optimality"]
        with self.assertRaisesRegex(ValueError, "missing optimality proof"):
            challenge.render(report)

    def test_search_work_must_fit_the_recorded_budget(self):
        report = self._measure()
        run = report["cases"][0]["runs"]["ArenaPlan"]
        for work in (True, -1, challenge.SETTINGS["search_budget"] + 1):
            with patch.dict(run, search_work=work), self.assertRaisesRegex(ValueError, "search work"):
                challenge.render(report)
