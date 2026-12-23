# SPDX-License-Identifier: Apache-2.0
"""Search regression cases and differential checks against independent replay."""

import unittest
from typing import Any

from arenaplan import _search, core


def _buffer(name: str, size: int, **extra: Any) -> dict[str, Any]:
    return {"id": name, "size": size, "allowed_pools": ["a"], "intervals": [[0, 1]], **extra}


def _case(buffers: list[dict[str, Any]], capacity: int, **extra: Any) -> core.Instance:
    return core.parse_instance({"name": "synthetic", "buffers": buffers,
                                "pools": [{"id": "a", "capacity": capacity}], **extra})


class TestSearch(unittest.TestCase):
    def test_large_aligned_gaps_and_zero_extent(self) -> None:
        unit = 1 << 40
        instance = _case([
            _buffer("a", unit, alignment=3),
            _buffer("b", unit, alignment=unit),
            _buffer("address", 0, fixed_offset=core.MAX_INTEGER),
        ], core.MAX_INTEGER, pools=[{"id": "a", "capacity": core.MAX_INTEGER,
                                    "reserved": [[0, unit]]}])
        limits = {"a": 4 * unit}
        proposal = _search.greedy(instance, limits)
        self.assertFalse(core.check_placement(instance, proposal))
        self.assertEqual([row["offset"] for row in proposal], [unit + 2, 3 * unit, core.MAX_INTEGER])
        self.assertEqual(core.pool_heights(instance, proposal), limits)

    def test_live_view_translates_forbidden_offsets(self) -> None:
        for pin, base in ((4, 4), (6, 10)):
            # root must be even and root + 2 must be divisible by 3.
            instance = _case([
                _buffer("view", 2, alias_of="root", alias_offset=2, alignment=3,
                        allowed_pools=["b"], fixed_pool="b", intervals=[[1, 3]]),
                _buffer("root", 6, alignment=2, allowed_pools=["a", "b"], intervals=[[3, 4]]),
                _buffer("pinned", 2, fixed_offset=pin, allowed_pools=["b"], intervals=[[0, 2]]),
            ], 16, pools=[{"id": "a", "capacity": 16},
                          {"id": "b", "capacity": 16, "reserved": [[0, 1]]}])
            limits = {"a": 16, "b": 16}
            proposal = _search.greedy(instance, limits)
            self.assertFalse(core.check_placement(instance, proposal))
            self.assertEqual([row["offset"] for row in proposal], [base + 2, base, pin])
            self.assertEqual(_search.exact(instance, limits, None, 100).placement, proposal)

    def test_failure_leaves_backtracking_available(self) -> None:
        instance = _case([_buffer("x", 3), _buffer("y", 2, alignment=4)], 5)
        limits = {"a": 5}
        self.assertIsNone(_search.greedy(instance, limits))
        cutoff = _search.exact(instance, limits, None, 1)
        self.assertEqual(cutoff, _search.SearchResult(None, 1, False))
        self.assertEqual(cutoff, _search.exact(instance, limits, None, 1))
        result = _search.exact(instance, limits, None, 30)
        self.assertTrue(result.complete)
        self.assertFalse(core.check_placement(instance, result.placement))
        self.assertEqual([row["offset"] for row in result.placement], [2, 0])
        self.assertEqual(_search.exact(instance, limits, result.placement, 1).placement, result.placement)

    def test_cartesian_differential(self) -> None:
        pools = [{"id": "a", "capacity": 4, "reserved": [[0, 1]]}, {"id": "b", "capacity": 4}]
        for delta in (0, 1):
            for pin in (None, 2):
                for conflicts in ([], [["y", "v"]]):
                    instance = _case([
                        _buffer("v", 1, alias_of="x", alias_offset=delta, alignment=2,
                                fixed_offset=pin, allowed_pools=["a", "b"], intervals=[[0, 1], [2, 3]]),
                        _buffer("y", 2, intervals=[[1, 2]], allowed_pools=["b", "a"]),
                        _buffer("x", 2, intervals=[[2, 3]], allowed_pools=["a", "b"]),
                        _buffer("z", 0, fixed_offset=4),
                    ], 4, pools=pools, conflicts=conflicts)
                    limits = {"a": 3, "b": 3}
                    # Replay enumerates each original view separately. Its product
                    # order and filtering have no dependency on search.
                    legal = (rows for rows in core._domains(instance, limits)
                             if not core.check_placement(instance, rows))
                    optimum = min(legal, default=None, key=lambda rows: (
                        sum(core.pool_heights(instance, rows).values()),
                        [(row["pool"], row["offset"]) for row in rows]))
                    for seed in (None, _search.greedy(instance, limits)):
                        found = _search.exact(instance, limits, seed, 500)
                        self.assertTrue(found.complete)
                        self.assertEqual(found.placement, optimum)

    def test_incompatible_families(self) -> None:
        for view in ({"alias_offset": 1, "alignment": 2}, {"fixed_offset": 2}):
            instance = _case([_buffer("root", 3, alignment=2, fixed_offset=0),
                              _buffer("v", 1, alias_of="root", **view)], 4)
            limits = {"a": 4}
            self.assertIsNone(_search.greedy(instance, limits))
            self.assertEqual(_search.exact(instance, limits, None, 100),
                             _search.SearchResult(None, 0, True))
            replay = core.certify_placement(instance, None, pool_limits=limits, work_budget=100)
            self.assertEqual(replay["status"], "checked infeasible")

    def test_search_work(self) -> None:
        # Deterministic measurements reported in docs/search.md, without a seed.
        for count, capacity, reserved, size, duration, span, steps in (
            (12, 12, [], 1, 20, 12, 12),
            (16, 11, [[0, 1]], 2, 4, 9, 357),
        ):
            case = _case([_buffer(str(k), size, intervals=[[k, k + duration]]) for k in range(count)],
                         capacity, pools=[{"id": "a", "capacity": capacity, "reserved": reserved}])
            found = _search.exact(case, {"a": capacity}, None, 1000)
            self.assertTrue(found.complete)
            self.assertEqual(core.pool_heights(case, found.placement), {"a": span})
            self.assertEqual(found.work, steps)
            self.assertLess(found.work, (capacity - size + 1) ** count)
