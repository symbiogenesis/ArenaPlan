# SPDX-License-Identifier: Apache-2.0
"""Offline checks around the optional GreedyMemoryPlanner process."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from arenaplan import core
from benchmarks import tflm_run


class TestTflmRun(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = json.loads((Path(__file__).resolve().parents[1] / "examples/instance.json").read_bytes())

    def test_inclusive_end_and_independent_check(self) -> None:
        instance = core.parse_instance(self.raw)
        self.assertEqual(tflm_run._input(instance), "3 1\n4 0 1\n3 1 2\n2 2 3\n")
        with patch.object(tflm_run.subprocess, "run") as run:
            run.return_value.stdout = "7 0 4 0\n"
            rows = tflm_run.candidate(instance, Path("unused"))
            self.assertEqual(core.pool_heights(instance, rows), {"scratch": 7})
            for bad in ("7 0 4", "7 0 0 0", "6 0 4 0", "7 0 -1 0", "junk"):
                run.return_value.stdout = bad
                with self.assertRaises(ValueError):
                    tflm_run.candidate(instance, Path("unused"))

    def test_unsupported_inputs_never_reach_native_code(self) -> None:
        with patch.object(tflm_run.subprocess, "run") as run:
            for changes in ({"alignment": 2}, {"intervals": []}, {"fixed_offset": 0},
                            {"intervals": [[0, 1], [2, 3]]}, {"size": 1 << 31}):
                x, *rest = self.raw["buffers"]
                instance = core.parse_instance({**self.raw, "buffers": [{**x, **changes}, *rest]})
                with self.assertRaises(core.UnsupportedError):
                    tflm_run.candidate(instance, Path("unused"))
            for b in self.raw["buffers"]:
                b["alignment"] = 2  # Filter's three bytes would need padding.
            with self.assertRaises(core.UnsupportedError):
                tflm_run.candidate(core.parse_instance(self.raw), Path("unused"))
            run.assert_not_called()
