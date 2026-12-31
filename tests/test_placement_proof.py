# SPDX-License-Identifier: Apache-2.0
"""Shared placement decisions checked in HoldFast. Run as a module to emit proof cases."""

import unittest
from collections.abc import Iterator
from copy import deepcopy

from arenaplan import Instance, Placement, check_placement, parse_instance
from scripts.placement_proof import emit


def cases() -> Iterator[tuple[Instance, Placement, bool]]:
    model = {
        "name": "overlapping views",
        "pools": [{"id": "p", "capacity": 12, "reserved": [[0, 3]]},
                  {"id": "q", "capacity": 2**63 - 1}],
        "buffers": [
            {"id": "base", "size": 6, "alignment": 3, "allowed_pools": ["p", "q"],
             "intervals": [[0, 2], [4, 5]], "fixed_pool": "p"},
            {"id": "α", "size": 2, "alias_of": "base", "alias_offset": 3,
             "intervals": [[0, 3]], "allowed_pools": ["p", "q"]},
            {"id": "next", "size": 2, "intervals": [[2, 4]], "allowed_pools": ["p", "q"]},
            {"id": "zero", "size": 0, "fixed_offset": 1, "allowed_pools": ["p"]},
        ],
    }
    instance = parse_instance(model)
    rows = [{"id": name, "pool": "p", "offset": offset}
            for name, offset in (("next", 3), ("base", 3), ("α", 6), ("zero", 1))]
    yield instance, rows, True
    yield instance, rows[:-1], False
    yield instance, [*rows, rows[0]], False
    yield instance, [*rows, dict(rows[0], id="unexpected")], False
    for index, changes, valid in [
        (0, {"offset": 0}, False), (0, {"offset": 6}, False),
        (0, {"pool": "q", "offset": 2**63 - 3}, True),
        (0, {"pool": "q", "offset": 2**63 - 2}, False),
        (0, {"pool": "missing"}, False), (1, {"offset": 4}, False),
        (1, {"pool": "q"}, False), (2, {"offset": 7}, False),
        (2, {"pool": "q"}, False), (3, {"offset": 2}, False),
        (3, {"pool": "q"}, False),
    ]:
        changed = deepcopy(rows)
        changed[index].update(changes)
        yield instance, changed, valid
    yield parse_instance(dict(model, conflicts=[["next", "base"]])), rows, False
    late = deepcopy(model)
    late["buffers"][0]["intervals"][0][1] = 3
    yield parse_instance(late), rows, False
    yield parse_instance(dict(model, buffers=[])), [], True


class TestPlacementProof(unittest.TestCase):
    def test_expected_decisions(self) -> None:
        for data, rows, legal in cases():
            self.assertEqual(not check_placement(data, rows), legal)
            source = emit([(data, rows)])
            self.assertIn("module PlacementCases;\nimport MemoryPlannerPlacement;", source)
            self.assertIn("ensures legal(" if legal else "ensures !legal(", source)
            theorem = "check_iff_legal" if legal else "reject_iff_illegal"
            self.assertIn(f"Use(Left({theorem}(input_0(), rows_0())), Evaluate())", source)
            self.assertNotIn("α", source)

    def test_schema_errors_remain_outside_the_model(self) -> None:
        data, rows, _ = next(cases())
        for value in (True, 3.0, -1, "0); public theorem extra()"):
            with self.assertRaisesRegex(ValueError, "typed placement"):
                emit([(data, [dict(rows[0], offset=value)])])


if __name__ == "__main__":
    print(emit((data, rows) for data, rows, _ in cases()), end="")
