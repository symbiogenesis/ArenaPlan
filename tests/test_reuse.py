# SPDX-License-Identifier: Apache-2.0
"""Soft address reuse, independent scoring and ceiling protection."""

import random
import unittest

import arenaplan as ap
from arenaplan.reuse import _best_start
from benchmarks import pypto
from tests.test_pypto import capture


def problem(*buffers, capacity=2, reserved=(), conflicts=()):
    return ap.parse_instance({
        "name": "reuse",
        "pools": [{"id": "p", "capacity": capacity, "reserved": reserved}],
        "buffers": [dict({"allowed_pools": ["p"], "size": 1}, **b) for b in buffers],
        "conflicts": conflicts,
    })


def placement(**positions):
    return [{"id": name, "pool": "p", "offset": offset} for name, offset in positions.items()]


class TestReuse(unittest.TestCase):
    def test_sweep_matches_all_aligned_addresses(self):
        rng = random.Random(193)  # noqa: S311 - deterministic differential test
        for _ in range(1500):
            domain = range(rng.randrange(6), rng.randrange(32), rng.randrange(1, 12))
            hard, soft = [], []
            for _ in range(rng.randrange(16)):
                left = rng.randrange(-20, 40)
                right = left + rng.randrange(1, 25)
                if rng.randrange(4):
                    soft.append((left, right, rng.randint(1, 100)))
                else:
                    hard.append((left, right))
            brute = [(sum(w for i, j, w in soft if i <= x < j), x)
                     for x in domain if all(not i <= x < j for i, j in hard)]
            self.assertEqual(_best_start(domain, hard, soft), min(brute, default=None))

    def test_only_explicit_limits_permit_spending_more_bytes(self):
        inst = problem({"id": "a", "intervals": [[0, 1]]}, {"id": "b", "intervals": [[1, 2]]})
        pairs = [["a", "b", 3]]
        base = placement(a=0, b=0)
        for result in (ap.solve(inst, auto=True, reuse_penalties=pairs, certify=True),
                       ap.plan(inst, base, auto=True, reuse_penalties=pairs),
                       ap.plan(inst, base, auto=True, reuse_penalties=pairs, allow_pool_regression=True)):
            self.assertEqual(result["placement"], base)
            self.assertEqual(result["evidence"]["reuse"]["cost"], 3)
            self.assertEqual(result["evidence"]["reuse"]["pool_limits"], {"p": 1})
            self.assertEqual(ap.verify_evidence(inst, result)["pool_heights"], {"p": 1})
        expanded = ap.solve(inst, mode="limited", pool_limits={"p": 2}, certify=True, reuse_penalties=pairs)
        self.assertEqual(ap.reuse_cost(inst, expanded["placement"], pairs), 0)
        self.assertEqual(expanded["evidence"]["reuse"]["initial_cost"], 3)
        self.assertEqual(expanded["evidence"]["reuse"]["cost"], 0)
        self.assertEqual(expanded["evidence"]["reuse"]["initial_pool_heights"], {"p": 1})
        self.assertEqual(expanded["evidence"]["reuse"]["pool_heights"], {"p": 2})
        self.assertEqual(ap.verify_evidence(inst, expanded)["status"], "checked feasible")

    def test_full_pool_can_require_moving_an_unweighted_blocker(self):
        inst = problem(*[{"id": name} for name in "abxy"], conflicts=[["a", "x"], ["b", "y"]])
        pairs = [["a", "b", 1]]
        base = placement(a=0, b=0, x=1, y=1)
        result = ap.plan(inst, base, reuse_penalties=pairs, auto=True, certify=True)
        self.assertEqual(ap.reuse_cost(inst, result["placement"], pairs), 0)
        self.assertEqual(ap.verify_evidence(inst, result, work_budget=0)["status"], "checked optimal")
        self.assertEqual(ap.pool_heights(inst, result["placement"]), {"p": 2})

    def test_weighted_choice_and_immutable_input_snapshot(self):
        inst = problem({"id": "x", "fixed_offset": 0}, {"id": "y", "fixed_offset": 1}, {"id": "z"})
        pairs = [["x", "z", 8], ["z", "y", 1]]

        def change_weights(_):
            pairs.clear()
            return placement(x=0, y=1, z=0)

        result = ap.solve(inst, candidates=[change_weights], reuse_penalties=pairs, auto=True)
        self.assertEqual(pairs, [])
        self.assertEqual(result["placement"], placement(x=0, y=1, z=1))
        self.assertEqual(result["evidence"]["reuse"]["cost"], 1)
        self.assertEqual(result["evidence"]["reuse"]["pair_count"], 2)

    def test_displaced_view_alignment_and_reservations(self):
        inst = problem({"id": "a", "size": 9, "alignment": 3},
                       {"id": "b", "size": 2, "alias_of": "a", "alias_offset": 1, "alignment": 2},
                       {"id": "x", "fixed_offset": 4, "size": 5},
                       capacity=24, reserved=[[13, 15]])
        pairs = [["x", "b", 9]]
        result = ap.solve(inst, mode="limited", pool_limits={"p": 24}, reuse_penalties=pairs)
        self.assertEqual(result["placement"], placement(a=15, b=16, x=4))
        self.assertEqual(ap.reuse_cost(inst, result["placement"], pairs), 0)
        self.assertEqual(ap.reuse_cost(inst, placement(a=3, b=4, x=4), pairs), 9)
        with self.assertRaises(ap.PlannerError):
            ap.reuse_cost(inst, result["placement"], [["a", "b", 1]])

    def test_multi_pool_and_zero_size(self):
        inst = ap.parse_instance({"name": "two", "pools": [{"id": p, "capacity": 2} for p in "pq"],
                                  "buffers": [{"id": b, "size": size, "allowed_pools": ["p", "q"]}
                                              for b, size in (("a", 2), ("b", 2), ("z", 0))]})
        pairs = [["a", "b", 2], ["a", "z", 1]]
        self.assertEqual(ap.reuse_cost(inst, placement(a=0, b=0, z=1), pairs), 2)
        result = ap.solve(inst, mode="limited", pool_limits={"p": 2, "q": 2}, reuse_penalties=pairs)
        self.assertEqual(ap.reuse_cost(inst, result["placement"], pairs), 0)
        self.assertEqual(ap.pool_heights(inst, result["placement"]), {"p": 2, "q": 2})

    def test_validation_and_rechecking(self):
        inst = problem({"id": "a", "size": 2}, {"id": "b", "size": 2}, capacity=4)
        self.assertEqual(ap.reuse_cost(inst, placement(a=0, b=1), [["a", "b", 7]]), 7)
        self.assertEqual(ap.reuse_cost(inst, placement(a=0, b=2), [["a", "b", 7]]), 0)
        with self.assertRaises(ap.PlannerError):
            ap.reuse_cost(inst, placement(a=0, b=3), [])
        for pairs in ([["a", "b", True]], [["a", "b", 0]], [["a", "b", -1]], [["a", "b", 1 << 63]],
                      [["a", "a", 3]], [["a", "q", 2]], [["a", "b"]], [["a", "b", 3], ["b", "a", 2]], {}):
            with self.subTest(pairs=pairs), self.assertRaises(ap.PlannerError):
                ap.solve(inst, reuse_penalties=pairs)

    def test_budget_and_determinism(self):
        inst = problem(*[{"id": b} for b in "abcdef"])
        pairs = [(a, b, 2) for a in "abcdef" for b in "abcdef" if a < b]
        for work in (0, 1, 100):
            def run():
                return ap.solve(inst, mode="limited", pool_limits={"p": 2}, candidates=[placement(
                    a=0, b=0, c=0, d=0, e=0, f=0)], work_budget=work, reuse_penalties=pairs)

            result = run()
            self.assertEqual(result, run())
            diagnostics = result["evidence"]["reuse"]
            self.assertLessEqual(diagnostics["work"], diagnostics["budget"])
            self.assertLessEqual(diagnostics["budget"], 4 * work)
            self.assertEqual(diagnostics["cost"], ap.reuse_cost(inst, result["placement"], pairs))
            if work == 0:
                self.assertEqual(diagnostics["cost"], 30)
            else:
                self.assertLess(diagnostics["cost"], 30)

    def test_pypto_reuse_command_keeps_original_peak_report(self):
        case = pypto._geometry(capture(), "fixture")
        self.assertEqual(case.reuse_penalties, (("1", "9", 1),))
        report = pypto.measure([case], 100, None, None, [], 20, 0)
        before = pypto.render(report, [case])
        table = pypto.reuse_table(report, [case])
        self.assertIn("1 cases with reuse penalties", table)
        self.assertIn("| 0 | 1 | 0 | 1 | 0 | 0 |", table)
        self.assertEqual(pypto.render(report, [case]), before)


if __name__ == "__main__":
    unittest.main()
