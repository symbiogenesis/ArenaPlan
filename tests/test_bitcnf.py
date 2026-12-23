# SPDX-License-Identifier: Apache-2.0
"""Compare compact CNFs to the complete set of layouts on small problems."""

import itertools
import json
import unittest
from collections.abc import Iterator
from pathlib import Path

from arenaplan import _bitcnf, core
from arenaplan import certificates as cert
from scripts.query_proof import emit_case
from tests.test_certificates import _buffer, _instance


def _models(clauses: tuple[tuple[int, ...], ...], variables: set[int]) -> Iterator[list[int]]:
    """Independent SAT enumeration by unit propagation and splitting on a literal."""
    if not clauses:
        for signs in itertools.product((-1, 1), repeat=len(variables)):
            yield [v * sign for v, sign in zip(variables, signs, strict=True)]
        return
    short = min(clauses, key=len)
    if not short:
        return
    first = short[0]
    for value in ((first,) if len(short) == 1 else (first, -first)):
        reduced = tuple(tuple(v for v in clause if v != -value) if -value in clause else clause
                        for clause in clauses if value not in clause)
        for rest in _models(reduced, variables - {abs(value)}):
            yield [value, *rest]


class TestCompactQueries(unittest.TestCase):
    def compare(self, instance: core.Instance, bound: int | None,
                limits: dict[str, int] | None = None) -> None:
        caps = limits or {pool.id: pool.capacity for pool in instance.pools}
        query = _bitcnf.encode(instance, caps, bound, cert.DEFAULT_LIMITS)
        coordinates = [(p.id, offset) for p in instance.pools for offset in range(p.capacity + 1)]
        expected = set()
        for choices in itertools.product(coordinates, repeat=len(instance.buffers)):
            layout = [{"id": b.id, "pool": p, "offset": offset}
                      for b, (p, offset) in zip(instance.buffers, choices, strict=True)]
            if core.check_placement(instance, layout):
                continue
            heights = core.pool_heights(instance, layout)
            if (any(height > caps[p] for p, height in heights.items())
                    or bound is not None and sum(heights.values()) > bound):
                continue
            expected.add(choices)
            assignment = cert.assignment_for_placement(instance, query, layout)
            self.assertEqual(cert.decode_assignment(instance, query, list(assignment)), layout)
        found = set()
        for model in _models(query.clauses, set(range(1, query.variable_count + 1))):
            layout = cert.decode_assignment(instance, query, model)
            found.add(tuple((row["pool"], row["offset"]) for row in layout))
        self.assertEqual(found, expected)

    def test_all_assignments(self) -> None:
        pools = [{"id": "a", "capacity": 4, "reserved": [[1, 2]]}, {"id": "b", "capacity": 4}]
        root = _buffer("x", 2, allowed_pools=["a", "b"], intervals=[[0, 1], [2, 3]])
        other = _buffer("y", 1, allowed_pools=["a", "b"], alignment=3, intervals=[[1, 2]])
        view = _buffer("view", 1, alias_of="x", alias_offset=1, allowed_pools=["b"])
        for bound in (None, -1, 2, 4, 5, 8):
            with self.subTest(bound=bound):
                self.compare(_instance([root, other], pools=pools), bound)
                self.compare(_instance([root, other], pools=pools, conflicts=[["x", "y"]]), bound)
                # At tick 1 only the displaced byte of x conflicts with y.
                self.compare(_instance([view, root, other], pools=pools), bound)
        self.compare(_instance([_buffer("zero", 0, alignment=2), root], pools=pools),
                     4, {"a": 2, "b": 2})
        self.compare(_instance([], pools=pools), None, {"a": 1, "b": 4})
        self.compare(_instance([_buffer("bad", 1, alignment=2, fixed_offset=1)]), None)
        self.compare(_instance([_buffer("too-big", 5)]), None)
        self.compare(_instance([_buffer("x", 1, fixed_pool="b", allowed_pools=list("abc")),
                                _buffer("y", 1, allowed_pools=list("abc"))],
                               pools=[{"id": p, "capacity": 2} for p in "abc"]), 3)

    def test_wide_endpoints_and_addition(self) -> None:
        n = core.MAX_INTEGER
        data = _instance([_buffer("a", 2, alignment=3), _buffer("b", 1, allowed_pools=["b"])],
                         pools=[{"id": p, "capacity": n} for p in "ab"])
        layout = [{"id": "a", "pool": "a", "offset": n - 4}, {"id": "b", "pool": "b", "offset": n - 1}]
        cost = sum(core.pool_heights(data, layout).values())
        self.assertGreater(cost, n)
        for bound in (cost, None):
            query = cert.encode(data, objective_bound=bound)
            assignment = cert.assignment_for_placement(data, query, layout)
            self.assertEqual(cert.decode_assignment(data, query, list(assignment)), layout)
        with self.assertRaisesRegex(cert.CertificateError, "objective"):
            cert.assignment_for_placement(data, cert.encode(data, objective_bound=cost - 1), layout)
        # A too-large sum must be rejected inside the circuit before decoding.
        fixed = _instance([_buffer("a", n), _buffer("b", n, allowed_pools=["b"])],
                          pools=[{"id": p, "capacity": n} for p in "ab"])
        query = _bitcnf.encode(fixed, {"a": n, "b": n}, n, cert.DEFAULT_LIMITS)
        self.assertIsNone(next(_models(query.clauses, set(range(1, query.variable_count + 1))), None))

    def test_default_dispatch_identity_and_limits(self) -> None:
        source = Path(__file__).resolve().parents[1] / "examples" / "bit-query.json"
        instance = core.parse_instance(json.loads(source.read_bytes()))
        query = cert.encode(instance, objective_bound=21)
        self.assertFalse(query.buffer_choices or query.height_vectors)
        self.assertEqual(query.identity(), cert.encode(instance, objective_bound=21).identity())
        layout = [{"id": b.id, "pool": p, "offset": o} for b, p, o in
                  zip(instance.buffers, "AABAA", (3, 8, 3, 6, 7000), strict=True)]
        assignment = list(cert.assignment_for_placement(instance, query, layout))
        self.assertEqual(cert.decode_assignment(instance, query, assignment), layout)
        assignment[0] *= -1
        with self.assertRaisesRegex(cert.CertificateError, "clauses"):
            cert.decode_assignment(instance, query, assignment)
        for field, limit in (("max_variables", query.variable_count - 1),
                             ("max_clauses", len(query.clauses) - 1), ("max_work", query.work - 1)):
            with self.assertRaisesRegex(cert.EncodingLimit, field):
                cert.encode(instance, objective_bound=21, limits=cert.Limits(**{field: limit}))
        with self.assertRaisesRegex(ValueError, "Rocq replay budget"):
            emit_case(instance, objective_bound=21)
