# SPDX-License-Identifier: Apache-2.0
"""Compare interval first fit with the general family and gap algorithm."""

import random
import unittest
from dataclasses import replace
from unittest.mock import patch

from arenaplan import _holdfast, _search, check_placement, parse_instance, plan, solve


def _case(specs):
    return parse_instance({
        "name": "first fit", "pools": [{"id": "p", "capacity": 1 << 62}],
        "buffers": [{"id": str(i), "size": size, "alignment": step, "intervals": [[start, end]],
                     "allowed_pools": ["p"], "fixed_pool": "p" if i % 2 else None}
                    for i, (start, end, size, step) in enumerate(specs)],
    })


class TestIntervalGreedy(unittest.TestCase):
    def test_one_native_frame_respects_the_budget_and_limit(self):
        instance = _case([(0, 1, 3, 1), (0, 1, 2, 1)])
        with patch.object(_holdfast, "place", wraps=_holdfast.place) as call:
            solve(instance, work_budget=0)
            call.assert_not_called()
            result = solve(instance, mode="limited", pool_limits={"p": 5}, work_budget=1)
            call.assert_called_once_with(instance.buffers, 5)
        self.assertEqual(result["evidence"]["search_work"], 1)
        self.assertEqual(result["evidence"]["selected_candidate"], "greedy")

    def test_refused_native_output_retains_the_baseline(self):
        instance = _case([(0, 1, 3, 1), (0, 1, 2, 1)])
        baseline = [{"id": "0", "pool": "p", "offset": 0}, {"id": "1", "pool": "p", "offset": 4}]
        for offsets in (None, (0, 0), (0,), (0, 1 << 63)):
            with patch.object(_holdfast, "place", return_value=offsets):
                result = plan(instance, baseline, work_budget=1)
                self.assertEqual(result["placement"], baseline)
                self.assertEqual(result["evidence"]["rejected"][0]["candidate"], "greedy")

    def test_native_frame_boundaries(self):
        row = _case([(0, 1, 1, 1)]).buffers[0]
        self.assertEqual(_holdfast.place((), 0), ())
        for n in (512, 513, 640, 16384, 16385):
            self.assertEqual(_holdfast.place((row,) * n, n), tuple(range(n)))
            self.assertIsNone(_holdfast.place((row,) * n, n - 1))
        for invalid in (replace(row, intervals=()), replace(row, intervals=((0,),)),
                        replace(row, size=0), replace(row, alignment=0), replace(row, size=1 << 63)):
            with self.assertRaises(ValueError):
                _holdfast.place((invalid,), 10)
        for value in (-1, 1 << 64):
            with self.assertRaises((ValueError, OverflowError)):
                _holdfast.place((replace(row, size=value),), 10)
        maximum = (1 << 63) - 1
        # Rounding the second base up to a multiple of maximum-1 overflows
        # the signed range. Adding its size overflows u64 as well.
        self.assertIsNone(_holdfast.place((replace(row, size=maximum),
                                          replace(row, size=5, alignment=maximum - 1)), maximum))

    def test_deferred_domains_match_general_search_across_cutoffs(self):
        rng = random.Random(951)  # noqa: S311 - deterministic test cases
        for _ in range(35):
            specs = []
            for _ in range(rng.randint(1, 6)):
                start = rng.randrange(5)
                specs.append((start, start + rng.randint(1, 4), rng.randint(1, 5), rng.randint(1, 4)))
            instance = _case(specs)
            for budget in (1, 2, 12, 64):
                options = dict(auto=True, mode="limited", pool_limits={"p": rng.randrange(20)},
                               work_budget=budget, replay_budget=0)
                with patch.object(_search, "_simple_intervals", return_value=False):
                    expected = solve(instance, **options)
                self.assertEqual(solve(instance, **options), expected)

    def test_nested_blockers_and_stable_size_ties(self):
        # The last request sees [0,10), [0,6) and [6,9). Even though the
        # latter two can reuse the first one's bytes, the last cannot.
        for unit in (1, 1 << 58):
            inst = _case([(0, 1, 10 * unit, 1), (1, 2, 6 * unit, 1),
                          (1, 2, 3 * unit, 1), (0, 2, 3 * unit, 3 * unit)])
            with patch.object(_search, "_families", side_effect=AssertionError):
                proposal = _search.greedy(inst, {"p": 15 * unit})
                self.assertEqual([r["offset"] for r in proposal], [0, 0, 6 * unit, 12 * unit])
                self.assertIsNone(_search.greedy(inst, {"p": 15 * unit - 1}))
            self.assertFalse(check_placement(inst, proposal))

    def test_differential_against_general_first_fit(self):
        rng = random.Random(7248)  # noqa: S311 - deterministic test data
        for _ in range(100):
            specs = []
            for _ in range(rng.randrange(25)):
                start = rng.randrange(12)
                specs.append((start, start + rng.randint(1, 6), rng.randint(1, 8), rng.randint(1, 8)))
            inst = _case(specs)
            for limit in (rng.randrange(32), 1 << 62):
                limits = {"p": limit}
                proposal = _search.greedy(inst, limits)
                with patch.object(_search, "_simple_intervals", return_value=False):
                    self.assertEqual(proposal, _search.greedy(inst, limits))
                if proposal is not None:
                    self.assertFalse(check_placement(inst, proposal))

    def test_unsupported_constraints_use_general_first_fit(self):
        inst = _case([(0, 1, 10, 1), (1, 2, 6, 1)])
        a, b = inst.buffers
        pool, = inst.pools
        alternatives = [
            replace(inst, pools=(pool, replace(pool, id="q"))),
            replace(inst, pools=(replace(pool, reserved=((0, 1),)),)),
            replace(inst, conflicts=((a.id, b.id),)),
            *(replace(inst, buffers=(a, modified)) for modified in (
                replace(b, size=0), replace(b, fixed_offset=2), replace(b, alias_of=a.id),
                replace(b, intervals=()), replace(b, intervals=((1, 2), (3, 4))),
            )),
        ]
        with patch.object(_search, "_interval_greedy", side_effect=AssertionError):
            for case in alternatives:
                limits = {p.id: p.capacity for p in case.pools}
                self.assertFalse(check_placement(case, _search.greedy(case, limits)))
