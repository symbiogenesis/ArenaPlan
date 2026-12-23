# SPDX-License-Identifier: Apache-2.0
"""Exercise the optional SuperMalloc benchmark with no external package."""

import json
import subprocess
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import arenaplan as ap
from arenaplan import supermalloc
from benchmarks import omnimalloc_run as omni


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

    def test_failed_worker_and_wall_timeout(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 60)):
            self.assertEqual(omni._external(small(), 6, 5), {"status": "timeout"})
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess("worker", 2, b"", b"exit")):
            self.assertEqual(omni._external(small(), 1, 5)["status"], "failed")


class TestCorpus(unittest.TestCase):
    def test_replay_saved_comparison_offline(self):
        report = json.loads(omni.INPUTS.with_name("omnimalloc.json").read_bytes())
        with patch.object(supermalloc, "_native", side_effect=AssertionError("unexpected native call")):
            table = omni.render(report)
        self.assertIn("ArenaPlan fit 36/36 and reached 36/36 checked optima.", table)
        for n in (1, 6):
            self.assertIn(f"SuperMalloc {n}T fit ", table)

    def test_all_generated_cases_reach_the_checked_peak(self):
        for label, inst in omni.inputs().items():
            if len(label) == 1:  # A–K have their own scorecard regression.
                continue
            with self.subTest(label=label):
                result = ap.solve(inst, auto=True, certify=True, replay_budget=0)
                self.assertEqual(ap.verify_evidence(inst, result, work_budget=0)["status"], "checked optimal")
                self.assertEqual(ap.pool_heights(inst, result["placement"]), {"arena": omni.challenge.CAPACITY})

    def test_all_pinned_inputs_and_checked_constructions(self):
        corpus = omni.inputs()
        self.assertEqual(len(corpus), 36)
        self.assertEqual(len(corpus["pinwheel-513-44"].buffers), 513)
        self.assertEqual(len(corpus["tiling-512-42"].buffers), 512)
        self.assertEqual(len(corpus["J"].buffers), 409)
        self.assertTrue(all(b.fixed_offset is None for i in corpus.values() for b in i.buffers))
        with patch.object(omni, "INPUTS_SHA256", "corrupt"), self.assertRaisesRegex(ValueError, "digest"):
            omni.inputs("holdout")
        with self.assertRaisesRegex(ValueError, "construction"):
            omni._generated("wrong capacity", [[0, 1, 1, 0]])

    def test_measure_replay_and_reject_inconsistent_records(self):
        self.enterContext(patch.object(omni, "inputs", return_value={"small": small()}))
        identity = {"version": omni.VERSION, "allocator_sha256": omni.SUPER_SHA256}
        trials = [{"planning_ns": 1, "offsets": offsets, "omnimalloc": identity}
                  for offsets in ([0, 0, 4], [0, 4, 8])]
        with patch.object(omni, "_require_version"), patch.object(omni, "_external", side_effect=trials):
            report = json.loads(json.dumps(omni.measure(threads=(1, 6))))
        table = omni.render(report)
        self.assertIn("SuperMalloc 1T | 8 | optimal", table)
        self.assertIn("SuperMalloc 6T | 12 | over", table)
        self.assertIn("ArenaPlan fit 1/1", table)
        case, = report["cases"]
        run = case["runs"]["SuperMalloc 1T"]
        for changes in [dict(status="over"), dict(offsets=[0, 4]), dict(offsets=[0, 0, 0]),
                        dict(height=8.0), dict(planning_ns=-1), dict(omnimalloc={"version": "1.0.1"}),
                        dict(omnimalloc={"version": omni.VERSION, "allocator_sha256": "changed"})]:
            with self.subTest(changes=changes), patch.dict(run, changes), self.assertRaises(ValueError):
                omni.render(report)
        with patch.dict(case, peak=7), self.assertRaises(ValueError):
            omni.render(report)
        with patch.dict(case["runs"]["ArenaPlan"], search_work=100001), self.assertRaises(ValueError):
            omni.render(report)
        with patch.dict(report["settings"], threads=[1, 1]), self.assertRaises(ValueError):
            omni.render(report)
        with patch.dict(case["runs"], extra={}), self.assertRaises(ValueError):
            omni.render(report)

    def test_no_solver_work_is_not_a_refutation(self):
        with patch.object(omni, "inputs", return_value={"small": small()}):
            report = omni.measure(budget=0)
            self.assertIn("unknown", omni.render(report))
            run = report["cases"][0]["runs"]["ArenaPlan"]
            for edit in [dict(height=8), dict(status="optimal"), dict(status="infeasible")]:
                with patch.dict(run, edit), self.assertRaises(ValueError):
                    omni.render(report)
