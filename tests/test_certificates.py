# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Compare complete tiny CNFs to placement enumeration and exercise native interfaces."""

import hashlib
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from arenaplan import certificates as cert
from arenaplan import core as planner
from tests import ensure


def _instance(buffers: list[dict[str, Any]], capacity: int = 4, **extra: object) -> planner.Instance:
    return planner.parse_instance({"name": "encoding-test", "pools": [{"id": "a", "capacity": capacity}],
                                   "buffers": buffers, **extra})


def _buffer(identifier: str, size: int, **extra: object) -> dict[str, Any]:
    return {"id": identifier, "size": size, "allowed_pools": ["a"],
            "intervals": [[0, 2]], **extra}


def _satisfies(encoding: cert.Encoding, literals: tuple[int, ...]) -> bool:
    positive = {literal for literal in literals if literal > 0}
    return all(any((literal in positive) if literal > 0 else (-literal not in positive)
                   for literal in clause) for clause in encoding.clauses)


def _models(encoding: cert.Encoding) -> list[tuple[int, ...]]:
    # Bounded truth tables intentionally ignore the encoder's choice-group helper:
    # dropping an at-most-one or at-least-one clause changes this oracle's result.
    ensure(encoding.variable_count <= 15, "truth-table test fixture unexpectedly grew")
    return [tuple(i + 1 if value else -(i + 1) for i, value in enumerate(bits))
            for bits in itertools.product((False, True), repeat=encoding.variable_count)
            if _satisfies(encoding, tuple(i + 1 if value else -(i + 1)
                                          for i, value in enumerate(bits)))]


class TestEncoding(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name)
        self.backend = cert.Backend.from_executables(self.output, checker=self.output / "absent")

    def test_both_encoding_directions(self) -> None:
        for overlap in (True, False):
            instance = _instance([_buffer("x", 2), _buffer("y", 1, intervals=[[1, 3] if overlap else [2, 3]])], 3)
            for bound in (0, 2, 3):
                encoding = cert.encode(instance, objective_bound=bound)
                expected = set()
                for first, second in itertools.product(range(3), repeat=2):
                    placement = [{"id": "x", "pool": "a", "offset": first},
                                 {"id": "y", "pool": "a", "offset": second}]
                    if planner.check_placement(instance, placement):
                        continue
                    if sum(planner.pool_heights(instance, placement).values()) > bound:
                        continue
                    expected.add((first, second))
                    witness = cert.assignment_for_placement(instance, encoding, placement)
                    ensure(_satisfies(encoding, witness), "legal smaller placement lost its encoded witness")
                actual = set()
                for model in _models(encoding):
                    placement = cert.decode_assignment(instance, encoding, list(model))
                    actual.add(tuple(row["offset"] for row in placement))
                ensure(actual == expected, "one-hot CNF solved a different placement problem")

    def test_aliases_reservations_gaps_and_zero_extents(self) -> None:
        instance = _instance([
            _buffer("root", 2, fixed_pool="b", fixed_offset=0, allowed_pools=["a", "b"]),
            _buffer("view", 1, alias_of="root", alias_offset=1, allowed_pools=["b"]),
            _buffer("zero", 0, fixed_offset=3, allowed_pools=["b"]),
        ], pools=[{"id": "a", "capacity": 3, "reserved": [[0, 1]]}, {"id": "b", "capacity": 3}])
        placement = [{"id": "root", "pool": "b", "offset": 0},
                     {"id": "view", "pool": "b", "offset": 1},
                     {"id": "zero", "pool": "b", "offset": 3}]
        encoding = cert.encode(instance, objective_bound=3, pool_limits={"b": 2, "a": 1})
        witness = cert.assignment_for_placement(instance, encoding, placement)
        ensure(_satisfies(encoding, witness), "zero-size address or pool reservation excluded legal layout")
        ensure(cert.decode_assignment(instance, encoding, list(witness)) == placement, "alias relation changed")
        ensure(not _models(cert.encode(instance, objective_bound=2)), "reservation cost omitted from objective")
        gaps = _instance([_buffer("x", 2, alignment=2, intervals=[[0, 1], [2, 3]]),
                          _buffer("y", 2, intervals=[[1, 2]])], 2)
        ensure(bool(_models(cert.encode(gaps, objective_bound=2))), "inactive gaps lost")
        conflict_raw = asdict(gaps)
        conflict_raw["conflicts"] = [["x", "y"]]
        ensure(not _models(cert.encode(planner.parse_instance(conflict_raw), objective_bound=2)),
               "explicit coexistence conflict disappeared")

    def test_limits_never_truncate_into_false_infeasibility(self) -> None:
        # Huge physical ranges use binary addresses. Restrict the actual
        # (materialized) pool domain to exercise a refusal in that path.
        instance = _instance([_buffer("x", 1, allowed_pools=["a", "b"])],
                             pools=[{"id": p, "capacity": planner.MAX_INTEGER} for p in "ab"])
        placement = [{"id": "x", "pool": "a", "offset": 0}]
        result = cert.certify(instance, placement, self.backend, limits=cert.Limits(max_domain_values=1))
        ensure(result["placement"] == placement and result["evidence"]["status"] == "checked feasible"
               and result["evidence"]["certificate_status"] == "unknown",
               "finite-domain budget erased a valid fallback or became optimality")
        ensure("max_domain_values" in result["evidence"]["reason"], "domain refusal lost its reason")
        small = _instance([_buffer("x", 1), _buffer("y", 1)])
        for limits in (cert.Limits(max_work=1), cert.Limits(max_variables=1),
                       cert.Limits(max_clauses=1), cert.Limits(max_domain_values=1)):
            try:
                cert.encode(small, objective_bound=2, limits=limits)
            except cert.EncodingLimit:
                continue
            raise AssertionError("encoding returned a partial problem after its budget")
        invalid = cert.certify(small, [], self.backend)
        ensure(invalid["placement"] is None and "invalid candidate" in invalid["evidence"]["reason"],
               "invalid candidate reached optional toolchain work")

    def test_declared_pool_order_and_conflict_snapshots(self) -> None:
        instance = _instance([
            _buffer("x", 1, allowed_pools=["z"], fixed_offset=0),
            _buffer("y", 2, allowed_pools=["a"], fixed_offset=0),
            _buffer("w", 3, allowed_pools=["m"], fixed_offset=0),
        ], pools=[{"id": "z", "capacity": 1}, {"id": "a", "capacity": 2},
                  {"id": "m", "capacity": 3}])
        placement = [{"id": identifier, "pool": pool, "offset": 0}
                     for identifier, pool in (("x", "z"), ("y", "a"), ("w", "m"))]
        encoding = cert.encode(instance, objective_bound=6)
        witness = cert.assignment_for_placement(instance, encoding, placement)
        ensure(_satisfies(encoding, witness), "pool index reordered declared height-vector coordinates")
        ensure(cert.decode_assignment(instance, encoding, list(witness)) == placement,
               "pool index changed assignment decoding")
        ensure(not _models(cert.encode(instance, objective_bound=5)),
               "misindexed pool heights admitted an impossible total extent")

        raw = asdict(_instance([_buffer("x", 1, intervals=[]),
                               _buffer("y", 1, intervals=[])], 1))
        separate = planner.parse_instance(raw)
        raw["conflicts"] = [["y", "x"]]
        conflicting = planner.parse_instance(raw)
        ensure(bool(_models(cert.encode(separate))) and not _models(cert.encode(conflicting)),
               "encoder reused conflict membership across input snapshots")
        ensure(bool(_models(cert.encode(separate))), "new graph mutated the retained encoding input")

    def test_empty_domains_and_zero_objective(self) -> None:
        impossible = _instance([_buffer("x", 5)], 4)
        encoding = cert.encode(impossible)
        ensure(encoding.variable_count == 0 and encoding.clauses == ((),), "empty domain must encode contradiction")
        empty = _instance([], 0)
        ensure(_models(cert.encode(empty)) == [()], "empty feasible instance lost")
        ensure(not _models(cert.encode(empty, objective_bound=-1)), "negative total-height query must be UNSAT")
        zero = _instance([_buffer("x", 0, fixed_offset=4)], 4)
        candidate = [{"id": "x", "pool": "a", "offset": 4}]
        encoded = cert.encode(zero, objective_bound=0)
        ensure(_satisfies(encoded, cert.assignment_for_placement(zero, encoded, candidate)),
               "zero-sized address became charged memory")

    def test_identities_and_decoder_refusals(self) -> None:
        instance = _instance([_buffer("x", 1)], 2)
        encoded = cert.encode(instance, objective_bound=1)
        ensure(encoded.identity() == cert.encode(instance, objective_bound=1).identity(), "encoding is nondeterministic")
        ensure(encoded.identity()["cnf_sha256"] != cert.encode(instance, objective_bound=0).identity()["cnf_sha256"],
               "different optimization question has same formula identity")
        good = cert.assignment_for_placement(instance, encoded, [{"id": "x", "pool": "a", "offset": 0}])
        self.assertEqual(cert.decode_assignment(instance, encoded, [*good, good[0]]),
                         [{"id": "x", "pool": "a", "offset": 0}])
        for bad in ([], [999], [*good[:-1], good[0]], [*good, -good[0]], [-abs(literal) for literal in good]):
            try:
                cert.decode_assignment(instance, encoded, bad)
            except cert.CertificateError:
                continue
            raise AssertionError("malformed or non-model SAT assignment accepted")
        changed = _instance([_buffer("x", 2)], 2)
        try:
            cert.decode_assignment(changed, encoded, list(good))
        except cert.CertificateError:
            pass
        else:
            raise AssertionError("SAT assignment from another instance accepted")
        for report in ({}, {"evidence": {"status": "checked feasible"}},
                       {"evidence": {"status": "checked optimal", "instance_digest": "changed"}}):
            try:
                cert.replay(instance, report, self.backend)
            except cert.CertificateError:
                continue
            raise AssertionError("unbound certificate metadata reached external replay")

    def test_evidence_scope_is_detached_from_policy(self) -> None:
        scope = cert.evidence_scope()
        scope["grounds_refinement"] = True
        self.assertIs(cert.evidence_scope()["grounds_refinement"], False)

    def test_encoding_identity_and_staging(self) -> None:
        instance = _instance([_buffer("x", 1)], 2)
        placement = [{"id": "x", "pool": "a", "offset": 1}]
        encoding = cert.encode(instance, objective_bound=1)
        dimacs = b"p cnf 4 7\n1 2 0\n-1 -2 0\n3 4 0\n-3 -4 0\n-1 -3 0\n-2 -3 0\n-2 -4 0\n"
        expected = asdict(encoding)
        expected.update(version=cert.ENCODING_VERSION, scope=cert.evidence_scope(),
                        cnf_sha256=hashlib.sha256(dimacs).hexdigest())
        expected["encoding_sha256"] = hashlib.sha256(cert._json(expected)).hexdigest()
        identity = encoding.identity()
        ensure(identity == expected and identity["clauses"] is encoding.clauses,
               "identity changed or rebuilt the immutable clauses")

        def tamper(command: list[str], directory: Path, log: str, *,
                   timeout: int, file_limit: int) -> subprocess.CompletedProcess[str]:
            cnf = Path(command[1])
            ensure(cnf.read_bytes() == dimacs and (directory / "encoding.json").read_bytes() == cert._json(expected),
                   "staging changed the formula or its canonical binding")
            cnf.write_bytes(b"p cnf 0 0\n")
            return subprocess.CompletedProcess(command, 0, "s VERIFIED UNSAT\n", "")

        toolchain = {"executables": {"checker": {"path": "test-checker"}}}
        backend = replace(self.backend, tools=lambda: toolchain, process=tamper)
        with patch.object(cert.Encoding, "dimacs", autospec=True, side_effect=cert.Encoding.dimacs) as render:
            proof = self.output / "test.lrat"
            proof.write_bytes(b"test fixture")
            result = cert.certify(instance, placement, backend, certificate_path=proof)
            render.assert_called_once()
            self.assertEqual(result["evidence"]["reason"], "checker input changed during verification")
            self.assertEqual(result["placement"], placement)
            self.assertEqual(result["evidence"]["certificate_status"], "unknown")

    def test_reservation_alone_can_exceed_pool_limit(self) -> None:
        instance = _instance([], pools=[{"id": "a", "capacity": 2, "reserved": [[0, 2]]}])
        query = cert.encode(instance, pool_limits={"a": 1})
        self.assertFalse(_models(query))
        with self.assertRaises(cert.CertificateError):
            cert.assignment_for_placement(instance, query, [])


class TestBackend(unittest.TestCase):
    """These fixtures implement the process protocol only. They do not verify LRAT."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name)
        self.producer = self.output / "producer"
        self.checker = self.output / "checker"
        self.producer.write_bytes(b"untrusted producer fixture")
        self.checker.write_bytes(b"native checker fixture")
        self.instance = _instance([_buffer("x", 1)], capacity=2)
        self.placement = [{"id": "x", "pool": "a", "offset": 0}]
        self.proof = b"binary fixture only"
        self.native = Mock(side_effect=self._process)
        backend = cert.Backend.from_executables(self.output, checker=self.checker, producer=self.producer)
        self.backend = replace(backend, process=self.native)

    def _process(self, command: list[str], directory: Path, log: str, *, timeout: int,
                 file_limit: int) -> subprocess.CompletedProcess[str]:
        self.assertEqual(directory.parent, self.output.resolve())
        self.assertEqual(Path(command[-2]), directory / "instance.cnf")
        self.assertEqual(Path(command[-1]), directory / "proof.lrat")
        if command[0] == str(self.producer.resolve()):
            self.assertEqual(command[1:5], ["-q", "--lrat", "-c", "10000"])
            Path(command[-1]).write_bytes(self.proof)
            return subprocess.CompletedProcess(command, 20, "s UNSATISFIABLE\n", "")
        self.assertEqual(command[0], str(self.checker.resolve()))
        verified = Path(command[-1]).read_bytes() == self.proof
        return subprocess.CompletedProcess(command, 0 if verified else 1,
                                           "s VERIFIED UNSAT\n" if verified else "c ERROR\n", "")

    def test_regenerates_formula_and_rechecks_bytes(self) -> None:
        report = cert.certify(self.instance, self.placement, self.backend)
        self.assertEqual(self.native.call_count, 2)
        self.assertEqual(report["evidence"]["status"], "checked optimal")
        artifacts = report["evidence"]["artifacts"]
        saved = json.loads((Path(artifacts["directory"]) / "receipt.json").read_bytes())
        self.assertEqual(saved, report)
        Path(artifacts["cnf"]).write_bytes(b"ignore me")
        replayed = cert.replay(self.instance, saved, self.backend)
        self.assertEqual(self.native.call_count, 3)
        self.assertEqual(replayed["evidence"]["status"], "checked optimal")
        cnf = Path(replayed["evidence"]["artifacts"]["cnf"])
        self.assertEqual(cnf.read_bytes(), cert.encode(self.instance, objective_bound=0).dimacs().encode())
        with patch.object(cert.Encoding, "dimacs", autospec=True, side_effect=cert.Encoding.dimacs) as render:
            cert.replay(self.instance, saved, self.backend)
            render.assert_called_once()
        Path(artifacts["lrat"]).write_bytes(b"modified")
        with self.assertRaisesRegex(cert.CertificateError, "certificate bytes changed"):
            cert.replay(self.instance, saved, self.backend)
        self.assertEqual(self.native.call_count, 4)

    def test_compact_query_binding(self) -> None:
        instance = _instance([_buffer("x", 1)], planner.MAX_INTEGER)
        report = cert.certify(instance, self.placement, self.backend)
        encoded = cert.encode(instance, objective_bound=0)
        evidence = report["evidence"]
        self.assertNotEqual(evidence["encoding_version"], cert.ENCODING_VERSION)
        self.assertEqual(evidence["encoding_version"], encoded.version)
        self.assertIn("arenaplan/_bitcnf.py", evidence["source_sha256"])
        self.assertEqual(cert.replay(instance, report, self.backend)["evidence"]["cnf_sha256"],
                         encoded.identity()["cnf_sha256"])
        evidence["encoding_version"] = cert.ENCODING_VERSION
        with self.assertRaisesRegex(cert.CertificateError, "unsupported encoding version"):
            cert.replay(instance, report, self.backend)
        self.assertEqual(self.native.call_count, 3)

    def test_provenance_and_scope(self) -> None:
        report = cert.certify(self.instance, self.placement, self.backend, certificate_bytes=self.proof)
        self.native.assert_called_once()
        evidence = report["evidence"]
        self.assertIn("arenaplan/certificates.py", evidence["source_sha256"])
        checker = evidence["toolchain"]["executables"]["checker"]
        self.assertEqual(checker["sha256"], hashlib.sha256(self.checker.read_bytes()).hexdigest())
        for name, value in (
            ("scope", {**cert.evidence_scope(), "grounds_refinement": 0}),
            ("source_sha256", {}), ("toolchain", {}), ("proof_endpoint", "claimed proof"),
            ("objective", {**evidence["objective"], "strictly_better_query_bound": False}),
            ("pool_heights", {"a": 1.0}), ("checker_returncode", False),
            ("checker_output", "s VERIFIED UNSAT\nextra output"), ("certificate_status", "unknown"),
            ("instance_digest", "changed"), ("encoding_sha256", ""), ("limits", []),
        ):
            changed = deepcopy(report)
            changed["evidence"][name] = value
            with self.subTest(name=name), self.assertRaises(cert.CertificateError):
                cert.replay(self.instance, changed, self.backend)
        self.checker.write_bytes(b"different binary")
        with self.assertRaisesRegex(cert.CertificateError, "checker provenance"):
            cert.replay(self.instance, report, self.backend)
        self.native.assert_called_once()

    def test_receipt_cannot_choose_another_workspace_or_raise_limits(self) -> None:
        report = cert.certify(self.instance, self.placement, self.backend, certificate_bytes=self.proof)
        other = replace(self.backend, workspace=lambda: self.output / "elsewhere")
        with self.assertRaisesRegex(cert.CertificateError, "selected workspace"):
            cert.replay(self.instance, report, other)
        with self.assertRaisesRegex(cert.CertificateError, "byte budget"):
            cert.replay(self.instance, report, self.backend, limits=cert.Limits(max_certificate_bytes=2))
        self.native.assert_called_once()
        report["evidence"]["timeout_seconds"] = 10**9
        report["evidence"]["limits"]["max_certificate_bytes"] = 10**9
        result = cert.replay(self.instance, report, self.backend, timeout=5)
        self.assertEqual(result["evidence"]["status"], "checked optimal")
        self.assertEqual(self.native.call_args.kwargs["timeout"], 5)
        self.assertEqual(self.native.call_args.kwargs["file_limit"], cert.DEFAULT_LIMITS.max_certificate_bytes)

    def test_sat_counterexample_and_rejected_model(self) -> None:
        incumbent = [{"id": "x", "pool": "a", "offset": 1}]
        def witness(bound: int | None) -> str:
            query = cert.encode(self.instance, objective_bound=bound)
            model = cert.assignment_for_placement(self.instance, query, self.placement)
            return "s SATISFIABLE\nv " + " ".join(map(str, model)) + " 0\n"

        self.native.side_effect = [subprocess.CompletedProcess([], 10, stdout, "")
                                   for stdout in (witness(1), witness(None), "s SATISFIABLE\nv 0\n")]
        report = cert.certify(self.instance, incumbent, self.backend)
        self.assertEqual(report["counterexample"], self.placement)
        feasible = cert.certify(self.instance, None, self.backend)
        self.assertEqual(feasible["evidence"]["pool_heights"], {"a": 1})
        self.assertEqual(report["placement"], incumbent)
        rejected = cert.certify(self.instance, incumbent, self.backend)
        self.assertNotIn("counterexample", rejected)
        self.assertEqual(rejected["placement"], incumbent)
        self.assertEqual(rejected["evidence"]["certificate_status"], "unknown")

    def test_pure_feasibility(self) -> None:
        impossible = _instance([_buffer("x", 3)], capacity=2)
        result = cert.certify(impossible, None, self.backend)
        self.assertIsNone(result["placement"])
        self.assertEqual(result["evidence"]["status"], "checked infeasible")
        self.assertEqual(cert.replay(impossible, result, self.backend)["evidence"]["status"], "checked infeasible")
        with self.assertRaises(cert.CertificateError):
            cert.replay(impossible, {"evidence": result["evidence"]}, self.backend)
        result["evidence"]["pool_heights"] = {"a": 1}
        with self.assertRaises(cert.CertificateError):
            cert.replay(impossible, result, self.backend)

    def test_rejection_and_timeout_keep_feasible_incumbent(self) -> None:
        self.native.side_effect = [
            subprocess.CompletedProcess([], 20, "s UNSATISFIABLE\n", ""),
            subprocess.CompletedProcess([], 1, "s VERIFIED UNSAT\n", ""),
            subprocess.CompletedProcess([], 0, "s VERIFIED UNSAT\nextra line\n", ""),
            subprocess.TimeoutExpired(["checker"], 1),
        ]
        for proof in (None, self.proof, self.proof, self.proof):
            report = cert.certify(self.instance, self.placement, self.backend, certificate_bytes=proof)
            self.assertEqual(report["placement"], self.placement)
            self.assertEqual(report["evidence"]["status"], "checked feasible")
            self.assertEqual(report["evidence"]["certificate_status"], "unknown")

    def test_checker_only_and_byte_limit(self) -> None:
        tools = cert.Backend.from_executables(self.output, checker=self.checker)
        backend = replace(tools, process=self.native)
        no_proof = cert.certify(self.instance, self.placement, backend)
        self.assertIn("supply a producer", no_proof["evidence"]["reason"])
        oversized = cert.certify(self.instance, self.placement, backend, certificate_bytes=self.proof,
                                 limits=cert.Limits(max_certificate_bytes=2))
        self.assertIn("max_certificate_bytes", oversized["evidence"]["reason"])
        self.native.assert_not_called()
        rejected = cert.certify(self.instance, self.placement, backend, certificate_bytes=b"corrupt")
        self.assertEqual(rejected["evidence"]["status"], "checked feasible")
        result = cert.certify(self.instance, self.placement, backend, certificate_bytes=self.proof)
        self.assertEqual(result["evidence"]["status"], "checked optimal")

    @unittest.skipUnless(shutil.which("prlimit"), "requires the Linux prlimit utility")
    def test_native_process_limits_and_status(self) -> None:
        # A cold interpreter can write bytecode larger than the fixture's
        # output limit before it reaches the command (SIGXFSZ on Linux).
        command = [sys.executable, "-I", "-S", "-B", "-c", "print('fixture'); raise SystemExit(20)"]
        result = cert.run_process(command, self.output, "process.log", timeout=5, file_limit=1024)
        self.assertEqual(result.returncode, 20)
        self.assertEqual(result.stdout, "fixture\n")
