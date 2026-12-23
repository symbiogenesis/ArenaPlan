# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the shared placement fixtures and native input translation."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
