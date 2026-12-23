# SPDX-License-Identifier: Apache-2.0
"""Exercise the optional SuperMalloc benchmark with no external package."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import arenaplan as ap
from arenaplan import supermalloc


def small():
    return ap.parse_instance({
        "name": "small", "pools": [{"id": "arena", "capacity": 8}],
        "buffers": [{"id": str(i), "intervals": [[start, end]], "size": size,
                     "alignment": 2, "allowed_pools": ["arena"]}
                    for i, (start, end, size) in enumerate([(3, 5, 8), (5, 7, 4), (6, 7, 4)])],
    })


class TestAdapter(unittest.TestCase):
    def allocator(self, addresses):
        # Deliberately return allocations out of input order.
        result = [SimpleNamespace(id=str(i), offset=n) for i, n in reversed(list(enumerate(addresses)))]
        solver = Mock()
        solver.return_value.allocate.return_value = result
        self.enterContext(patch.object(supermalloc, "_native", return_value=(SimpleNamespace, solver, {})))
        return solver

    def test_half_open_shared_units_and_byte_addresses(self):
        solver = self.allocator([0, 0, 2])
        rows = supermalloc.candidate(small(), threads=6, seconds=3)
        solver.assert_called_once_with(num_threads=6, timeout=3)
        objects, = solver.return_value.allocate.call_args.args
        self.assertEqual([(a.start, a.end, a.size) for a in objects], [(3, 5, 4), (5, 7, 2), (6, 7, 2)])
        self.assertEqual({r["id"]: r["offset"] for r in rows}, {"0": 0, "1": 0, "2": 4})

    def test_reject_dropped_overlap_overflow_and_bad_numbers(self):
        for addresses in [[0, 0], [0, 0, 0], [0, 0, 3], [0, 0, True], [0, 0, 2.0]]:
            with self.subTest(addresses=addresses), self.assertRaises(ValueError):
                self.allocator(addresses)
                supermalloc.candidate(small())

    def test_explicit_producer_with_zero_search_work(self):
        inst = small()
        self.allocator([0, 0, 2])
        proposals = [lambda _: [], supermalloc.candidate]
        result = ap.solve(inst, candidates=proposals, work_budget=0, certify=True, replay_budget=0)
        self.assertEqual(result["evidence"]["selected_candidate"], "1")
        self.assertEqual(result["evidence"]["search_work"], 0)
        self.assertEqual(ap.verify_evidence(inst, result, work_budget=0)["status"], "checked optimal")
        limited = ap.solve(inst, candidates=proposals, mode="limited", pool_limits={"arena": 7}, work_budget=0)
        self.assertIsNone(limited["placement"])
        self.assertEqual(limited["evidence"]["status"], "unknown")
        with patch.object(supermalloc, "_native", side_effect=AssertionError("unexpected import")):
            for threads, seconds in [(True, 1), (1, False), (0, 5), (257, 1), (1, 3601)]:
                with self.assertRaises(ValueError):
                    supermalloc.candidate(inst, threads=threads, seconds=seconds)

    def test_constraints_are_never_dropped(self):
        i = small()
        first, *others = i.buffers
        for edit in [dict(size=7), dict(size=0), dict(fixed_offset=0), dict(intervals=()),
                     dict(intervals=((3, 5), (6, 7)))]:
            with self.subTest(edit=edit), self.assertRaises(ap.UnsupportedError):
                supermalloc.candidate(replace(i, buffers=(replace(first, **edit), *others)))
        for edit in [dict(conflicts=(("0", "1"),)), dict(pools=(ap.Pool("arena", 8, ((0, 1),)),)),
                     dict(pools=(*i.pools, ap.Pool("b", 10))),
                     dict(buffers=(first, replace(others[0], alias_of="0"), others[1]))]:
            with self.subTest(edit=edit), self.assertRaises(ap.UnsupportedError):
                supermalloc.candidate(replace(i, **edit))
        with patch.object(supermalloc, "version", return_value="0.9.0"), self.assertRaises(ap.UnsupportedError):
            supermalloc.candidate(i)
