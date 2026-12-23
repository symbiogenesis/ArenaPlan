# SPDX-License-Identifier: Apache-2.0
"""Independent checks of pool witnesses and the offset-repacking relaxation."""

import itertools
import json
import random
import unittest
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _pool_bounds as bounds
from benchmarks.portfolio import mixed_case


def _item(name, size, pools="AB", intervals=((0, 1),), **extra):
    return dict(id=name, size=size, allowed_pools=list(pools), intervals=intervals, **extra)


def _case(*buffers, pools=None):
    return ap.parse_instance(dict(name="test", buffers=buffers, pools=pools or [
        dict(id="A", capacity=16), dict(id="B", capacity=16)]))


def _brute(instance):
    """Fix a pool per root. Try every legal offset vector anew at each tick."""
    pools = instance.pools
    roots = instance.buffers
    best = sum(p.capacity for p in pools) + 1
    times = {s for b in roots for s, _ in b.intervals}
    for assigned in itertools.product(*[(b.fixed_pool,) if b.fixed_pool else b.allowed_pools for b in roots]):
        total = 0
        for pool in pools:
            peak = max((end for _, end in pool.reserved), default=0)
            members = [b for p, b in zip(assigned, roots, strict=True) if p == pool.id]
            for tick in times:
                live = [b for b in members if any(s <= tick < e for s, e in b.intervals)]
                domains = [[o for o in range(0, pool.capacity - b.size + 1, b.alignment)
                            if b.fixed_offset in (None, o)] for b in live]
                height = best
                for offsets in itertools.product(*domains):
                    spans = [*pool.reserved, *((o, o + b.size) for o, b in zip(offsets, live, strict=True))]
                    if all(hi <= x or y <= lo for (lo, hi), (x, y) in itertools.combinations(spans, 2)):
                        height = min(height, max((e for _, e in spans), default=0))
                peak = max(peak, height)
            total += peak
        best = min(best, total)
    return best


class TestPoolBounds(unittest.TestCase):
    def test_distinct_ticks_charge_a_movable_root_once(self):
        instance = _case(_item("a", 7, "A"), _item("b", 5, "B", [[1, 2]]),
                         _item("m", 3, intervals=[[0, 2]]))
        placement = [dict(id="a", pool="A", offset=0), dict(id="b", pool="B", offset=0),
                     dict(id="m", pool="A", offset=7)]
        with patch.object(bounds, "_repack", side_effect=AssertionError("unnecessary DP")):
            receipt = ap.certify_placement(instance, placement, work_budget=0)
        self.assertEqual(receipt["status"], "checked optimal")
        self.assertEqual(receipt["certificate"], dict(method=bounds.TICKS, ticks=[0, 1], lower_bound=15))
        saved = json.loads(json.dumps(dict(placement=placement, evidence=receipt)))
        with patch.object(bounds, "_ticks", side_effect=AssertionError("unnecessary rediscovery")):
            self.assertEqual(ap.verify_evidence(instance, saved, work_budget=0), receipt)
        saved["evidence"]["certificate"]["ticks"] = [0, 0]
        self.assertEqual(ap.verify_evidence(instance, saved)["status"], "unknown")

    def test_three_pool_tick_witness_and_view(self):
        instance = _case(_item("a", 6, "A"), _item("b", 2, "ABC", [[1, 2]], fixed_pool="B"),
                         _item("c", 4, "C", [[2, 3]]), _item("m", 5, "AC", [[0, 1], [2, 3]]),
                         _item("view", 5, "AC", [[0, 3]], alias_of="m"), _item("empty", 0),
                         pools=[dict(id=p, capacity=20, reserved=[[1, 2]]) for p in "ABC"])
        witness = bounds.lower_bound(instance, target=20)
        self.assertEqual(witness, dict(method=bounds.TICKS, ticks=[0, 1, 2], lower_bound=20))
        self.assertEqual(bounds.verify_bound(instance, witness), 20)

    def test_mixed_alignment_and_pool_hint(self):
        instance = _case(_item("a", 3, "A", alignment=4), _item("b", 3, "B", alignment=5),
                         _item("m", 3, alignment=6))
        proposal = {}
        witness = bounds.lower_bound(instance, assignment=proposal)
        self.assertEqual(witness, dict(method=bounds.DP, ticks=[0], lower_bound=10))
        self.assertEqual(proposal, {"a": "A", "b": "B", "m": "A"})
        placement = [dict(id=name, pool=pool, offset=4 if name == "a" else 0) for name, pool in proposal.items()]
        receipt = ap.certify_placement(instance, placement, work_budget=0)
        self.assertEqual(receipt["certificate"], witness)
        saved = dict(placement=placement, evidence=receipt)
        with patch.object(bounds, "lower_bound", side_effect=AssertionError("unexpected discovery")):
            self.assertEqual(ap.verify_evidence(instance, saved, work_budget=0), receipt)
        for change in [dict(ticks=[False]), dict(ticks=[0.0]), dict(ticks=[0, 0]), dict(ticks=[2, 1]),
                       dict(ticks=[-1]), dict(ticks=[2**63]), dict(ticks=[]), dict(lower_bound=10.0),
                       dict(lower_bound=11), dict(extra=1), dict(method=[]), dict(ticks=[2])]:
            self.assertIsNone(bounds.verify_bound(instance, witness | change), change)
        self.assertIsNone(bounds.lower_bound(instance, minimum=10))

    def test_limits_and_reservation_hole(self):
        instance = _case(_item("m", 4), pools=[
            dict(id="A", capacity=6, reserved=[[2, 3]]), dict(id="B", capacity=8)])
        limited = {"A": 6, "B": 3}
        receipt = ap.certify_placement(instance, None, pool_limits=limited, work_budget=0)
        self.assertEqual(receipt["status"], "checked infeasible")
        witness = receipt["certificate"]
        self.assertEqual(witness, dict(method=bounds.DP, ticks=[0], lower_bound=10))
        self.assertIsNone(bounds.verify_bound(instance, witness))
        result = dict(placement=None, evidence=receipt)
        self.assertEqual(ap.verify_evidence(instance, result, work_budget=0), receipt)
        self.assertEqual(bounds.lower_bound(instance)["lower_bound"], 7)

    def test_continuing_assignment_across_inactive_gap(self):
        # The middle snapshot of the inactive gap cannot release the binding
        # of m. Only C has room for m at both outside ticks.
        instance = _case(_item("m", 4, "ABC", [[0, 1], [2, 3]]),
                         _item("a", 4, "A"), _item("gap", 1, "AB", [[1, 2]]),
                         _item("b", 4, "B", [[2, 3]]),
                         pools=[dict(id=p, capacity=4) for p in "ABC"])
        choices = {}
        witness = bounds.lower_bound(instance, assignment=choices)
        self.assertEqual(choices["m"], "C")
        self.assertEqual(bounds.verify_bound(instance, witness), 12)
        self.assertEqual(_brute(instance), 12)

    def test_cutoffs_preserve_only_complete_witnesses(self):
        instance = _case(*[_item(str(i), 1) for i in range(20)])
        self.assertIsNone(bounds.lower_bound(instance, work_budget=0))
        self.assertIsNone(bounds.lower_bound(instance, work_budget=1))
        hints = {}
        fallback = bounds.lower_bound(instance, assignment=hints)
        self.assertEqual(fallback, dict(method=bounds.TICKS, ticks=[0, 0], lower_bound=20))
        self.assertEqual(hints, {})
        self.assertIsNone(bounds.verify_bound(instance, dict(method=bounds.DP, ticks=[0], lower_bound=20)))
        self.assertIsNone(bounds.lower_bound(_case(_item("a", 1, "A"), pools=[dict(id="A", capacity=8)])))
        self.assertIsNone(bounds.lower_bound(_case(_item("x", 1, intervals=[]))))
        tiny = _case(_item("a", 5, "A"), _item("b", 5, "B"), _item("x", 9, intervals=[[1, 2]]))
        self.assertEqual(bounds.lower_bound(tiny, work_budget=6)["lower_bound"], 10)
        self.assertEqual(bounds.lower_bound(tiny)["lower_bound"], 14)

    def test_repacking_against_exhaustive_domains(self):
        rng = random.Random(73)  # noqa: S311 - deterministic exhaustive cross-check
        for trial in range(120):
            names = "AB" if trial % 2 else "ABC"
            pools = [dict(id=p, capacity=rng.randint(4, 7),
                          reserved=[[1, 2]] if trial % 3 and rng.randrange(3) == 0 else [])
                     for p in names]
            items = []
            for i in range(rng.randint(1, 4)):
                allowed = rng.sample(names, rng.randint(1, len(names)))
                times = rng.sample(range(3), rng.randint(1, 3))
                items.append(_item(str(i), rng.randint(1, 4), allowed, [(t, t + 1) for t in times],
                                   alignment=rng.randint(1, 5),
                                   fixed_offset=rng.choice([None, None, 0, 2]) if trial % 3 else None,
                                   fixed_pool=rng.choice(allowed) if rng.randrange(4) == 0 else None))
            instance = _case(*items, pools=pools)
            optimum = _brute(instance)
            witness = bounds.lower_bound(instance)
            total = sum(p.capacity for p in instance.pools)
            # A direct tick overflow can exceed the DP's infeasibility marker.
            self.assertEqual(min(total + 1, bounds.verify_bound(instance, witness)), optimum, trial)
            self.assertEqual(bounds.verify_bound(instance, dict(method=bounds.DP, ticks=[0, 1, 2],
                                                                lower_bound=optimum)), optimum, trial)

    def test_seeded_mixed_case(self):
        rng = random.Random(1)  # noqa: S311 - reproduce benchmarks.portfolio
        for i in range(180):
            instance = mixed_case(rng, i)
        self.assertEqual(bounds.lower_bound(instance, target=482)["lower_bound"], 482)
        witness = bounds.lower_bound(instance)
        self.assertEqual(bounds.verify_bound(instance, witness), 484)
