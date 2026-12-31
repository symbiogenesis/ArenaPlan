# SPDX-License-Identifier: Apache-2.0
"""Checks for sparse pressure orders and dense time sweeps."""

import random
import unittest
from dataclasses import replace
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _large_intervals as large
from arenaplan import _search
from tests.test_interval_greedy import _case


def _uneven(copies=160):
    return _case([(start + 16 * i, end + 16 * i, size, 1) for i in range(copies)
                  for start, end, size in ((3, 9, 5), (5, 11, 8), (7, 13, 2), (1, 4, 9))])


class LargeIntervals(unittest.TestCase):
    def test_uneven_load_tight_fit_and_replay(self):
        instance = _uneven()
        self.assertIsNone(_search._interval_greedy(instance, 15))
        with patch.object(_search, "_degrees", side_effect=AssertionError("unexpected general graph")):
            result = ap.solve(instance, auto=True, mode="limited", pool_limits={"p": 15},
                              work_budget=1500, certify=True, replay_budget=0)
        self.assertEqual(result["evidence"]["selected_candidate"], "large-intervals")
        self.assertLessEqual(result["evidence"]["search_work"], 1500)
        receipt = ap.verify_evidence(instance, result, work_budget=0)
        self.assertEqual(receipt["status"], "checked optimal")
        self.assertEqual(receipt["pool_heights"], {"p": 15})

    def test_mixed_alignments_and_large_byte_units(self):
        for unit in (1, 3, 1 << 50):
            jobs = [(i, i + 1, unit * size, unit * align) for i in range(1025)
                    for size, align in ((3, 1), (2, 4))]
            instance = _case(jobs)
            limit = 5 * unit
            with patch.object(large, "_neighbors", side_effect=AssertionError("unexpected host graph")):
                self.assertIsNone(_search.greedy(instance, {"p": limit}))
            result = ap.solve(instance, auto=True, mode="limited", pool_limits={"p": limit},
                              work_budget=1 + len(jobs))
            self.assertEqual(result["evidence"]["selected_candidate"], "large-intervals")
            self.assertEqual(ap.pool_heights(instance, result["placement"]), {"p": limit})

    def test_dense_common_tick_bypasses_graph(self):
        jobs = [(0, 1, size, align) for _ in range(500) for size, align in ((3, 1), (2, 4))]
        instance = _case(jobs)
        self.assertIsNone(large._neighbors(jobs))
        with patch.object(large, "_sweep", side_effect=AssertionError("unexpected host sweep")):
            control = _search.greedy(instance, {"p": 4000})
        candidate, work = large.propose(instance, 2500, 3200, len(jobs))
        self.assertEqual(work, len(jobs))
        self.assertFalse(ap.check_placement(instance, candidate))
        self.assertLessEqual(ap.pool_heights(instance, candidate)["p"], 3200)
        self.assertGreater(ap.pool_heights(instance, control)["p"], 3200)
        with patch.object(_search, "_degrees", side_effect=AssertionError("unexpected general graph")):
            result = ap.solve(instance, auto=True)
        self.assertEqual(result["evidence"]["selected_candidate"], "large-intervals")
        self.assertEqual(result["evidence"]["pool_heights"], {"p": 2998})
        self.assertFalse(result["evidence"]["search_complete"])

    def test_sweep_reuses_released_bytes_in_both_directions(self):
        # Free both neighbors of the middle job, then recover the entire span.
        jobs = [(0, 1, 10, 1), (1, 2, 3, 1), (1, 3, 3, 1), (1, 2, 4, 1), (3, 4, 10, 1)]
        instance = _case(jobs)
        for reverse in (True, False):
            offsets, work = large._sweep(jobs, 10, reverse)
            self.assertEqual(work, len(jobs))
            self.assertEqual((offsets[0], offsets[-1]), (0, 0))
            self.assertFalse(ap.check_placement(instance, large._rows(instance, offsets)))

    def test_dense_gap_shifts_match_independent_sweep_at_both_index_widths(self):
        # The first 633 rows share a tick. Mixed alignment leaves holes at
        # both ends of the free list. Later rows split and merge those holes.
        rng = random.Random(182)  # noqa: S311 - fixed regression inputs
        for count in (633, 16384, 16385):
            jobs = []
            for i in range(count):
                start = i // 633
                jobs.append((start, start + rng.randint(1, 4), rng.randint(1, 1024),
                             rng.choice((1, 2, 3, 4, 8, 13, 16, 256))))
            model = _case(jobs)
            limit = sum(size + align - 1 for _, _, size, align in jobs)
            expected, _ = large._sweep(jobs, limit, False)
            self.assertIsNotNone(expected)
            self.assertEqual(_search.greedy(model, {"p": limit}), large._rows(model, expected))

    def test_neighbor_sweep_matches_half_open_intersections(self):
        jobs = [(0, 2, 4, 1), (2, 3, 2, 1), (1, 5, 3, 1), (2, 4, 1, 1), (4, 5, 8, 1)]
        graph, pressure, edges = large._neighbors(jobs)
        self.assertEqual(edges, 5)
        self.assertEqual(pressure, [7, 6, 11, 6, 11])
        for i, (start, end, _, _) in enumerate(jobs):
            self.assertEqual(sorted(graph[i]), [j for j, (s, e, _, _) in enumerate(jobs)
                                                if i != j and start < e and s < end])

    def test_random_sparse_first_fit_and_both_sweeps(self):
        rng = random.Random(923)  # noqa: S311 - deterministic differential test
        for _ in range(10):
            jobs = []
            for _ in range(270):
                start = rng.randrange(300)
                jobs.append((start, start + rng.randint(1, 30), rng.randint(1, 42), rng.randint(1, 14)))
            instance = _case(jobs)
            # Compare native first fit with an independent graph pass, including
            # a batch above the 512-row cutoff and disjoint lifetime copies.
            doubled = jobs + [(a + 400, b + 400, n, s) for a, b, n, s in jobs]
            for batch in (jobs, doubled):
                model = _case(batch)
                adjacent, _, _ = large._neighbors(batch)
                order = sorted(range(len(batch)), key=lambda i: -batch[i][2])
                for cap in (320, 2000):
                    offsets, _ = large._fill(batch, order, adjacent, cap, False)
                    self.assertEqual(large._rows(model, offsets), _search.greedy(model, {"p": cap}))
            for reverse in (False, True):
                offsets, _ = large._sweep(jobs, 2000, reverse)
                self.assertLessEqual(ap.pool_heights(instance, large._rows(instance, offsets))["p"], 2000)
            target = _search._load(instance.buffers, set())
            candidate, work = large.propose(instance, target, 2000, 10_000)
            self.assertLessEqual(work, 9 * len(jobs))
            self.assertGreaterEqual(ap.pool_heights(instance, candidate)["p"], target)

    def test_scope_budget_and_determinism(self):
        instance = _uneven()
        n = len(instance.buffers)
        pool, = instance.pools
        head, *rest = instance.buffers
        for modified in (replace(head, size=0), replace(head, fixed_offset=0), replace(head, alias_of="1"),
                         replace(head, intervals=()), replace(head, intervals=((0, 1), (2, 4)))):
            self.assertEqual(large.propose(replace(instance, buffers=(modified, *rest)), 15, 20, n), (None, 0))
        for model in (_uneven(64), replace(instance, conflicts=(("0", "1"),)),
                      replace(instance, pools=(replace(pool, reserved=((0, 1),)),)),
                      replace(instance, pools=(pool, replace(pool, id="q")))):
            self.assertEqual(large.propose(model, 15, 20, n), (None, 0))
        self.assertEqual(large.propose(instance, 15, 20, n - 1), (None, 0))
        self.assertEqual(large.propose(instance, 15, 14, n), (None, 0))
        first = large.propose(instance, 15, 20, n)
        self.assertEqual(first, large.propose(instance, 15, 20, 2 * n - 1))
        best = large.propose(instance, 15, 20, 2 * n)
        self.assertEqual(best, large.propose(instance, 15, 20, 2 * n))
        self.assertEqual(ap.pool_heights(instance, best[0])["p"], 15)
        self.assertLessEqual(best[1], 2 * n)

    def test_clique_orders_aligned_sizes_before_unaligned(self):
        jobs = [(0, 1, 3, 4), (0, 1, 4, 4), (0, 1, 4, 4)]
        offsets, work = large._clique(jobs, 11)
        self.assertEqual(work, 3)
        self.assertIsNotNone(offsets)
        self.assertEqual(max(o + j[2] for o, j in zip(offsets, jobs, strict=True)), 11)
