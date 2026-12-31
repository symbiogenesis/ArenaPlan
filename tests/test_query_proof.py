# SPDX-License-Identifier: Apache-2.0
"""Exact byte and semantics checks. Run as a module to emit concrete HoldFast proofs."""

import argparse
import json
import unittest
from pathlib import Path

from arenaplan import parse_instance
from arenaplan.certificates import encode
from scripts.query_proof import IMPORTS, emit_case

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ONE = parse_instance(json.loads((EXAMPLES / "query.json").read_bytes()))


def examples(dimacs: bytes | None = None) -> str:
    source = IMPORTS + emit_case(ONE, objective_bound=0, dimacs=dimacs)
    source += emit_case(ONE, objective_bound=1, index=1)
    pools = [{"id": "a", "capacity": 2}, {"id": "b", "capacity": 1, "reserved": [[0, 1]]}]
    x = {"id": "x", "size": 1, "allowed_pools": ["a", "b"], "intervals": [[0, 1]]}
    y = dict(x, id="y", intervals=[[1, 2]])
    model = {"name": "two pools", "pools": pools, "buffers": [x, y], "conflicts": [["x", "y"]]}
    source += emit_case(parse_instance(model), objective_bound=3, index=2)
    alias = dict(model, buffers=[dict(x, fixed_offset=0), dict(y, alias_of="x")], conflicts=[])
    source += emit_case(parse_instance(alias), index=3)
    zero = dict(model, buffers=[dict(x, size=0, fixed_pool="a", fixed_offset=2)], conflicts=[])
    source += emit_case(parse_instance(zero), pool_limits={"a": 0, "b": 1}, objective_bound=1, index=4)
    empty = parse_instance(dict(model, buffers=[], conflicts=[]))
    source += emit_case(empty, objective_bound=-1, index=5)
    source += emit_case(empty, pool_limits={"a": 2, "b": 0}, index=6)
    return source + """
public theorem changed_bytes()
    ensures verify(problem_0(), formula_0(), Prepend(32, bytes_0())) == false
    proof by Evaluate();

public definition Query with_bound_1() =>
    Query(formula_0().limits, Some(2), formula_0().variables,
        formula_0().clauses, formula_0().cells);
public theorem changed_bound()
    ensures verify(problem_0(), with_bound_1(), bytes_0()) == false
    proof by Evaluate();

// Removing the first positive clause admits a model without any buffer.
public definition Query missing_clause() =>
    Query(formula_0().limits, formula_0().threshold, formula_0().variables,
        Tail(formula_0().clauses), formula_0().cells);
public theorem missing_requirement()
    ensures verify(problem_0(), missing_clause(), dimacs(missing_clause())) == false
    proof by Evaluate();
"""


class TestQueryProof(unittest.TestCase):
    def test_exact_query(self) -> None:
        source = examples()
        self.assertIn("module QueryCases;\nimport MemoryPlannerQuery;", source)
        self.assertIn("cb6695fa90301ed582b41d1d2352799cecd6999040a6dcebf256df8ceef45088", source)
        self.assertIn("Use(verify_sound(problem_0(), formula_0(), bytes_0()), Evaluate())", source)
        dimacs = encode(ONE, objective_bound=0).dimacs().encode()
        self.assertEqual(emit_case(ONE, objective_bound=0, dimacs=dimacs),
                         emit_case(ONE, objective_bound=0))
        for changed in (dimacs[:-1], dimacs.replace(b"-1", b"1"), dimacs.replace(b"\n", b"\r\n")):
            with self.assertRaisesRegex(ValueError, "saved DIMACS"):
                emit_case(ONE, objective_bound=0, dimacs=changed)
        with self.assertRaisesRegex(ValueError, "saved DIMACS"):
            emit_case(ONE, objective_bound=1, dimacs=dimacs)

    def test_case_names_require_a_natural_index(self) -> None:
        for index in (True, -1, 1.5, "0();"):
            with self.assertRaisesRegex(ValueError, "invalid example index"):
                emit_case(ONE, objective_bound=0, index=index)

    def test_refuse_oversized_enumeration(self) -> None:
        pipeline = parse_instance(json.loads((EXAMPLES / "instance.json").read_bytes()))
        with self.assertRaisesRegex(ValueError, "Rocq replay budget"):
            emit_case(pipeline)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dimacs", type=Path, help="input to the native one-byte refutation")
    args = parser.parse_args()
    print(examples(args.dimacs.read_bytes() if args.dimacs else None), end="")
