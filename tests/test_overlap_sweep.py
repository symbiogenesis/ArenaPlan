# SPDX-License-Identifier: Apache-2.0
"""Compare the fast acceptance path with exhaustive pair diagnostics."""

import itertools
import random
import unittest
from unittest.mock import patch

from arenaplan import core


class TestOverlapSweep(unittest.TestCase):
    def test_wide_sweep_restarts_before_releasing_active_ranges(self):
        # Cross the small-list threshold, then release and reuse a middle
        # span. A one-byte extension collides with the next surviving span.
        events = [(t, acquire, i, i + 1) for i in range(200)
                  for t, acquire in ((0, True), (2 if i == 100 else 4, False))]
        for end in (101, 102):
            extra = [(2, True, 100, end), (3, False, 100, end)]
            self.assertEqual(core._disjoint_during_use(events + extra), end == 101)

    def test_all_two_rectangle_shapes(self):
        intervals = list(itertools.combinations((0, 1, 3, core.MAX_INTEGER), 2))
        for (t, u), (v, w), (a, b), (c, d) in itertools.product(intervals, repeat=4):
            events = [(t, True, a, b), (u, False, a, b), (v, True, c, d), (w, False, c, d)]
            disjoint = u <= v or w <= t or b <= c or d <= a
            self.assertEqual(core._disjoint_during_use(events), disjoint, events)

    def test_multiple_pools_unions_aliases_and_explicit_edges(self):
        rng = random.Random(49)  # noqa: S311 - reproducible test inputs
        for i in range(90):
            raw, placement = [], []
            for j in range(32):
                name = str(j)
                start = rng.randrange(8)
                buffer = {"id": name, "size": rng.randrange(5), "allowed_pools": ["a", "b"],
                          "intervals": [[start, start + 2], [20 - start, 21 - start]]}
                pool = rng.choice(["a", "b"])
                offset = j * 4 if i % 3 == 0 else rng.randrange(16 if i % 3 == 1 else 512)
                if j == 0:
                    buffer["size"] = 4
                if j == 1 and i % 5 == 0:
                    buffer.update(alias_of="0", alias_offset=1, size=3)
                    pool, offset = placement[0]["pool"], placement[0]["offset"] + 1
                raw.append(buffer)
                placement.append({"id": name, "pool": pool, "offset": offset})
            instance = core.parse_instance({
                "name": "sweep", "pools": [{"id": p, "capacity": 520} for p in ("a", "b")],
                "buffers": raw, "conflicts": [["0", "31"], ["23", "11"]],
            })
            with patch.object(core, "_disjoint", return_value=False):
                expected = core.check_placement(instance, placement)
            self.assertEqual(core.check_placement(instance, placement[::-1]), expected)
            if i % 5:
                by_id = {row["id"]: row for row in placement}
                self.assertEqual(core._disjoint(instance, by_id), not expected)

    def test_empty_lifetimes_still_check_conflicts(self):
        instance = core.parse_instance({
            "name": "graph", "pools": [{"id": "a", "capacity": 1}],
            "buffers": [{"id": str(i), "size": 1, "allowed_pools": ["a"]} for i in range(20)],
            "conflicts": [["19", "1"], ["2", "12"]],
        })
        rows = [{"id": b.id, "pool": "a", "offset": 0} for b in instance.buffers]
        self.assertEqual(core.check_placement(instance, rows), ["overlap: 1/19", "overlap: 2/12"])
