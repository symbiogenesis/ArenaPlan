# SPDX-License-Identifier: Apache-2.0
"""Emit a HoldFast replay of check_placement for a normalized instance and typed rows."""

import argparse
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from arenaplan import (
    Instance,
    Placement,
    check_placement,
    instance_digest,
    parse_instance,
)
from arenaplan.cli import read_json
from arenaplan.core import MAX_INTEGER

PREAMBLE = """// SPDX-License-Identifier: Apache-2.0
module PlacementCases;
import MemoryPlannerPlacement;"""


def sequence(values: Iterable[object]) -> str:
    return "Items(" + ", ".join(map(str, values)) + ")"


def pairs(values: Iterable[tuple[int, int]]) -> str:
    return sequence(f"({a}, {b})" for a, b in values)


class Translate:
    """Intern identifiers, including unknown names in rejected placements."""

    def __init__(self) -> None:
        self.names: dict[str, int] = {}

    def name(self, value: str) -> int:
        return self.names.setdefault(value, len(self.names))

    def optional(self, value: str | int | None) -> str:
        if value is None:
            return "None"
        return f"Some({self.name(value) if isinstance(value, str) else value})"

    def instance(self, data: Instance) -> str:
        pools = sequence(f"Pool({self.name(p.id)}, {p.capacity}, {pairs(p.reserved)})"
                         for p in data.pools)
        buffers = sequence(
            f"Buffer({self.name(b.id)}, {b.size}, {b.alignment}, {pairs(b.intervals)}, "
            f"{sequence(map(self.name, b.allowed_pools))}, "
            f"{self.optional(b.fixed_pool)}, {self.optional(b.fixed_offset)}, "
            f"{self.optional(b.alias_of)}, {b.alias_offset})" for b in data.buffers)
        conflicts = pairs((self.name(x), self.name(y)) for x, y in data.conflicts)
        return f"Instance({pools}, {buffers}, {conflicts})"

    def placement(self, rows: object) -> str:
        if not isinstance(rows, list):
            raise ValueError("expected a placement list")
        for r in rows:
            if (not isinstance(r, dict) or set(r) != {"id", "pool", "offset"}
                    or any(not isinstance(r[k], str) or not r[k].strip() for k in ("id", "pool"))
                    or type(r["offset"]) is not int or not 0 <= r["offset"] <= MAX_INTEGER):
                raise ValueError("expected typed placement rows")
        return sequence(
            f"Row({self.name(r['id'])}, {self.name(r['pool'])}, {r['offset']})" for r in rows)


def emit(cases: Iterable[tuple[Instance, Placement]]) -> str:
    lines = [PREAMBLE]
    for index, (data, rows) in enumerate(cases):
        accepted = not check_placement(data, rows)
        translator = Translate()
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        theorem = "check_iff_legal" if accepted else "reject_iff_illegal"
        inputs = f"input_{index}(), rows_{index}()"
        lines += [
            "",
            f"// Instance {instance_digest(data)}. Placement {digest}.",
            f"public definition Instance input_{index}() => {translator.instance(data)};",
            f"public definition List<Row> rows_{index}() => {translator.placement(rows)};",
            f"public theorem decision_{index}()",
            f"    ensures {'' if accepted else '!'}legal({inputs})",
            f"    proof by Use(Left({theorem}({inputs})), Evaluate());",
        ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", type=Path)
    parser.add_argument("placement", type=Path)
    args = parser.parse_args()
    instance = parse_instance(read_json(args.instance, {}))
    rows = read_json(args.placement, {})
    if not isinstance(rows, list):
        parser.error("expected a placement array")
    print(emit([(instance, rows)]), end="")


if __name__ == "__main__":
    main()
