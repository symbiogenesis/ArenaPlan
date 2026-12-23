# SPDX-License-Identifier: Apache-2.0
"""Bounded propagation proposals versus the independent Cartesian model."""

import random
import unittest
from itertools import combinations
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _finite, _search
from benchmarks import stress


def propose(inst, budget=256, limits=None):
    pools = {p.id: p for p in inst.pools}
    if limits is None:
        limits = {p.id: p.capacity for p in inst.pools}
    families = _search._families(inst, pools, limits)
    return _finite.propose(inst, limits, families, pools, set(inst.conflicts), budget)


class TestFinite(unittest.TestCase):
    def test_matches_cartesian_feasibility_on_small_domains(self):
        rng = random.Random(419)  # noqa: S311 - reproducible differential test
        fits = 0
        for case in range(120):
            buffers = []
            for name in "xyz":
                start = rng.randrange(3)
                row = {"id": name, "size": rng.randint(1, 3), "alignment": rng.randint(1, 3),
                       "allowed_pools": rng.choice([["a"], ["b"], ["a", "b"]]),
                       "intervals": [[start, start + rng.randint(1, 3)]]}
                if rng.randrange(6) == 0:
                    row["fixed_offset"] = rng.randrange(3)
                buffers.append(row)
            inst = ap.parse_instance({
                "name": str(case), "buffers": buffers,
                "pools": [{"id": "a", "capacity": 4, "reserved": [[2, 3]] if case % 2 else []},
                          {"id": "b", "capacity": 3}],
                "conflicts": [list(pair) for pair in combinations("xyz", 2) if rng.randrange(3) == 0],
            })
            limits = {"a": rng.randint(3, 4), "b": rng.randint(1, 3)}
            # At most seven choices per buffer in the original Cartesian model.
            proof = ap.certify_placement(inst, None, pool_limits=limits, work_budget=7**3)
            rows, work = propose(inst, 1000, limits)
            self.assertLessEqual(work, 1000)
            if rows is None:
                self.assertEqual(proof["status"], "checked infeasible")
            else:
                fits += 1
                self.assertIn("counterexample", proof)
                self.assertTrue(all(h <= limits[p] for p, h in ap.pool_heights(inst, rows).items()))
        self.assertGreater(fits, 0)
        self.assertLess(fits, 120)

    def test_displaced_pinned_view_protects_only_its_live_bytes(self):
        inst = ap.parse_instance({
            "name": "view",
            "pools": [{"id": "a", "capacity": 10, "reserved": [[4, 6]]}, {"id": "b", "capacity": 5}],
            "buffers": [
                {"id": "v", "size": 2, "alias_of": "r", "alias_offset": 1, "allowed_pools": ["a"],
                 "intervals": [[1, 3]], "alignment": 2, "fixed_offset": 2},
                {"id": "r", "size": 3, "allowed_pools": ["a", "b"], "intervals": [[0, 1]]},
                {"id": "x", "size": 1, "allowed_pools": ["a"], "fixed_offset": 1, "intervals": [[1, 2]]},
                {"id": "y", "size": 1, "allowed_pools": ["a", "b"], "fixed_offset": 2},
                {"id": "z", "size": 4, "allowed_pools": ["a"], "intervals": [[0, 3]], "alignment": 2},
                {"id": "empty", "size": 0, "allowed_pools": ["a"], "fixed_offset": 10},
            ],
            "conflicts": [["v", "y"]],
        })
        rows, work = propose(inst, 1)
        self.assertEqual(work, 1)
        self.assertFalse(ap.check_placement(inst, rows))
        self.assertEqual([(r["pool"], r["offset"]) for r in rows],
                         [("a", 2), ("a", 1), ("a", 1), ("b", 2), ("a", 6), ("a", 10)])
        self.assertIsNone(propose(inst, limits={"a": 9, "b": 5})[0])
        self.assertEqual(propose(inst, limits={"a": 5, "b": 5}), (None, 0))

    def test_frozen_feasible_misses_and_cutoffs(self):
        # Trial IDs frozen before adding finite-domain search. No witness is passed.
        for family, index, trial in (("tiles", 2, 1), ("tiles", 3, 1), ("relay", 2, 0)):
            inst = stress.generate(family, 1, index, trial).instance
            self.assertEqual(propose(inst, 0), (None, 0))
            self.assertEqual(propose(inst, 1), (None, 1))
            with patch.object(_finite, "_MAX_SUPPORTS", 0):
                self.assertEqual(propose(inst), (None, 1))
            with patch.object(_finite, "_MAX_RANGES", 0):
                self.assertEqual(propose(inst), (None, 0))
            rows, work = propose(inst, 120)
            self.assertEqual((rows, work), propose(inst, 120))
            self.assertLessEqual(work, 120)
            self.assertFalse(ap.check_placement(inst, rows))
            result = ap.solve(inst, auto=True, work_budget=500, replay_budget=0)
            self.assertLessEqual(result["evidence"]["search_work"], 500)
            self.assertEqual(ap.verify_evidence(inst, result, work_budget=0)["status"], "checked feasible")

    def test_restarts_recover_difficult_seeds_without_the_hidden_witness(self):
        for family, index, trial in (("tiles", 8, 1), ("relay", 3, 0), ("relay", 5, 0)):
            inst = stress.generate(family, 91, index, trial).instance
            rows, work = propose(inst, 240)
            self.assertTrue(1 <= work <= 240)
            self.assertFalse(ap.check_placement(inst, rows))
            for cutoff in (32, 49, 50, 97, 98):
                candidate, used = propose(inst, cutoff)
                self.assertLessEqual(used, cutoff)
                if candidate is not None:
                    self.assertFalse(ap.check_placement(inst, candidate))

    def test_huge_addresses_skip_wide_domains_and_keep_sparse_ones(self):
        limit = 2**63 - 1
        raw = {"name": "huge", "pools": [{"id": "p", "capacity": limit}],
               "buffers": [{"id": "x", "size": 1, "allowed_pools": ["p"]},
                           {"id": "z", "size": 0, "allowed_pools": ["p"]}]}
        self.assertEqual(propose(ap.parse_instance(raw)), (None, 0))
        raw["pools"][0]["reserved"] = [[1, limit - 1]]
        inst = ap.parse_instance(raw)
        rows, work = propose(inst)
        self.assertFalse(ap.check_placement(inst, rows))
        self.assertEqual(rows[0]["offset"], 0)
        self.assertGreater(work, 0)


if __name__ == "__main__":
    unittest.main()
