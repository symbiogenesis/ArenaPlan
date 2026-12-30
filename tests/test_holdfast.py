# SPDX-License-Identifier: Apache-2.0
"""Offline candidate checks and optional replay with the checked HoldFast parser."""

import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from arenaplan import PlannerError, UnsupportedError, parse_instance, plan
from arenaplan.holdfast import HoldFastCandidate
from scripts import check_holdfast

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PIPELINE = parse_instance(json.loads((EXAMPLES / "instance.json").read_bytes()))
BASELINE = json.loads((EXAMPLES / "baseline.json").read_bytes())


def _stub(*values):
    return HoldFastCandidate(Mock(side_effect=[SimpleNamespace(value=v) for v in values]))


class TestHoldFast(unittest.TestCase):
    def test_checked_candidate_and_retained_incumbent(self):
        # One fit call per buffer and one advance per preceding buffer.
        selected = plan(PIPELINE, BASELINE, candidates=[_stub(True, 4, True, 0, 0, True)])
        self.assertEqual(selected["evidence"]["pool_heights"], {"scratch": 7})
        self.assertEqual([row["offset"] for row in selected["placement"]], [0, 4, 0])
        for broken in (_stub(False), _stub(True, 0, True, 0, 0, True),
                       HoldFastCandidate(Mock(side_effect=RuntimeError("parser unavailable")))):
            result = plan(PIPELINE, BASELINE, candidates=[broken])
            self.assertEqual(result["placement"], BASELINE)
            self.assertTrue(result["evidence"]["rejected"])

    def test_invalid_evaluation_and_disagreement_are_errors(self):
        with self.assertRaisesRegex(PlannerError, "placement refused"):
            _stub(True, 0, True, 0, 0, True)(PIPELINE)
        for broken in (_stub(1), _stub(True, False), _stub(True, -1)):
            with self.assertRaisesRegex(PlannerError, "invalid"):
                broken(PIPELINE)
        # Even a feasible placement must match the reference first fit.
        for wrong in (_stub(False), _stub(True, 4, True, 0, 7, True)):
            with self.assertRaisesRegex(ValueError, "differs"):
                check_holdfast.compare(PIPELINE, wrong)

    def test_refuse_unsupported_before_evaluation(self):
        a, b, c = PIPELINE.buffers
        cases = [
            replace(PIPELINE, conflicts=((a.id, c.id),)),
            replace(PIPELINE, buffers=(replace(a, fixed_offset=0), b, c)),
            replace(PIPELINE, buffers=tuple(replace(a, id=str(i)) for i in range(65))),
        ]
        evaluate = Mock()
        for case in cases:
            with self.assertRaises(UnsupportedError):
                HoldFastCandidate(evaluate)(case)
        evaluate.assert_not_called()

    @unittest.skipUnless(os.getenv("ARENAPLAN_HOLDFAST_PROVE"), "supply HoldFast with Rocq")
    def test_proof_catches_translatable_wrong_decisions(self):
        compiler = check_holdfast.compiler_at(Path(os.environ["ARENAPLAN_HOLDFAST_PROVE"]))
        candidate = HoldFastCandidate(compiler.evaluate)
        check_holdfast.prove(compiler.translate(candidate.source).gallina)
        for correct, wrong in ((b"start < otherEnd", b"start <= otherEnd"),
                               (b"size <= capacity", b"size < capacity")):
            faulty = candidate.source.replace(correct, wrong)
            self.assertNotEqual(faulty, candidate.source)
            translation = compiler.translate(faulty)
            with self.assertRaisesRegex(RuntimeError, "Rocq compilation of HoldFastFirstFit.v failed"):
                check_holdfast.prove(translation.gallina)

    def test_missing_checkout(self):
        with self.assertRaisesRegex(ValueError, "missing HoldFast"):
            check_holdfast.load(EXAMPLES)

    @unittest.skipUnless(os.getenv("ARENAPLAN_HOLDFAST_ROOT"), "supply a trusted HoldFast checkout")
    def test_checked_evaluator(self):
        candidate = check_holdfast.load(Path(os.environ["ARENAPLAN_HOLDFAST_ROOT"]))
        self.assertEqual(check_holdfast.compare(PIPELINE, candidate)[-1]["offset"], 0)
        for unit in (1, 1 << 58):
            raw = {
                "name": "nested blockers", "pools": [{"id": "p", "capacity": 15 * unit}],
                "buffers": [
                    {"id": str(i), "allowed_pools": ["p"], "size": size * unit,
                     "alignment": step * unit, "intervals": [[start, end]]}
                    for i, (start, end, size, step) in enumerate(
                        [(0, 1, 10, 1), (1, 2, 6, 1), (1, 2, 3, 1), (0, 2, 3, 3)])
                ],
            }
            rows = check_holdfast.compare(parse_instance(raw), candidate)
            self.assertEqual([row["offset"] for row in rows], [0, 0, 6 * unit, 12 * unit])
            raw["pools"][0]["capacity"] -= 1
            self.assertIsNone(check_holdfast.compare(parse_instance(raw), candidate))

        # First fit can fail on a feasible input. Keep the baseline in that case.
        instance = parse_instance({
            "name": "alignment", "pools": [{"id": "p", "capacity": 5}],
            "buffers": [
                {"id": "a", "allowed_pools": ["p"], "size": 3, "intervals": [[0, 1]]},
                {"id": "b", "allowed_pools": ["p"], "size": 2, "alignment": 4, "intervals": [[0, 1]]},
            ],
        })
        baseline = [{"id": "a", "pool": "p", "offset": 2}, {"id": "b", "pool": "p", "offset": 0}]
        self.assertIsNone(check_holdfast.compare(instance, candidate))
        self.assertEqual(plan(instance, baseline, candidates=[candidate])["placement"], baseline)
