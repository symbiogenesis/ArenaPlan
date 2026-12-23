# SPDX-License-Identifier: Apache-2.0
"""Independent lower bounds and compatibility with saved Cartesian proofs."""

import itertools
import json
import random
import unittest
from copy import deepcopy
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _clique, _search
from benchmarks import compare


def _buffer(name, size, intervals=(), pools=("a",), **extra):
    return {"id": name, "size": size, "intervals": intervals, "allowed_pools": pools, **extra}


def _instance(buffers, conflicts=(), pools=None):
    return ap.parse_instance({"name": "demand", "buffers": buffers, "conflicts": conflicts,
                              "pools": pools or [{"id": "a", "capacity": 8}]})


def _placement(**rows):
    return [{"id": name, "pool": pool, "offset": offset} for name, (pool, offset) in rows.items()]


class TestDemand(unittest.TestCase):
    def witnesses(self, instance, placement):
        with patch("arenaplan.core._domains", side_effect=AssertionError("unexpected enumeration")):
            receipt = ap.certify_placement(instance, placement, work_budget=0)
            self.assertEqual(receipt["status"], "checked optimal")
            self.assertEqual(receipt["replay_work"], 0)
            self.assertEqual(receipt["certificate"]["method"], "independent-demand-lower-bound")
            saved = json.loads(json.dumps({"placement": placement, "evidence": receipt}))
            self.assertEqual(ap.verify_evidence(instance, saved, work_budget=0), receipt)
        return receipt["certificate"]["witnesses"]

    def test_retained_placements_reach_their_live_peak(self):
        report = json.loads((compare.HERE / "results.json").read_bytes())
        cases = {case["name"]: case for case in report["cases"]}
        for name, raw, _ in compare.corpus():
            with self.subTest(trace=name):
                case = cases[name]
                instance = ap.parse_instance(raw)
                placement = case["runs"]["ArenaPlan"][0]["placement"]
                witness, = self.witnesses(instance, placement)
                self.assertIsNotNone(witness["tick"])
                self.assertEqual(witness["lower_bound"], compare.live_bound(instance))

    def test_pool_peaks_at_different_ticks_and_reserved_union(self):
        instance = _instance([
            _buffer("x", 3, [[0, 1], [3, 6]], ("a", "b"), fixed_pool="a"),
            _buffer("y", 4, [[1, 3]]), _buffer("z", 2, [[3, 4]]),
            _buffer("u", 2, [[7, 9]], ["b"]), _buffer("v", 2, [[8, 9]], ["b"]),
            _buffer("endpoint", 0, [[0, 9]], fixed_offset=8),
        ], pools=[{"id": "a", "capacity": 8, "reserved": [[0, 1], [1, 2], [0, 2]]},
                  {"id": "b", "capacity": 4}])
        placement = _placement(x=("a", 2), y=("a", 2), z=("a", 5), u=("b", 0),
                               v=("b", 2), endpoint=("a", 8))
        self.assertEqual(self.witnesses(instance, placement), [
            {"pool": "a", "tick": 3, "buffers": ["x", "z"], "reserved_bytes": 2, "lower_bound": 7},
            {"pool": "b", "tick": 8, "buffers": ["u", "v"], "reserved_bytes": 0, "lower_bound": 4},
        ])

    def test_demand_claims_against_a_tiny_independent_grid(self):
        # Compare every feasible cost with the true minimum, including
        # movable roots, an explicit edge, time adjacency and a reservation.
        pools = [{"id": "a", "capacity": 3, "reserved": [[1, 2]]}, {"id": "b", "capacity": 3}]
        locations = list(itertools.product(("a", "b"), range(3)))
        for allowed, start, conflicts in itertools.product(
                (("a",), ("a", "b")), (0, 1), ([], [["x", "y"]])):
            instance = _instance([_buffer("x", 1, [[0, 1]], allowed),
                                  _buffer("y", 1, [[start, 2]], ["a", "b"])], conflicts, pools)
            legal = []
            for x, y in itertools.product(locations, repeat=2):
                rows = _placement(x=x, y=y)
                if not ap.check_placement(instance, rows):
                    legal.append((sum(ap.pool_heights(instance, rows).values()), rows))
            optimum = min(cost for cost, _ in legal)
            for cost, rows in legal:
                claim = ap.certify_placement(instance, rows, work_budget=0)
                if claim["status"] == "checked optimal":
                    self.assertEqual(cost, optimum)
                elif cost > optimum:
                    self.assertEqual(claim["status"], "unknown")

    def test_movable_roots_charge_the_sum_only_once(self):
        pools = [{"id": "a", "capacity": 7, "reserved": [[0, 1]]}, {"id": "b", "capacity": 7}]
        buffers = [_buffer(name, 3, [[0, 1]], ["a", "b"]) for name in ("x", "y")]
        placement = _placement(x=("a", 1), y=("b", 0))
        instance = _instance(buffers, pools=pools)
        witness, = self.witnesses(instance, placement)
        self.assertIsNone(witness["pool"])
        self.assertEqual(witness["lower_bound"], 7)
        # Without co-existence both roots could fit at the same address.
        buffers[1]["intervals"] = [[1, 2]]
        instance = _instance(buffers, pools=pools)
        self.assertEqual(ap.certify_placement(instance, placement, work_budget=0)["status"], "unknown")
        self.assertIn("counterexample", ap.certify_placement(instance, placement))

    def test_graph_only_and_mixed_cliques(self):
        buffers = [_buffer("x", 3), _buffer("y", 2), _buffer("z", 1)]
        edges = [["y", "x"], ["x", "z"], ["z", "y"]]
        placement = _placement(x=("a", 0), y=("a", 3), z=("a", 5))
        for mixed in (False, True):
            if mixed:
                edges.pop()
                buffers[1]["intervals"] = buffers[2]["intervals"] = [[0, 1]]
            witness, = self.witnesses(_instance(buffers, edges), placement)
            self.assertEqual(witness, {"pool": "a", "tick": None, "buffers": ["x", "y", "z"],
                                       "reserved_bytes": 0, "lower_bound": 6})
        instance = _instance(buffers, edges[:-1])
        self.assertEqual(ap.certify_placement(instance, placement, work_budget=0)["status"], "unknown")

    def test_live_alias_does_not_charge_the_entire_root(self):
        instance = _instance([_buffer("root", 4), _buffer("view", 2, [[0, 1]], alias_of="root"),
                              _buffer("other", 2, [[0, 1]])], [["view", "other"]])
        loose = _placement(root=("a", 0), view=("a", 0), other=("a", 4))
        tight = _placement(root=("a", 0), view=("a", 0), other=("a", 2))
        self.assertEqual(ap.check_placement(instance, tight), [])
        self.assertEqual(ap.certify_placement(instance, loose, work_budget=0)["status"], "unknown")
        self.assertIn("counterexample", ap.certify_placement(instance, loose))

    def test_heaviest_clique_is_not_the_heaviest_vertex(self):
        buffers = [_buffer(k, n) for k, n in zip("ABCD", (6, 4, 4, 4), strict=True)]
        inst = _instance(buffers, [list(edge) for edge in ("AB", "BC", "BD", "CD")],
                         [{"id": "a", "capacity": 16}])
        placement = _placement(A=("a", 4), B=("a", 0), C=("a", 4), D=("a", 8))
        self.assertEqual(_search._load(list(inst.buffers), set(inst.conflicts)), 12)
        proof = ap.certify_placement(inst, placement, work_budget=0)
        witness, = proof["certificate"]["witnesses"]
        self.assertEqual((witness["buffers"], witness["lower_bound"]), (["B", "C", "D"], 12))
        with patch.object(_clique, "improve", side_effect=AssertionError("rediscovery during replay")):
            saved = {"placement": placement, "evidence": proof}
            self.assertEqual(ap.verify_evidence(inst, saved, work_budget=0), proof)
            for names in (["A", "C", "D"], ["B", "B", "D"], ["B", "unknown", "D"]):
                with patch.dict(witness, buffers=names):
                    self.assertEqual(ap.verify_evidence(inst, saved)["status"], "unknown")
        # Even a corrupt discovery helper cannot produce an unchecked bound.
        with patch.object(_clique, "improve", return_value=["A", "C", "D"]):
            self.assertEqual(_search._load(list(inst.buffers), set(inst.conflicts)), 10)
            self.assertEqual(ap.certify_placement(inst, placement, work_budget=0)["status"], "unknown")

    def test_cliques_against_exhaustive_subsets(self):
        rng = random.Random(101)  # noqa: S311 - deterministic graphs
        for _ in range(75):
            names = list("abcdefg")
            buffers = [_buffer(k, rng.randint(1, 8), [[t, t + 2] for t in rng.sample(range(8), rng.randrange(3))])
                       for k in names]
            edges = [list(e) for e in itertools.combinations(names, 2) if rng.randrange(4) == 0]
            inst = _instance(buffers, edges)
            roots, conflicts = list(inst.buffers), set(inst.conflicts)

            def all_pairs(group):
                for a, b in itertools.combinations(group, 2):
                    if ((a.id, b.id) not in conflicts and
                            not any(max(s, u) < min(t, v) for s, t in a.intervals for u, v in b.intervals)):
                        return False
                return True

            optimum = max(sum(b.size for b in group) for k in range(1, 8)
                          for group in itertools.combinations(roots, k) if all_pairs(group))
            chosen = _clique.improve(roots, conflicts, 0)
            group = [b for b in roots if b.id in chosen]
            self.assertTrue(all_pairs(group))
            self.assertEqual(sum(b.size for b in group), optimum)
            self.assertEqual(_search._load(roots, conflicts), optimum)
            with patch.object(_clique, "_NODES", 1):
                self.assertLessEqual(_search._load(roots, conflicts), optimum)

    def test_demand_overflow_and_strict_limits(self):
        pools = [{"id": "a", "capacity": 6, "reserved": [[1, 2]]}, {"id": "b", "capacity": 5}]
        for allowed, size, limits, expected_pool in [
            (["a"], 2, {"a": 4, "b": 5}, "a"),
            (["a", "b"], 5, {"a": 6, "b": 4}, None),
        ]:
            inst = _instance([_buffer(k, size, [[7, 8]], allowed) for k in "xy"], pools=pools)
            with patch("arenaplan.core._domains", side_effect=AssertionError("unexpected enumeration")):
                plan = ap.solve(inst, mode="limited", pool_limits=limits, auto=True, replay_budget=0)
                self.assertEqual(plan["evidence"]["status"], "checked infeasible")
                proof = plan["evidence"]["certificate"]
                self.assertEqual(proof["method"], "independent-demand-overflow")
                witness, = proof["witnesses"]
                self.assertEqual(witness["pool"], expected_pool)
                self.assertEqual(ap.verify_evidence(inst, plan, work_budget=0)["status"], "checked infeasible")
                for k, v in (("buffers", ["x"]), ("tick", 8), ("lower_bound", 1), ("reserved_bytes", True)):
                    with patch.dict(witness, {k: v}):
                        self.assertEqual(ap.verify_evidence(inst, plan)["status"], "unknown")
                with patch.dict(plan["evidence"]["objective"], pool_limits={"a": 6, "b": 5}):
                    self.assertEqual(ap.verify_evidence(inst, plan)["status"], "unknown")
        # No overflow at equality. A fixed location can independently force an overrun.
        inst = _instance([_buffer("x", 4), _buffer("y", 4)], [["x", "y"]])
        self.assertEqual(ap.certify_placement(inst, None, work_budget=0)["status"], "unknown")
        fixed = _instance([_buffer("x", 1, fixed_offset=8)])
        nofit = ap.solve(fixed, work_budget=1, replay_budget=0)
        self.assertEqual(ap.verify_evidence(fixed, nofit, work_budget=0)["status"], "checked infeasible")

    def test_old_infeasibility_replay_still_counts_tuples(self):
        inst = _instance([_buffer(name, 1) for name in "xy"], [["x", "y"]], [{"id": "a", "capacity": 1}])
        plan = ap.solve(inst, auto=True, replay_budget=0)
        plan["evidence"]["certificate"] = {"method": "complete-cartesian-replay", "strict_objective_bound": None}
        self.assertEqual(ap.verify_evidence(inst, plan, work_budget=0)["status"], "unknown")
        self.assertEqual(ap.verify_evidence(inst, plan, work_budget=1)["status"], "checked infeasible")

    def test_tampering_and_older_replay_method(self):
        instance = _instance([_buffer("x", 1, [[0, 1]]), _buffer("y", 1, [[0, 1]])])
        placement = _placement(x=("a", 0), y=("a", 1))
        plan = ap.plan(instance, placement, certify=True, replay_budget=0)
        self.assertEqual(ap.verify_evidence(instance, plan, work_budget=0)["status"], "checked optimal")
        for key, wrong in (("pool", None), ("tick", False), ("buffers", ["x", "x"]),
                           ("reserved_bytes", 0.0), ("lower_bound", 3)):
            bad = deepcopy(plan)
            for receipt in (bad["evidence"], bad["evidence"]["certification"]):
                receipt["certificate"]["witnesses"][0][key] = wrong
            self.assertEqual(ap.verify_evidence(instance, bad)["status"], "unknown", key)
        for receipt in (plan["evidence"], plan["evidence"]["certification"]):
            receipt["certificate"] = {"method": "complete-cartesian-replay", "strict_objective_bound": 2}
        plan["evidence"]["certification"]["replay_work"] = 4
        self.assertEqual(ap.verify_evidence(instance, plan, work_budget=3)["status"], "unknown")
        self.assertEqual(ap.verify_evidence(instance, plan, work_budget=4)["status"], "checked optimal")
