# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the shared placement fixtures and native input translation."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import cross_check


class TestCrossCheck(unittest.TestCase):
    def test_offline_corpus(self) -> None:
        report = cross_check.compare()
        self.assertEqual(report["disagreements"], [])
        rows = {row["case"]: row for row in report["results"]}
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows["adjacent/reuse"]["python"], "accepted")
        self.assertEqual(rows["extended-endpoint/reuse"]["python"], "rejected")
        self.assertEqual(rows["view/live-view"]["holdfast"], "skipped")
        self.assertEqual(rows["view/live-view"]["tflm"], "unsupported")
        self.assertEqual(rows["multiple-pools/collision"]["holdfast"], "unsupported")
        self.assertEqual(rows["reservation/one-byte"]["tflm"], "unsupported")
        self.assertEqual(rows["multiple-intervals/gap-reuse"]["holdfast"], "unsupported")

    def test_recorded_comparison_covers_current_fixtures(self) -> None:
        report = json.loads((cross_check.CASES / "report.json").read_bytes())
        self.assertEqual(report["disagreements"], [])
        self.assertTrue(report["tools"]["holdfast"]["rocq_replayed"])
        for case, result in zip(cross_check.cases(), report["results"], strict=True):
            self.assertEqual(result["case"], case.name)
            self.assertEqual(result["python"], case.expected)
            self.assertEqual(result["holdfast"], case.expected)
            expected = "unsupported" if cross_check._tflm_input(case) is None else case.expected
            self.assertEqual(result["tflm"], expected)

    def test_consumer_checks_every_row_and_rejects_short_replay(self) -> None:
        from scripts.qualify_holdfast import consumer_checks

        report = json.loads((cross_check.CASES / "report.json").read_bytes())
        with patch.object(cross_check, "compare", return_value=report):
            self.assertEqual(consumer_checks(Path(".")), 6)
            first = report["results"][0]
            first["holdfast_c"] = "skipped"
            with self.assertRaisesRegex(ValueError, "consumer outcome"):
                consumer_checks(Path("."))
            first["holdfast_c"] = "consumed"
            report["results"].pop()
            with self.assertRaises(ValueError):
                consumer_checks(Path("."))

    def test_native_constraints_and_endpoints(self) -> None:
        cases = {case.name: case for case in cross_check.cases()}
        self.assertEqual(cross_check._tflm_input(cases["adjacent/reuse"]),
                         "2 4 2 0\n4 0 1 0\n4 2 3 0\n")
        self.assertEqual(cross_check._tflm_input(cases["conflict/reuse"]),
                         "2 4 2 1\n4 0 1 0\n4 2 3 0\n")
        self.assertIsNone(cross_check._tflm_input(cases["view/partial-reuse"]))
        self.assertFalse(cases["drained-device/reuse"].instance["conflicts"])
        late = cases["late-device/reuse"].instance
        self.assertEqual(late["conflicts"], [["phase-a@0", "phase-b@0"]])
        first, second = late["buffers"]
        self.assertGreater(first["intervals"][0][1], second["intervals"][0][0])

    def test_expanded_decisions_do_not_issue_single_pool_headers(self) -> None:
        cases = [case for case in cross_check.cases() if not cross_check._supported(case.instance)]
        self.assertEqual(len(cases), 7)
        check = Mock(side_effect=[None if c.expected == "accepted" else ValueError() for c in cases])
        engine = SimpleNamespace(source=b"checker", proofs=b"proofs", replay=Mock())
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shared = root / "examples/arena_placement_expanded.json"
        shared.parent.mkdir()
        checker = SimpleNamespace(__file__=root / "tools/toolchain/arena_placement.py",
                                  Checker=Mock(return_value=engine), check=check)
        tools = SimpleNamespace(arena_placement=checker, arena_consumer=Mock())
        with patch.dict(sys.modules, toolchain=tools), patch.object(sys, "path", sys.path.copy()), \
                patch.object(cross_check, "cases", return_value=cases):
            legacy = cross_check.compare(holdfast=root)
            self.assertTrue(all(row["holdfast"] == "unsupported" for row in legacy["results"]))
            with self.assertRaisesRegex(ValueError, "lacks expanded"):
                cross_check.compare(holdfast=root, require_expanded=True)
            check.assert_not_called()
            checker.EXPANDED_PLACEMENT = True
            shared.write_bytes(b"[]")
            with self.assertRaisesRegex(ValueError, "fixtures differ"):
                cross_check.compare(holdfast=root, require_expanded=True)
            shared.write_bytes((cross_check.CASES / "expanded.json").read_bytes())
            report = cross_check.compare(holdfast=root, replay=True, require_expanded=True)
            self.assertFalse(report["disagreements"])
            self.assertEqual([r["holdfast"] for r in report["results"]], [c.expected for c in cases])
            self.assertTrue(all(r["holdfast_c"] == r["tflm"] == "unsupported" for r in report["results"]))
            self.assertEqual(check.call_count, 7)
            engine.replay.assert_called_once()
            tools.arena_consumer.emit.assert_not_called()

    def test_expanded_limits(self) -> None:
        raw = cross_check.cases()[0].instance
        first = raw["buffers"][0]
        first["intervals"] = [[0, 1]] * 63
        raw["pools"][0]["reserved"] = [[0, 1]] * 64
        self.assertTrue(cross_check._supported(raw, expanded=True))
        raw["pools"][0]["reserved"].append([1, 2])
        self.assertFalse(cross_check._supported(raw, expanded=True))
        raw["pools"][0]["reserved"] = []
        for count in (64, 0):
            first["intervals"] = [[0, 1]] * count
            self.assertFalse(cross_check._supported(raw, expanded=True))

    def test_disagreement_preserves_reproducer(self) -> None:
        case = cross_check.cases()[0]
        case.expected = "rejected"
        with patch.object(cross_check, "cases", return_value=[case]):
            regression, = cross_check.compare()["disagreements"]
        self.assertEqual(regression["instance"], case.instance)
        self.assertEqual(regression["placement"], case.placement)
        self.assertEqual(regression["result"]["python"], "accepted")

    def test_pins_before_compilation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(cross_check.subprocess, "run") as run:
            path = Path(tmp) / "tensorflow/lite/micro/memory_planner/micro_memory_planner.h"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "pin mismatch"):
                cross_check._build_tflm(Path(tmp), Path(tmp) / "unused")
            run.assert_not_called()
