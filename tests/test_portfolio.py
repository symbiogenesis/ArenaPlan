# SPDX-License-Identifier: Apache-2.0
"""The automatic portfolio proposes complete layouts under the original ceilings."""

import random
import unittest
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _portfolio, _reorder, _search
from benchmarks.portfolio import mixed_case


def _case(specs, cap=16):
    return ap.parse_instance({
        "name": "gap orders", "pools": [{"id": p, "capacity": cap} for p in "ab"],
        "buffers": [{"id": str(i), "size": size, "alignment": alignment,
                     "intervals": [[start, end]], "allowed_pools": list(pools)}
                    for i, (size, alignment, start, end, pools) in enumerate(specs)],
    })


class TestPortfolio(unittest.TestCase):
    def test_dispatch_is_automatic_when_search_is_requested(self):
        instance = mixed_case(random.Random(1), 0)  # noqa: S311 - deterministic comparison
        result = ap.solve(instance, work_budget=1000)
        self.assertEqual(result, ap.solve(instance, work_budget=1000, auto=True))
        baseline = _search.greedy(instance, {"A": 10000, "B": 10000})
        self.assertEqual(ap.plan(instance, baseline)["placement"], baseline)
        self.assertEqual(ap.plan(instance, baseline, work_budget=64),
                         ap.plan(instance, baseline, work_budget=64, auto=True))
        exact = ap.solve(instance, auto=False, work_budget=1000)
        self.assertNotIn("strategies", exact["evidence"]["candidates"][-1])

    def test_alignment_and_pool_orders_leave_room_for_rank_repair(self):
        instance = mixed_case(random.Random(1), 0)  # noqa: S311 - deterministic comparison
        result = ap.solve(instance, auto=True, work_budget=1000)
        record = result["evidence"]["candidates"][-1]
        costs = {row["candidate"]: sum(row["pool_heights"].values()) for row in record["strategies"]
                 if row["status"] == "checked feasible"}
        self.assertTrue({"weighted-pressure", "weighted-alignment", "pool-assignment"} <= costs.keys())
        self.assertEqual(costs["rank-repair"], 476)
        self.assertLess(costs["rank-repair"], min(v for k, v in costs.items() if k != "rank-repair"))
        self.assertLessEqual(record["lower_bound"], costs["rank-repair"])
        self.assertLessEqual(sum(row["work"] for row in record["strategies"]), record["work"])
        self.assertEqual(ap.verify_evidence(instance, result)["status"], "checked feasible")

    def test_rank_repair_keeps_checked_seed_cost_and_domain_limits(self):
        rng = random.Random(97)  # noqa: S311 - deterministic differential inputs
        for i in range(24):
            instance = mixed_case(rng, i)
            pools = {p.id: p for p in instance.pools}
            rows = _search.greedy(instance, {p.id: p.capacity for p in instance.pools})
            limits = ap.pool_heights(instance, rows)
            families = _search._families(instance, pools, limits)
            seed = {r["id"]: (r["pool"], r["offset"]) for r in rows}
            for budget in (1, 11, 163):
                layout, work = _reorder.improve(families, set(), limits, seed, 0, budget, None)
                self.assertTrue(1 <= work <= budget)
                heights = ap.pool_heights(instance, _search._placement(instance, layout))
                self.assertTrue(all(h <= limits[p] for p, h in heights.items()))

    def test_cached_offsets_match_displaced_and_pinned_families(self):
        from benchmarks.stress import generate

        for kind in ("relay", "tiles"):
            instance = generate(kind, 128, 0).instance
            pools = {p.id: p for p in instance.pools}
            families = _search._families(instance, pools, {k: p.capacity for k, p in pools.items()})
            edges = set(instance.conflicts)
            degree = _search._degrees(families, edges)
            args = (instance, families, pools, edges, degree, None, 0, 64, None)
            actual = list(_portfolio.propose(*args))

            def uncached(*args, **kwargs):
                kwargs.pop("obstacles", None)
                return _search._fill(*args, **kwargs)

            with patch.object(_portfolio, "_fill", uncached):
                self.assertEqual(actual, list(_portfolio.propose(*args)))

    def test_winning_orders_and_blocker_repair(self):
        for winner, cap, expected, specs in [
            ("greedy-pressure", 16, 7, [(2, 4, 2, 5, "b"), (2, 1, 2, 5, "ab"), (3, 2, 3, 6, "b")]),
            ("greedy-conflicts", 13, 9, [(3, 2, 1, 3, "b"), (5, 1, 0, 1, "b"),
                                         (2, 2, 0, 2, "ab"), (5, 4, 2, 5, "b")]),
            ("greedy-last-use", 10, 12, [(7, 2, 2, 6, "a"), (3, 1, 5, 7, "ab"), (2, 2, 5, 8, "a")]),
            ("blocker-repair", 50, 11, [(7, 2, 1, 3, "b"), (8, 4, 4, 7, "ab"), (3, 1, 3, 7, "b")]),
            # All three greedy seeds fail. Promoting the failed root recovers a fit.
            ("blocker-repair", 10, 11, [(5, 4, 2, 6, "b"), (2, 4, 4, 5, "ab"), (4, 4, 2, 5, "b")]),
        ]:
            with self.subTest(winner=winner, cap=cap):
                inst = _case(specs, cap)
                result = ap.solve(inst, auto=True, work_budget=40)
                e = result["evidence"]
                self.assertEqual(e["selected_candidate"], winner)
                self.assertEqual(sum(ap.pool_heights(inst, result["placement"]).values()), expected)
                self.assertEqual(result, ap.solve(inst, auto=True, work_budget=40))
                stages = e["candidates"][-1]["strategies"]
                self.assertLessEqual(1 + sum(s["work"] for s in stages), e["search_work"])
                self.assertEqual(ap.verify_evidence(inst, result)["status"], "checked feasible")

    def test_indirect_blocker_through_a_displaced_view(self):
        # The last buffer has no conflict with x. Its blocker y is itself
        # held up by the live view of x, including at its third use.
        inst = ap.parse_instance({
            "name": "indirect", "pools": [{"id": "p", "capacity": 19, "reserved": [[0, 1]]}],
            "buffers": [{"id": "x", "size": 6, "allowed_pools": ["p"], "fixed_offset": 1},
                        {"id": "v", "size": 4, "alias_of": "x", "alias_offset": 2, "alignment": 3,
                         "allowed_pools": ["p"], "intervals": [[0, 1], [3, 5], [2**50, 2**50+1]]},
                        {"id": "y", "size": 4, "allowed_pools": ["p"], "intervals": [[2**50, 2**50+1]]},
                        {"id": "z", "size": 3, "allowed_pools": ["p"]}],
            "conflicts": [["y", "z"]],
        })
        families = _search._families(inst, {"p": inst.pools[0]}, {"p": 19})
        placed = {"x": ("p", 1), "y": ("p", 7), "z": ("p", 11)}
        self.assertEqual(_portfolio._chain("z", placed, families, set(inst.conflicts)), ["z", "y", "x"])
        baseline = _search._placement(inst, placed)
        for budget in (0, 1, 4, 5, 12, 100):
            result = ap.plan(inst, baseline, auto=True, work_budget=budget)
            self.assertLessEqual(result["evidence"]["search_work"], budget)
            self.assertLessEqual(ap.pool_heights(inst, result["placement"])["p"], 14)
            self.assertEqual(ap.verify_evidence(inst, result)["status"], "checked feasible")

    def test_invalid_or_tied_regressing_proposal_cannot_displace_baseline(self):
        inst = _case([(2, 1, 0, 2, "ab"), (2, 1, 0, 2, "ab")])
        rows = [{"id": "0", "pool": "b", "offset": 0}, {"id": "1", "pool": "b", "offset": 4}]
        grown = [dict(r, pool="a") for r in rows]
        with (patch.object(_search, "greedy", return_value=None),
              patch.object(_portfolio, "propose", return_value=[("bad", [], 1), ("tie", grown, 1)])):
            for allow in (False, True):
                result = ap.plan(inst, rows, auto=True, work_budget=5, allow_pool_regression=allow)
                stages = result["evidence"]["candidates"][-1]["strategies"]
                self.assertEqual([s["status"] for s in stages], ["rejected", "rejected"])
                self.assertEqual(ap.verify_evidence(inst, result)["status"], "checked feasible")

    def test_automatic_search_matches_finite_oracle_at_sufficient_budget(self):
        rng = random.Random(605)  # noqa: S311 - reproducible finite cases
        for _ in range(40):
            inst = _case([(rng.randint(1, 3), rng.randint(1, 3), rng.randrange(2),
                           rng.randint(2, 3), rng.choice(("a", "b", "ab"))) for _ in range(3)], 4)
            limits = {"a": rng.randrange(5), "b": rng.randrange(5)}
            feasible = [sum(ap.pool_heights(inst, rows).values()) for rows in ap.core._domains(inst, limits)
                        if not ap.check_placement(inst, rows)]
            result = ap.solve(inst, mode="limited", pool_limits=limits, auto=True,
                              work_budget=500, certify=True, replay_budget=500)
            expected = "checked optimal" if feasible else "checked infeasible"
            self.assertEqual(ap.verify_evidence(inst, result)["status"], expected)
            if feasible:
                self.assertEqual(sum(result["evidence"]["pool_heights"].values()), min(feasible))
