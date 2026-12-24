# SPDX-License-Identifier: Apache-2.0
"""Differential and replay tests for forced-pool alignment bounds."""

import itertools
import json
import random
import sys
import unittest
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _packing, _search, core


def case(specs, capacity, reserved=()):
    return ap.parse_instance({
        "name": "alignment", "pools": [{"id": "p", "capacity": capacity, "reserved": reserved}],
        "buffers": [{"id": str(i), "size": size, "alignment": step, "fixed_offset": pin,
                     "intervals": [[0, 1]], "allowed_pools": ["p"]}
                    for i, (size, step, pin) in enumerate(specs)],
    })


class PackingTests(unittest.TestCase):
    def test_compatible_alignments_skip_packing_import(self):
        model = case([(8, 2, None), (4, 4, None)], 16)
        with patch.dict(sys.modules, {"arenaplan._packing": None}):
            result = ap.solve(model, certify=True, replay_budget=0)
            self.assertEqual(result["evidence"]["status"], "checked optimal")
            # Leave a gap so certification must look beyond the live byte sum.
            padded = [{"id": "0", "pool": "p", "offset": 0},
                      {"id": "1", "pool": "p", "offset": 12}]
            self.assertEqual(ap.certify_placement(model, padded, work_budget=0)["status"], "unknown")

    def test_mixed_alignments_pins_and_reservations_still_strengthen_bounds(self):
        for model in (
            case([(2, 2, None), (3, 3, None)], 6),
            case([(2, 1, 1), (2, 1, None)], 5),
            case([(2, 1, None)], 4, [[1, 2]]),
        ):
            pool, = model.pools
            with self.subTest(model=model):
                self.assertEqual(_search._load(model.buffers, set(), pool), pool.capacity)
                result = ap.solve(model, certify=True, replay_budget=0)
                self.assertEqual(ap.verify_evidence(model, result, work_budget=0)["status"], "checked optimal")

    def test_grid_proves_both_outcomes_without_cartesian_replay(self):
        for capacity, status in ((39, "checked optimal"), (38, "checked infeasible")):
            model = case([(3, 4, None)] * 10, capacity)
            result = ap.solve(model, auto=True, certify=True, work_budget=10, replay_budget=0)
            saved = json.loads(json.dumps(result))
            proof = saved["evidence"]["certificate"]
            row, = proof["witnesses"]
            self.assertEqual((row["packing"], row["lower_bound"]), ("grid-v1", 39))
            self.assertEqual(result["evidence"]["search_work"], 1)
            with patch.object(_packing, "discover", side_effect=AssertionError):
                self.assertEqual(ap.verify_evidence(model, saved, work_budget=0)["status"], status)
            for key, value in (("packing", "other"), ("lower_bound", True), ("tick", 1), ("buffers", ["0"])):
                with patch.dict(row, {key: value}):
                    self.assertEqual(ap.verify_evidence(model, saved)["status"], "unknown")

    def test_nonpeak_tick_and_reservation_in_padding(self):
        model = case([(2, 4, None)] * 3 + [(8, 1, None)], 10)
        model = ap.Instance(model.name, model.pools, (*model.buffers[:3],
                            ap.Buffer("3", 8, 1, ((1, 2),), ("p",))))
        result = ap.solve(model, auto=True, certify=True, replay_budget=0)
        self.assertEqual(ap.verify_evidence(model, result, work_budget=0)["status"], "checked optimal")
        self.assertEqual(result["evidence"]["certificate"]["witnesses"][0]["tick"], 0)
        model = case([(2, 4, None)] * 3, 10, [[2, 4]])
        self.assertEqual(_search._load(model.buffers, set(), model.pools[0]), 10)
        self.assertEqual(ap.certify_placement(model, None, work_budget=0)["status"], "unknown")

    def test_mixed_grid_and_conflict_only_graph(self):
        base = case([(1, 3, None), (1, 4, None)], 4)
        model = ap.Instance("graph", base.pools, tuple(ap.Buffer(b.id, 1, b.alignment, (), ("p",))
                            for b in base.buffers), (("0", "1"),))
        result = ap.solve(model, certify=True, replay_budget=0)
        proof = ap.verify_evidence(model, result, work_budget=0)
        self.assertEqual(proof["status"], "checked optimal")
        row, = proof["certificate"]["witnesses"]
        self.assertEqual((row["tick"], row["packing"], row["lower_bound"]), (None, "subset-v1", 4))

    def test_brute_force_mixed_alignment_pins_and_holes(self):
        rng = random.Random(257)  # noqa: S311 - deterministic tiny grids
        for _ in range(150):
            specs = [(rng.randint(1, 3), rng.randint(1, 5), None) for _ in range(rng.randint(1, 4))]
            if rng.randrange(2):
                specs[0] = (1, 1, rng.randrange(5))
            model = case(specs, 8, [[5, 6]] if rng.randrange(2) else [])
            pool, = model.pools
            bounds = [_packing._subset(list(model.buffers), pool),
                      core._aligned_extent(list(model.buffers), pool, "subset-v1")]
            options = [[p] if p is not None else range(0, 9 - size, step) for size, step, p in specs]
            best = 9
            for offsets in itertools.product(*options):
                used = {5} if pool.reserved else set()
                for offset, (size, _, _) in zip(offsets, specs, strict=True):
                    span = range(offset, offset + size)
                    if used.intersection(span):
                        break
                    used.update(span)
                else:
                    best = min(best, max(used) + 1)
            self.assertEqual([min(9, b) for b in bounds], [best, best])
            self.assertLessEqual(min(9, _search._load(model.buffers, set(), pool)), best)
