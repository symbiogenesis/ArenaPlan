# SPDX-License-Identifier: Apache-2.0
"""Offline guards for the optional MiniMalloc comparison."""

import json
import unittest
from types import SimpleNamespace

from arenaplan import adapters, core
from benchmarks import minimalloc_run as run
from tests.test_adapters import Solution, mini_module


class TestMiniMallocRun(unittest.TestCase):
    def test_translation_preserves_gaps_and_fixed_locations(self) -> None:
        raw = {"name": "gap", "pools": [{"id": "p", "capacity": 8}],
               "buffers": [{"id": "x", "size": 2, "allowed_pools": ["p"], "alignment": 2,
                            "intervals": [[0, 1], [2, 4]], "fixed_offset": 2}]}
        instance = core.parse_instance(raw)
        problem = run._problem(instance, mini_module())
        buffer, = adapters.minimalloc_instance(problem).buffers
        self.assertEqual(buffer.intervals, ((0, 1), (2, 4)))
        self.assertEqual((buffer.fixed_offset, buffer.alignment), (2, 2))
        raw["pools"][0]["reserved"] = [[0, 1]]
        with self.assertRaises(core.UnsupportedError):
            run._problem(core.parse_instance(raw), mini_module())

    def test_original_checker_can_reject_an_upstream_success(self) -> None:
        instance = core.parse_instance(json.loads((run.EXAMPLES / "instance.json").read_bytes()))
        problem = run._problem(instance, mini_module())
        mm = SimpleNamespace(validate=lambda *_: "good", ValidationResult=SimpleNamespace(GOOD="good"))
        with self.assertRaisesRegex(RuntimeError, "no layout"):
            run._checked(instance, mm, problem, None)
        with self.assertRaisesRegex(core.PlannerError, "overlap"):
            run._checked(instance, mm, problem, Solution([0, 0, 0], 4))
        with self.assertRaisesRegex(RuntimeError, "height"):
            run._checked(instance, mm, problem, Solution([0, 4, 0], 6))
        rows = run._checked(instance, mm, problem, Solution([0, 4, 0], 7))
        self.assertEqual(run._execute(rows), [5, 7])
