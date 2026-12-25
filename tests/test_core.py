# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Portable boundary checks, retained baselines and finite certificate replay."""

import hashlib
import itertools
import json
import random
import unittest
from copy import deepcopy
from dataclasses import asdict
from typing import Any
from unittest.mock import patch

from arenaplan import core as memory
from tests import ensure


def _buffer(identifier: str, size: int, **extra: object) -> dict[str, Any]:
    return {"id": identifier, "size": size, "allowed_pools": ["a"],
            "intervals": [[0, 2]], **extra}


def _raw(buffers: list[dict[str, Any]], capacity: int = 12, **extra: object) -> dict[str, Any]:
    return {"name": "portable-test", "pools": [{"id": "a", "capacity": capacity}],
            "buffers": buffers, **extra}


def _placement(*offsets: int, pool: str = "a") -> memory.Placement:
    return [{"id": str(i), "pool": pool, "offset": offset} for i, offset in enumerate(offsets)]


def _refused(raw: object) -> None:
    try:
        memory.parse_instance(raw)
    except memory.PlannerError:
        return
    raise AssertionError(f"bad schema accepted: {raw}")


class TestCore(unittest.TestCase):
    def test_snapshot_canonical_digest_and_mutation_isolation(self):
        class Name(str):
            pass

        raw = _raw([_buffer("0", 2), _buffer("1", 1, fixed_pool="a")],
                   assumptions=["µ"], conflicts=[["1", "0"]])
        instance = memory.parse_instance(raw)
        encoded = json.dumps(asdict(instance), sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        name = Name(instance.name)
        name.state = []
        object.__setattr__(instance, "name", name)
        # Extra Python attributes are outside the model. Mutable fields in
        # hand-built records still need validation, normalization and copying.
        object.__setattr__(instance.buffers[0], "cache", object())
        intervals = [[0, 1], [1, 2]]
        object.__setattr__(instance.buffers[0], "intervals", intervals)
        self.assertEqual(memory.instance_digest(instance), digest)

        def mutate(copy):
            if isinstance(copy.name, Name):
                copy.name.state.append("changed")
            intervals.clear()
            object.__setattr__(copy.pools[0], "capacity", 0)
            object.__setattr__(copy.buffers[0], "size", 0)
            return _placement(0, 0)

        result = memory.solve(instance, auto=True, candidates=[mutate], certify=True)
        self.assertEqual(name.state, [])
        self.assertEqual(result["evidence"]["instance_digest"], digest)
        self.assertEqual(result["evidence"]["rejected"][0]["findings"], ["overlap: 0/1"])
        self.assertEqual(memory.verify_evidence(memory.parse_instance(raw), result)["status"], "checked optimal")
        self.assertNotEqual(memory.instance_digest(instance), digest)
        object.__delattr__(instance.buffers[0], "alignment")
        with self.assertRaises(memory.PlannerError):
            memory.solve(instance)

    def test_retain_only_the_rows_that_passed_the_checker(self):
        class ChangingRows(list):
            def __iter__(self):
                yield from super().__iter__()
                self[1]["offset"] = 0

        instance = memory.parse_instance(_raw([_buffer("0", 2), _buffer("1", 2)]))
        self.assertEqual(memory.pool_heights(instance, ChangingRows(_placement(0, 2))), {"a": 4})
        certified = memory.plan(instance, _placement(0, 2), certify=True)
        certified["placement"] = ChangingRows(_placement(0, 2))
        certified["evidence"]["baseline_placement"] = ChangingRows(_placement(0, 2))
        replay = memory.verify_evidence(instance, certified, work_budget=0)
        self.assertEqual(replay["status"], "checked optimal")
        self.assertEqual(replay["pool_heights"], {"a": 4})
        self.assertEqual(replay["baseline_placement"], _placement(0, 2))
        for result in (memory.plan(instance, ChangingRows(_placement(0, 2))),
                       memory.solve(instance, candidates=[ChangingRows(_placement(0, 2))], work_budget=0)):
            self.assertEqual(result["placement"], _placement(0, 2))
            self.assertEqual(memory.verify_evidence(instance, result)["status"], "checked feasible")

    def test_schema_and_integer_boundaries(self) -> None:
        raw = _raw([_buffer("0", 0)])
        for key, value in (("size", True), ("size", -1), ("size", memory.MAX_INTEGER + 1),
                           ("alignment", 0), ("alignment", 0.5), ("intervals", [[2, 2]]),
                           ("intervals", [[-1, 2]]), ("allowed_pools", []),
                           ("allowed_pools", ["missing"]), ("fixed_pool", "missing"),
                           ("fixed_offset", -1), ("alias_offset", 1), ("gap_window", [0, 3])):
            mutant = deepcopy(raw)
            mutant["buffers"][0][key] = value
            _refused(mutant)
        for mutant in ([], {}, {**raw, "relocation": True}, {**raw, "buffers": raw["buffers"] * 2},
                       {**raw, "conflicts": [["0", "missing"]]},
                       {**raw, "pools": [{"id": "a", "capacity": 2, "reserved": [[0, 3]]}]}):
            _refused(mutant)
        instance = memory.parse_instance(raw)
        raw["buffers"][0]["size"] = 3
        ensure(instance.buffers[0].size == 0, "parser retained a mutable input container")
        huge = memory.parse_instance(_raw([_buffer("0", 0)], memory.MAX_INTEGER))
        result = memory.solve(huge, work_budget=1, certify=True)
        ensure(result["evidence"]["status"] == "checked optimal", "zero size huge domain overflowed")
        huge_positive = memory.parse_instance(_raw([_buffer("0", 1)], memory.MAX_INTEGER))
        ensure(memory.solve(huge_positive, work_budget=1)["placement"] == _placement(0),
               "bounded search materialized a huge address range")

    def test_checker_preserves_every_constraint(self) -> None:
        instance = memory.parse_instance(_raw([
            _buffer("0", 3, alignment=3, intervals=[[0, 2], [4, 6]]),
            _buffer("1", 3, intervals=[[2, 4]], fixed_offset=0),
        ]))
        valid = _placement(0, 0)
        ensure(not memory.check_placement(instance, valid), "half-open gaps must permit sharing")
        ensure(memory.pool_heights(instance, valid) == {"a": 3}, "objective drift")
        for mutant in (valid[:-1], [*valid, valid[0]], {"0": 0}, _placement(1, 0), _placement(12, 0),
                       _placement(0, 3), [*valid, {"id": "unknown", "pool": "a", "offset": 0}]):
            ensure(bool(memory.check_placement(instance, mutant)), f"bad candidate accepted: {mutant}")
        for key, value in (("pool", "other"), ("offset", True), ("offset", -1), ("size", 1)):
            mutant = deepcopy(valid)
            mutant[0][key] = value
            ensure(bool(memory.check_placement(instance, mutant)), f"constraint mutation accepted: {key}")
        conflict = asdict(instance)
        conflict["conflicts"] = [["0", "1"]]
        ensure(bool(memory.check_placement(memory.parse_instance(conflict), valid)),
               "explicit conflicts must augment separated lifetimes")
        reserved = memory.parse_instance(_raw([_buffer("0", 2)],
                                             pools=[{"id": "a", "capacity": 12, "reserved": [[0, 4]]}]))
        ensure(bool(memory.check_placement(reserved, _placement(0))), "reserved region overwritten")
        ensure(memory.pool_heights(reserved, _placement(4)) == {"a": 6}, "reservation omitted")

    def test_checker_and_heights_revalidate_the_instance_on_each_call(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 2)]))
        rows = _placement(0)
        self.assertEqual(memory.pool_heights(instance, rows), {"a": 2})
        object.__setattr__(instance.buffers[0], "size", -1)
        for operation in (memory.check_placement, memory.pool_heights, memory.certify_placement, memory.plan):
            with self.assertRaisesRegex(memory.PlannerError, "size"):
                operation(instance, rows)

    def test_aliases_and_zero_extents(self) -> None:
        instance = memory.parse_instance(_raw([
            _buffer("0", 6), _buffer("1", 3, alias_of="0", alias_offset=3),
            _buffer("2", 0, fixed_offset=12),
        ]))
        ensure(not memory.check_placement(instance, _placement(0, 3, 12)), "direct view rejected")
        ensure(memory.pool_heights(instance, _placement(0, 3, 12)) == {"a": 6}, "zero extent charged")
        ensure(bool(memory.check_placement(instance, _placement(0, 0, 12))), "alias offset dropped")
        bad = asdict(instance)
        bad["buffers"] = list(bad["buffers"])
        bad["buffers"][2]["alias_of"] = "1"
        _refused(bad)
        instance = memory.parse_instance(_raw([
            _buffer("0", 6, intervals=[[0, 1]]),
            _buffer("1", 3, alias_of="0", alias_offset=3, intervals=[[1, 4]]),
            _buffer("2", 3, intervals=[[2, 3]]),
        ]))
        ensure(bool(memory.check_placement(instance, _placement(0, 3, 3))),
               "live view must conflict after root's last use")

    def test_conflict_graph_diagnostics_and_freshness(self) -> None:
        identifiers = ("z", "a", "m", "q")
        raw = _raw([_buffer(identifier, 1, intervals=[]) for identifier in identifiers],
                   conflicts=[["m", "z"], ["z", "a"], ["a", "z"], ["q", "a"]])
        instance = memory.parse_instance(raw)
        placement = [{"id": identifier, "pool": "a", "offset": 0} for identifier in identifiers]
        ensure(memory.check_placement(instance, placement) ==
               ["overlap: z/a", "overlap: z/m", "overlap: a/q"],
               "conflict lookup changed buffer-order diagnostics or missed reversed edges")
        raw["conflicts"] = [["z", "q"]]
        changed = memory.parse_instance(raw)
        ensure(memory.check_placement(changed, placement) == ["overlap: z/q"],
               "a previous graph's conflict lookup survived a new input snapshot")
        ensure(memory.check_placement(instance, placement) ==
               ["overlap: z/a", "overlap: z/m", "overlap: a/q"],
               "another snapshot changed the retained conflict graph")

    def test_baseline_retention_and_componentwise_objective(self) -> None:
        raw = _raw([_buffer("0", 2, allowed_pools=["a", "b"]),
                    _buffer("1", 2, allowed_pools=["a", "b"])],
                   pools=[{"id": "a", "capacity": 10}, {"id": "b", "capacity": 10}])
        instance = memory.parse_instance(raw)
        baseline = [{"id": "0", "pool": "a", "offset": 6},
                    {"id": "1", "pool": "b", "offset": 0}]
        regression = [{"id": "0", "pool": "b", "offset": 2},
                      {"id": "1", "pool": "b", "offset": 0}]
        better = [{"id": "0", "pool": "a", "offset": 0},
                  {"id": "1", "pool": "b", "offset": 0}]

        def broken(copy: memory.Instance) -> memory.Placement:
            object.__setattr__(copy.buffers[0], "size", 0)
            raise RuntimeError("failed optional generator")

        report = memory.plan(instance, baseline, candidates=[regression, [], broken, better], certify=True)
        ensure(report["placement"] == better, "selection lost checked improvement")
        ensure(len(report["evidence"]["rejected"]) == 3, "failed candidates missing")
        ensure(instance.buffers[0].size == 2, "generator mutated retained instance")
        ensure(memory.verify_evidence(instance, report)["status"] == "checked optimal",
               "checked result did not replay")
        called = []

        def observe(_: memory.Instance) -> memory.Placement:
            called.append(True)
            return better

        refused = memory.plan(instance, [], candidates=[observe])
        ensure(refused["placement"] is None and not called, "invalid baseline reached optional work")
        for budget, status in ((0, "checked feasible"), (3, "checked optimal")):
            first = memory.plan(instance, baseline, work_budget=budget, certify=True, replay_budget=0)
            second = memory.plan(instance, baseline, work_budget=budget, certify=True, replay_budget=0)
            ensure(first == second and first["evidence"]["status"] == status,
                   "deterministic budgets changed incumbent or misclassified optimality")
            ensure(first["evidence"]["baseline_pool_heights"] == {"a": 8, "b": 2},
                   "baseline pool metric lost")

    def test_candidate_ranking_retains_checked_coordinates_and_cost(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 2), _buffer("1", 2)]))

        def proposals():
            candidate = _placement(2, 0)
            yield candidate
            candidate[0]["offset"] = 8
            yield _placement(0, 2)[::-1]  # Same cost, earlier in input order.
            yield _placement(0, 3)  # Beats the baseline but loses to the incumbent.

        for result in (memory.plan(instance, _placement(0, 6), candidates=proposals()),
                       memory.solve(instance, candidates=proposals(), work_budget=0)):
            self.assertEqual(result["placement"], _placement(0, 2))
            self.assertEqual(result["evidence"]["selected_candidate"], "1")
            self.assertEqual(memory.verify_evidence(instance, result)["pool_heights"], {"a": 4})

    def test_certificates_are_scoped_and_replayed(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 2), _buffer("1", 2)], 4))
        solved = memory.solve(instance, work_budget=20, certify=True)
        ensure(solved["evidence"]["status"] == "checked optimal", "small exact instance uncertified")
        ensure(memory.verify_evidence(instance, solved)["status"] == "checked optimal", "replay failed")
        for kind in ("digest", "height", "baseline", "placement", "objective"):
            mutant = deepcopy(solved)
            if kind == "digest":
                mutant["evidence"]["instance_digest"] = "wrong"
            elif kind == "height":
                mutant["evidence"]["pool_heights"]["a"] = 0
            elif kind == "baseline":
                mutant["evidence"]["baseline_placement"] = []
            elif kind == "placement":
                mutant["placement"][1]["offset"] = 0
            else:
                mutant["evidence"]["objective"]["metric"] = "committed-pages"
            ensure(memory.verify_evidence(instance, mutant)["status"] in {"unknown", "unsupported"},
                   f"tampered certificate accepted: {kind}")
        loose = memory.parse_instance(_raw([_buffer("0", 2), _buffer("1", 2)], 7))
        certificate = memory.certify_placement(loose, _placement(0, 4))
        ensure(certificate["status"] == "unknown" and bool(certificate.get("counterexample")),
               "false optimality lacked a counterexample")
        impossible = memory.parse_instance(_raw([_buffer("0", 2), _buffer("1", 2)], 3))
        nofit = memory.solve(impossible, work_budget=100, certify=True)
        ensure(nofit["evidence"]["status"] == "checked infeasible", "finite nofit incorrectly classified")
        ensure(memory.verify_evidence(impossible, nofit)["status"] == "checked infeasible",
               "infeasibility did not replay")
        unknown = memory.solve(impossible, work_budget=0)
        ensure(unknown["evidence"]["status"] == "unknown", "budget exhaustion became infeasibility")
        bounded = memory.certify_placement(loose, _placement(0, 4), work_budget=0)
        ensure(bounded["status"] == "unknown", "unfinished replay became optimality")
        one = memory.parse_instance(_raw([_buffer("0", 3, fixed_offset=3)], 6))
        lower = memory.certify_placement(one, _placement(3), work_budget=0)
        ensure(lower["status"] == "checked optimal" and lower["replay_work"] == 0,
               "independent fixed-extent lower bound missing")

    def test_exact_search_matches_an_independent_grid(self) -> None:
        rng = random.Random(4221)  # noqa: S311 - deterministic differential test inputs, no secrets
        for trial in range(25):
            sizes = [rng.randint(1, 3) for _ in range(3)]
            intervals = [(rng.randrange(3), rng.randrange(3, 5)) for _ in sizes]
            buffers = [_buffer(str(i), size, intervals=[list(intervals[i])])
                       for i, size in enumerate(sizes)]
            instance = memory.parse_instance(_raw(buffers, 6))
            optima = []
            for offsets in itertools.product(range(6), repeat=3):
                if any(offsets[i] + sizes[i] > 6 for i in range(3)):
                    continue
                if any(max(intervals[i][0], intervals[j][0]) < min(intervals[i][1], intervals[j][1])
                       and max(offsets[i], offsets[j]) < min(offsets[i] + sizes[i], offsets[j] + sizes[j])
                       for i in range(3) for j in range(i)):
                    continue
                optima.append(max(offsets[i] + sizes[i] for i in range(3)))
            actual = memory.solve(instance, work_budget=500, certify=True, replay_budget=500)
            if optima:
                ensure(actual["evidence"]["status"] == "checked optimal"
                       and actual["evidence"]["pool_heights"]["a"] == min(optima),
                       f"trial {trial}: finite result disagrees with independent grid")
            else:
                ensure(actual["evidence"]["status"] == "checked infeasible", f"trial {trial}: false fit")

    def test_finite_replay_covers_alias_pools_and_zero_offsets(self) -> None:
        instance = memory.parse_instance(_raw([
            _buffer("0", 3, allowed_pools=["a", "b"], intervals=[[0, 1], [2, 3]]),
            _buffer("1", 1, allowed_pools=["b"], alias_of="0", alias_offset=2),
            _buffer("2", 0, allowed_pools=["b"], alignment=2, fixed_offset=4),
        ], pools=[{"id": "a", "capacity": 4, "reserved": [[0, 1]]},
                  {"id": "b", "capacity": 4}]))
        baseline = _placement(0, 2, 4, pool="b")
        result = memory.plan(instance, baseline, certify=True, replay_budget=100)
        ensure(result["evidence"]["status"] == "checked optimal", "alias/pool optimum not replayed")
        ensure(result["evidence"]["pool_heights"] == {"a": 1, "b": 3},
               "reserved capacity or zero-sized fixed offset was charged incorrectly")
        ensure(memory.verify_evidence(instance, result, work_budget=100)["status"] == "checked optimal",
               "replay excluded a zero-sized offset above the objective height")
        ensure(memory.solve(instance, work_budget=100, certify=True)["placement"] == baseline,
               "search failed to cover pool-constrained alias relations")

    def test_empty_pool_products_do_not_evade_work_budgets(self) -> None:
        pool_ids = [f"p{i}" for i in range(10)]
        raw = _raw([_buffer(str(i), 2, allowed_pools=pool_ids) for i in range(30)],
                   pools=[{"id": p, "capacity": 1} for p in pool_ids])
        instance = memory.parse_instance(raw)
        result = memory.solve(instance, work_budget=1, replay_budget=1)
        ensure(result["evidence"]["status"] == "checked infeasible"
               and result["evidence"]["replay_work"] == 0,
               "empty Cartesian domains must be excluded before exponential pool enumeration")
        ensure(memory.certify_placement(instance, None, work_budget=0)["status"] == "checked infeasible",
               "structurally empty domains need no tuple-search budget")

    def test_cartesian_replay_order_and_fixed_offsets(self) -> None:
        instance = memory.parse_instance(_raw([
            _buffer("0", 1, alignment=2, allowed_pools=["a", "b"]),
            _buffer("1", 1, alignment=2, fixed_offset=1),
            _buffer("2", 0, alignment=3),
        ], pools=[{"id": "a", "capacity": 4}, {"id": "b", "capacity": 1}]))
        limits = {"a": 3, "b": 1}
        # The misaligned fixed offset still costs a replay step for each tuple.
        rows = list(memory._domains(instance, limits))
        self.assertEqual([[(r["pool"], r["offset"]) for r in placement] for placement in rows],
                         [[first, ("a", 1), ("a", last)]
                          for first in (("a", 0), ("a", 2), ("b", 0)) for last in (0, 3)])
        huge = memory.parse_instance(_raw([_buffer("0", 0)], memory.MAX_INTEGER))
        self.assertEqual(list(itertools.islice(memory._domains(huge, {"a": 0}), 2)),
                         [_placement(0), _placement(1)])

    def test_first_fit_cost_and_failed_heuristic(self) -> None:
        for size in (4, 4 << 20):
            instance = memory.parse_instance(_raw([_buffer(str(i), size, intervals=[[0, 1]]) for i in range(3)],
                                                  max(1 << 20, 3 * size)))
            solved = memory.solve(instance)
            self.assertEqual(solved["placement"], _placement(0, size, 2 * size))
            self.assertEqual(solved["evidence"]["pool_heights"], {"a": 3 * size})
            self.assertEqual(memory.verify_evidence(instance, solved)["status"], "checked feasible")
            self.assertEqual(memory.solve(instance, work_budget=1)["evidence"]["search_work"], 1)
            self.assertEqual(memory.solve(instance, work_budget=0)["evidence"]["status"], "unknown")
        instance = memory.parse_instance(_raw([_buffer("0", 3), _buffer("1", 2, alignment=4)], 5))
        self.assertEqual(memory.solve(instance, work_budget=1)["evidence"]["status"], "unknown")
        self.assertEqual(memory.solve(instance, work_budget=10)["placement"], _placement(2, 0))
        with patch("arenaplan._search.greedy", return_value=_placement(0, 0)):
            result = memory.solve(instance, work_budget=10)
        self.assertEqual(result["placement"], _placement(2, 0))
        self.assertIn("overlap", result["evidence"]["rejected"][0]["findings"][0])

    def test_strict_baseline_claim_and_standalone_replay(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 1)], 1))
        plan = memory.plan(instance, _placement(0), certify=True)

        def refused(report: object) -> None:
            self.assertIn(memory.verify_evidence(instance, report)["status"], ("unknown", "unsupported"))

        fields = ("baseline_placement", "baseline_pool_heights", "non_regression")
        for key in (*fields, "claim_version", "checker_version", "pool_heights", "objective", "certificate"):
            edited = deepcopy(plan)
            del edited["evidence"][key]
            refused(edited)
        for field in ("pool_heights", "baseline_pool_heights", "pool_limits"):
            for value in ({"a": True}, {"a": 1.0}, {}, {"a": 1, "b": 0}, None):
                edited = deepcopy(plan)
                target = edited["evidence"]["objective"] if field == "pool_limits" else edited["evidence"]
                target[field] = value
                refused(edited)
        for key in ("non_regression", "baseline_placement"):
            edited = deepcopy(plan)
            edited["evidence"][key] = False
            refused(edited)
        edited = deepcopy(plan)
        for key in fields:
            del edited["evidence"][key]
        refused(edited)
        for path in (("objective", "mode"), ("certification", "checker_version"),
                     ("certification", "objective", "mode")):
            edited = deepcopy(plan)
            item = edited["evidence"]
            for key in path[:-1]:
                item = item[key]
            item[path[-1]] = "bogus"
            refused(edited)
        for certified in (False, True):
            result = memory.solve(instance, certify=certified)
            self.assertEqual(memory.verify_evidence(instance, result)["status"],
                             "checked optimal" if certified else "checked feasible")
            result["evidence"]["baseline_pool_heights"] = {"a": 1}
            refused(result)
        impossible = memory.parse_instance(_raw([_buffer("0", 2)], 1))
        result = memory.solve(impossible)
        self.assertEqual(memory.verify_evidence(impossible, result)["status"], "checked infeasible")
        result["evidence"]["pool_heights"] = {"a": 0}
        self.assertEqual(memory.verify_evidence(impossible, result)["status"], "unknown")

    def test_optimizer_and_replay_share_the_requested_scope(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 1, alignment=8, allowed_pools=["a", "b"])],
                                              pools=[{"id": "a", "capacity": 9, "reserved": [[0, 1]]},
                                                     {"id": "b", "capacity": 1}]))
        baseline = _placement(8)
        with patch("arenaplan._search.greedy", return_value=baseline):
            global_result = memory.solve(instance, mode="global", certify=True)
        preserved = memory.plan(instance, baseline, work_budget=20, certify=True)
        limited = memory.solve(instance, mode="limited", pool_limits={"a": 9, "b": 0}, certify=True)
        for result, mode, limit, cost in ((preserved, "baseline", 0, 9), (global_result, "global", 1, 2),
                                          (limited, "limited", 0, 9)):
            verified = memory.verify_evidence(instance, result)
            self.assertEqual(verified["status"], "checked optimal")
            self.assertEqual(verified["objective"]["mode"], mode)
            self.assertEqual(verified["objective"]["pool_limits"], {"a": 9, "b": limit})
            self.assertEqual(sum(verified["pool_heights"].values()), cost)
        self.assertEqual(global_result["placement"], _placement(0, pool="b"))
        cutoff = memory.solve(instance, mode="limited", pool_limits={"a": 9, "b": 0},
                              certify=True, replay_budget=0)
        self.assertEqual(cutoff["evidence"]["status"], "checked optimal")
        self.assertEqual(cutoff["evidence"]["certificate"]["method"], "independent-pool-dp-v1")
        self.assertEqual(cutoff["placement"], limited["placement"])
        self.assertEqual(memory.verify_evidence(instance, limited, work_budget=0)["status"], "checked optimal")
        # Earlier Cartesian claims must still respect a zero replay budget.
        for receipt in (limited["evidence"], limited["evidence"]["certification"]):
            receipt["certificate"] = {"method": "complete-cartesian-replay", "strict_objective_bound": 9}
        limited["evidence"]["certification"]["replay_work"] = 2
        replay = memory.verify_evidence(instance, limited, work_budget=0)
        self.assertEqual(replay["status"], "unknown")
        self.assertEqual(replay["feasible_placement"], limited["placement"])
        global_result["evidence"]["objective"]["pool_limits"]["b"] = 0
        self.assertEqual(memory.verify_evidence(instance, global_result)["status"], "unknown")

    def test_automatic_candidates_keep_a_checked_incumbent(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 2, alignment=4)], 6))
        result = memory.plan(instance, _placement(4), auto=True, idealloc=lambda _: _placement(5))
        details = {row["candidate"]: row for row in result["evidence"]["candidates"]}
        self.assertEqual(details["two-stack"]["status"], "unsupported")
        self.assertFalse(details["two-stack"]["eligible"])
        self.assertEqual(details["idealloc"]["status"], "rejected")
        self.assertEqual(result["evidence"]["selected_candidate"], "greedy")
        self.assertEqual(result["placement"], _placement(0))
        self.assertEqual(memory.plan(instance, _placement(4), auto=True, work_budget=0)["placement"], _placement(4))

    def test_search_breaks_ties_among_admissible_layouts_for_every_baseline(self) -> None:
        instance = memory.parse_instance(_raw([
            _buffer("0", 1, allowed_pools=["a", "b"]),
            _buffer("1", 1, allowed_pools=["b"]),
        ], pools=[{"id": p, "capacity": 3} for p in ("a", "b")]))

        def rows(locations):
            return [{"id": str(i), "pool": p, "offset": a} for i, (p, a) in enumerate(locations)]

        # The two concurrent bytes must occupy distinct cells. In particular,
        # at B1,B0 the legal tie winner is B0,B1. A0,B0 grows A without savings.
        layouts = {}
        for x, y in itertools.permutations(itertools.product("ab", range(3)), 2):
            if y[0] == "b":
                layouts[x, y] = tuple(max((a + 1 for p, a in (x, y) if p == pool), default=0)
                                      for pool in "ab")
        for baseline, limits in layouts.items():
            for allow in (False, True):
                with self.subTest(baseline=baseline, allow=allow):
                    _, expected = min((sum(h), loc) for loc, h in layouts.items()
                                      if (h[0] <= limits[0] and h[1] <= limits[1])
                                      or (allow and sum(h) < sum(limits)))
                    result = memory.plan(instance, rows(baseline), work_budget=100, auto=False,
                                         allow_pool_regression=allow, certify=True, replay_budget=0)
                    self.assertTrue(result["evidence"]["search_complete"])
                    self.assertEqual(result["placement"], rows(expected))
                    replay = memory.verify_evidence(instance, result, work_budget=0)
                    self.assertEqual(replay["status"], "checked optimal")

    def test_pool_regression_requires_explicit_consent_and_real_savings(self) -> None:
        instance = memory.parse_instance(_raw([_buffer("0", 1, allowed_pools=["a", "b"])],
                                               pools=[{"id": "a", "capacity": 3}, {"id": "b", "capacity": 3}]))
        baseline = _placement(1, pool="b")
        for bad in ("false", 1, None):
            with self.assertRaisesRegex(memory.PlannerError, "boolean"):
                memory.plan(instance, baseline, allow_pool_regression=bad)
        producer = unittest.mock.Mock(return_value=_placement(0))
        invalid = memory.plan(instance, [], allow_pool_regression=True, candidates=[producer])
        producer.assert_not_called()
        self.assertIsNone(invalid["placement"])
        self.assertEqual(memory.plan(instance, baseline, candidates=[producer])["placement"], baseline)
        # Equal total with a lexicographically earlier pool, a worse total,
        # an overflow and an unauthorized pool must all retain the fallback.
        for candidate in (_placement(1), _placement(2), _placement(3), _placement(0, pool="c")):
            rejected = memory.plan(instance, baseline, candidates=[candidate], allow_pool_regression=True)
            self.assertEqual(rejected["placement"], baseline)
            self.assertTrue(rejected["evidence"]["rejected"])
            self.assertEqual(memory.verify_evidence(instance, rejected)["status"], "checked feasible")
        result = memory.plan(instance, baseline, candidates=[producer], allow_pool_regression=True)
        self.assertEqual(result["placement"], _placement(0))
        receipt = memory.verify_evidence(instance, result)
        self.assertEqual(receipt["objective"]["mode"], "total-only")
        self.assertEqual(receipt["baseline_pool_heights"], {"a": 0, "b": 2})
        for offset in (1, 2):
            edited = deepcopy(result)
            edited["placement"] = _placement(offset)
            edited["evidence"]["pool_heights"]["a"] = offset + 1
            self.assertEqual(memory.verify_evidence(instance, edited)["status"], "unknown")
        result["evidence"]["objective"]["mode"] = "baseline"
        self.assertEqual(memory.verify_evidence(instance, result)["status"], "unknown")

    def test_disjoint_alias_fast_path_and_fallback(self) -> None:
        buffers = [_buffer(f"r{i}", 4, intervals=[[i, i + 1]]) for i in range(16)]
        buffers.append(_buffer("v0", 2, intervals=[[0, 1]], alias_of="r0", alias_offset=0))
        instance = memory.parse_instance(_raw(buffers, 16))
        placement = [{"id": f"r{i}", "pool": "a", "offset": 0} for i in range(16)]
        placement.append({"id": "v0", "pool": "a", "offset": 0})
        by_id = {row["id"]: row for row in placement}
        self.assertTrue(memory._disjoint(instance, by_id))
        self.assertEqual(memory.check_placement(instance, placement), [])
        # Distinct-family overlap must return False and report overlap.
        bad = _raw([*_raw(buffers, 16)["buffers"]], 16)
        bad["buffers"][1]["intervals"] = [[0, 1]]
        bad_inst = memory.parse_instance(bad)
        self.assertFalse(memory._disjoint(bad_inst, by_id))
        self.assertIn("overlap: r0/r1", memory.check_placement(bad_inst, placement))
        # Safe reuse of an inactive slice of r0 while v0 is live falls back safely.
        mixed = [_buffer("r0", 8, intervals=[[0, 1]]),
                 _buffer("v0", 4, intervals=[[1, 2]], alias_of="r0", alias_offset=0),
                 _buffer("r1", 4, intervals=[[1, 2]]),
                 *[_buffer(f"r{i}", 4, intervals=[[i, i + 1]]) for i in range(2, 16)]]
        mixed_inst = memory.parse_instance(_raw(mixed, 16))
        mixed_place = [{"id": "r0", "pool": "a", "offset": 0},
                       {"id": "v0", "pool": "a", "offset": 0},
                       {"id": "r1", "pool": "a", "offset": 4},
                       *[{"id": f"r{i}", "pool": "a", "offset": 0} for i in range(2, 16)]]
        mixed_by_id = {row["id"]: row for row in mixed_place}
        self.assertFalse(memory._disjoint(mixed_inst, mixed_by_id))
        self.assertEqual(memory.check_placement(mixed_inst, mixed_place), [])

    def test_aligned_extent_matches_bruteforce_with_fixed_and_reserved(self) -> None:
        pool = memory.Pool("a", 64, ((4, 7), (18, 20)))
        selected = [
            memory.Buffer("f0", 3, 2, ((0, 1),), ("a",), fixed_offset=10),
            memory.Buffer("a0", 5, 4, ((0, 1),), ("a",)),
            memory.Buffer("a1", 3, 8, ((0, 1),), ("a",)),
            memory.Buffer("a2", 2, 1, ((0, 1),), ("a",)),
        ]
        free = [b for b in selected if b.fixed_offset is None]
        fixed = [*pool.reserved, (10, 13)]
        best = None
        for perm in itertools.permutations(free):
            end = 0
            for b in perm:
                start = end + (-end % b.alignment)
                for left, right in sorted(fixed):
                    if start + b.size <= left:
                        break
                    if start < right:
                        start = right + (-right % b.alignment)
                end = start + b.size
            extent = max(end, max(e for _, e in fixed))
            best = extent if best is None else min(best, extent)
        self.assertEqual(memory._aligned_extent(selected, pool, "subset-v1"), best)
