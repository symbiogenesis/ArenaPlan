# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Bounded finite placement encoding for the existing LRAT certificate ecosystem.

Small queries enumerate placement choices and height vectors. Larger queries
use a bit circuit for aligned positions, endpoint comparisons and the height
sum. Both encoding directions matter for UNSAT transfer.

The caller supplies a native LRAT checker and optionally a CaDiCaL producer.
Only a successful independent check can establish a refutation. A SAT model
must yield a valid placement under the original constraints.
"""

import hashlib
import itertools
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, ClassVar, Protocol, Self
lazy import shutil
lazy import subprocess
lazy import tempfile

from arenaplan import core as planner

ENCODING_VERSION = "portable-placement-one-hot-height-vector-v1"
# These fields bind existing receipt consumers to the scope of the experiment.
_EVIDENCE_SCOPE = (
    ("evidence_tier", "portable-static-memory-experiment"),
    ("grounds_refinement", False),
    ("admitted_verdict", False),
    ("instance_lrat_replayed_by_rocq", False),
)


def evidence_scope() -> dict[str, str | bool]:
    """Return a fresh scope record; callers cannot mutate the fixed policy labels."""
    return dict(_EVIDENCE_SCOPE)


class CertificateError(ValueError):
    """Malformed input or rejected certificate cannot establish a checked claim."""


class EncodingLimitError(CertificateError):
    """Finite encoding exceeds a declared budget; the original question is unknown."""


@dataclass(frozen=True)
class Limits:
    max_domain_values: int = 4096
    max_variables: int = 20000
    max_clauses: int = 200000
    max_work: int = 1000000
    max_certificate_bytes: int = 32 * 1024 * 1024


DEFAULT_LIMITS = Limits()
# Short public name retained for callers that treat a budget stop as a category.
EncodingLimit = EncodingLimitError


@dataclass(frozen=True)
class Encoding:
    version: ClassVar[str] = ENCODING_VERSION
    instance_digest: str
    objective_bound: int | None
    pool_limits: tuple[tuple[str, int], ...]
    buffer_choices: tuple[tuple[tuple[str, int], ...], ...]
    groups: tuple[tuple[int, ...], ...]
    height_vectors: tuple[tuple[int, ...], ...]
    clauses: tuple[tuple[int, ...], ...]
    variable_count: int
    work: int

    def dimacs(self) -> str:
        return (f"p cnf {self.variable_count} {len(self.clauses)}\n" +
                "".join(" ".join(map(str, clause)) + (" " if clause else "") + "0\n"
                        for clause in self.clauses))

    def identity(self) -> dict[str, Any]:
        return self.identity_and_dimacs()[0]

    def identity_and_dimacs(self) -> tuple[dict[str, Any], bytes]:
        """Bind the exact DIMACS bytes to a fresh record sharing the immutable tuples."""
        dimacs = self.dimacs().encode()
        binding = {field.name: getattr(self, field.name) for field in fields(self)}
        binding["version"] = self.version
        binding["scope"] = evidence_scope()
        binding["cnf_sha256"] = _sha(dimacs)
        binding["encoding_sha256"] = _sha(_json(binding))
        return binding, dimacs

    def _selection(self, instance: planner.Instance, rows: dict[str, dict[str, Any]],
                   heights: dict[str, int]) -> set[int]:
        selected = set()
        for i, buffer in enumerate(instance.buffers):
            value = (rows[buffer.id]["pool"], rows[buffer.id]["offset"])
            index = self.buffer_choices[i].index(value)
            selected.add(self.groups[i][index])
        if self.objective_bound is not None:
            vector = tuple(heights[pool.id] for pool in instance.pools)
            selected.add(self.groups[-1][self.height_vectors.index(vector)])
        return selected

    def _position(self, buffer: planner.Buffer, i: int, index: int,
                  values: dict[int, bool]) -> tuple[str, int]:
        return self.buffer_choices[i][index]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _number(value: object, name: str, minimum: int = 0, maximum: int = planner.MAX_INTEGER) -> int:
    if type(value) is not int or value < minimum or value > maximum:
        raise CertificateError(f"{name}: expected integer in [{minimum}, {maximum}]")
    return value


def _snapshot(instance: planner.Instance) -> planner.Instance:
    return planner.parse_instance(asdict(instance))


def _pool_limits(instance: planner.Instance, limits: dict[str, int] | None) -> dict[str, int]:
    capacities = {pool.id: pool.capacity for pool in instance.pools}
    if limits is None:
        return capacities
    if not isinstance(limits, dict) or limits.keys() != capacities.keys():
        raise CertificateError("pool_limits must name every pool exactly once")
    result = {key: _number(limits[key], "pool limit") for key in capacities}
    if any(result[key] > capacity for key, capacity in capacities.items()):
        raise CertificateError("pool limit exceeds physical capacity")
    return result


def _small_query(instance: planner.Instance, caps: dict[str, int], objective: bool) -> bool:
    """Bound one-hot variables before materializing addresses or vector products."""
    capacity = {p.id: p.capacity for p in instance.pools}
    heights = dict.fromkeys(caps, 1)  # Include each pool's reservation endpoint.
    count = 0
    for buffer in instance.buffers:
        for pool in buffer.allowed_pools:
            if buffer.fixed_pool not in (None, pool):
                continue
            maximum = (caps[pool] if buffer.size else capacity[pool]) - buffer.size
            if maximum < (buffer.fixed_offset or 0):
                continue
            n = 1 if buffer.fixed_offset is not None else maximum // buffer.alignment + 1
            count += n
            if count > 64:
                return False
            if buffer.size:
                heights[pool] += n
    if objective:
        product = 1
        for n in heights.values():
            product *= n
            if count + product > 64:
                return False
    return True


def encode(instance: planner.Instance, *, objective_bound: int | None = None,
           pool_limits: dict[str, int] | None = None, limits: Limits = DEFAULT_LIMITS) -> Encoding:
    """Encode ALL legal layouts at the explicit bound; never truncate a domain.

    objective_bound limits the SUM of pool extents, with -1 for a zero-cost incumbent.
    None asks pure feasibility. Reservations charge extent even in empty pools;
    zero-sized buffer addresses remain observable and range to physical capacity.
    """
    instance = _snapshot(instance)
    for name, value in asdict(limits).items():
        _number(value, name, 1)
    if objective_bound is not None:
        _number(objective_bound, "objective_bound", -1, planner.MAX_INTEGER * len(instance.pools))
    caps = _pool_limits(instance, pool_limits)
    if not _small_query(instance, caps, objective_bound is not None):
        from . import _bitcnf
        return _bitcnf.encode(instance, caps, objective_bound, limits)
    pools = {pool.id: pool for pool in instance.pools}
    conflicts = set(instance.conflicts)
    work = 0
    clauses: list[tuple[int, ...]] = []
    groups: list[tuple[int, ...]] = []
    next_variable = 1

    def charge(amount: int = 1) -> None:
        nonlocal work
        work += amount
        if work > limits.max_work:
            raise EncodingLimit("encoding exceeds max_work; no partial CNF is returned")

    def clause(*literals: int) -> None:
        charge(len(literals) + 1)
        if len(clauses) >= limits.max_clauses:
            raise EncodingLimit("encoding exceeds max_clauses")
        clauses.append(literals)

    def group(count: int) -> tuple[int, ...]:
        nonlocal next_variable
        if next_variable - 1 + count > limits.max_variables:
            raise EncodingLimit("encoding exceeds max_variables")
        variables = tuple(range(next_variable, next_variable + count))
        next_variable += count
        groups.append(variables)
        clause(*variables)
        for left, right in itertools.combinations(variables, 2):
            clause(-left, -right)
        return variables

    all_choices: list[tuple[tuple[str, int], ...]] = []
    for buffer in instance.buffers:
        choices: list[tuple[str, int]] = []
        for pool_id in buffer.allowed_pools:
            charge()
            if buffer.fixed_pool not in (None, pool_id):
                continue
            maximum = (caps[pool_id] if buffer.size else pools[pool_id].capacity) - buffer.size
            if (buffer.fixed_offset or 0) > maximum:
                continue
            if buffer.fixed_offset is not None:
                candidates: range | tuple[int, ...] = (buffer.fixed_offset,)
                count = 1
            else:
                count = maximum // buffer.alignment + 1
                candidates = range(0, maximum + 1, buffer.alignment)
            # Charge the full domain before traversing it, including values that
            # will be rejected by reservations. Large capacities fail promptly.
            if len(choices) + count > limits.max_domain_values:
                raise EncodingLimit(f"{buffer.id}: complete placement domain exceeds max_domain_values")
            charge(count)
            for offset in candidates:
                if offset % buffer.alignment:
                    continue
                charge(len(pools[pool_id].reserved))
                if buffer.size and any(max(offset, start) < min(offset + buffer.size, end)
                                       for start, end in pools[pool_id].reserved):
                    continue
                choices.append((pool_id, offset))
        all_choices.append(tuple(choices))
        group(len(choices))
    for i, left in enumerate(instance.buffers):
        for j in range(i):
            right = instance.buffers[j]
            charge(1 + len(left.intervals) * len(right.intervals))
            same_storage = (left.alias_of or left.id) == (right.alias_of or right.id)
            coexist = tuple(sorted((left.id, right.id))) in conflicts or any(
                max(ls, rs) < min(le, re)
                for ls, le in left.intervals for rs, re in right.intervals)
            for left_index, (lp, lo) in enumerate(all_choices[i]):
                for right_index, (rp, ro) in enumerate(all_choices[j]):
                    charge()
                    inconsistent_alias = ((left.alias_of == right.id and
                                           (lp != rp or lo != ro + left.alias_offset)) or
                                          (right.alias_of == left.id and
                                           (lp != rp or ro != lo + right.alias_offset)))
                    conflict = (not same_storage and coexist and lp == rp and left.size > 0
                                and right.size > 0 and max(lo, ro) < min(lo + left.size, ro + right.size))
                    if inconsistent_alias or conflict:
                        clause(-groups[i][left_index], -groups[j][right_index])
    vectors: list[tuple[int, ...]] = []
    if objective_bound is not None:
        height_domains: list[tuple[int, ...]] = []
        count = 1
        for pool in instance.pools:
            minimum = max((end for _, end in pool.reserved), default=0)
            values = {minimum} if minimum <= caps[pool.id] else set()
            for buffer, domain_choices in zip(instance.buffers, all_choices, strict=True):
                charge(len(domain_choices))
                if buffer.size:
                    values.update(offset + buffer.size for chosen_pool, offset in domain_choices
                                  if chosen_pool == pool.id and offset + buffer.size >= minimum)
            height_domains.append(tuple(sorted(values)))
            count *= len(values)
            if count > limits.max_domain_values:
                raise EncodingLimit("complete pool-height product exceeds max_domain_values")
        charge(count * max(1, len(instance.pools)))
        vectors = [vector for vector in itertools.product(*height_domains)
                   if sum(vector) <= objective_bound]
        height_variables = group(len(vectors))
        pool_indices = {pool.id: index for index, pool in enumerate(instance.pools)}
        for i, buffer in enumerate(instance.buffers):
            if not buffer.size:
                continue
            for choice_index, (pool_id, offset) in enumerate(all_choices[i]):
                pool_index = pool_indices[pool_id]
                for height_variable, vector in zip(height_variables, vectors, strict=True):
                    charge()
                    if offset + buffer.size > vector[pool_index]:
                        clause(-groups[i][choice_index], -height_variable)
    elif any(max((end for _, end in pool.reserved), default=0) > caps[pool.id]
             for pool in instance.pools):
        clause()
    return Encoding(planner.instance_digest(instance), objective_bound, tuple(caps.items()),
                    tuple(all_choices), tuple(groups), tuple(vectors), tuple(clauses),
                    next_variable - 1, work)


def assignment_for_placement(instance: planner.Instance, encoding: Encoding,
                             placement: object) -> tuple[int, ...]:
    """Construct the completeness witness, including exact attained pool heights."""
    instance = _snapshot(instance)
    if encoding.instance_digest != planner.instance_digest(instance):
        raise CertificateError("encoding belongs to a different instance")
    findings = planner.check_placement(instance, placement)
    if findings:
        raise CertificateError("invalid placement: " + "; ".join(findings))
    if not isinstance(placement, list):
        raise CertificateError("placement must be a list")
    heights = planner.pool_heights(instance, placement)
    if any(heights[pool] > cap for pool, cap in encoding.pool_limits):
        raise CertificateError("placement exceeds encoded pool limits")
    if encoding.objective_bound is not None and sum(heights.values()) > encoding.objective_bound:
        raise CertificateError("placement exceeds encoded objective")
    selected = encoding._selection(instance, {row["id"]: row for row in placement}, heights)
    return tuple(variable if variable in selected else -variable
                 for variable in range(1, encoding.variable_count + 1))


def decode_assignment(instance: planner.Instance, encoding: Encoding,
                      literals: list[int]) -> planner.Placement:
    """Decode an untrusted SAT witness and independently check its actual layout."""
    instance = _snapshot(instance)
    if encoding.instance_digest != planner.instance_digest(instance):
        raise CertificateError("encoding belongs to a different instance")
    values: dict[int, bool] = {}
    for literal in literals:
        if type(literal) is not int or not 0 < abs(literal) <= encoding.variable_count:
            raise CertificateError("SAT assignment contains an invalid literal")
        positive = literal > 0
        if values.setdefault(abs(literal), positive) != positive:
            raise CertificateError("SAT assignment contradicts itself")
    # All keys lie in 1..variable_count, so the number of distinct keys suffices.
    if type(encoding.variable_count) is not int or len(values) != encoding.variable_count:
        raise CertificateError("SAT assignment is incomplete")
    if any(not any(values[abs(literal)] == (literal > 0) for literal in clause)
           for clause in encoding.clauses):
        raise CertificateError("SAT assignment does not satisfy the encoded clauses")
    placement = []
    for i, buffer in enumerate(instance.buffers):
        selected = [j for j, variable in enumerate(encoding.groups[i]) if values[variable]]
        if len(selected) != 1:
            raise CertificateError("SAT assignment does not choose exactly one position")
        pool_id, offset = encoding._position(buffer, i, selected[0], values)
        placement.append({"id": buffer.id, "pool": pool_id, "offset": offset})
    findings = planner.check_placement(instance, placement)
    heights = planner.pool_heights(instance, placement) if not findings else {}
    if findings or any(heights[p] > cap for p, cap in encoding.pool_limits):
        raise CertificateError("decoded candidate failed independent placement validation")
    if encoding.objective_bound is not None and sum(heights.values()) > encoding.objective_bound:
        raise CertificateError("decoded candidate exceeds the actual objective")
    return placement


def run_process(command: list[str], directory: Path, log: str, *, timeout: int,
                file_limit: int) -> subprocess.CompletedProcess[str]:
    """Bound native solver/checker memory, output file size, CPU, and wall time."""
    limiter = shutil.which("prlimit")
    if limiter is None:
        raise CertificateError("prlimit is required for bounded optional external work")
    args = [limiter, "--as=1073741824", f"--fsize={file_limit}", f"--cpu={timeout}", "--", *command]
    # A file bounds output too: capture_output would let a failing external tool
    # allocate unlimited Python memory before its resource limit takes effect.
    path = directory / log
    with path.open("wb") as output:
        completed = subprocess.run(args, cwd=directory, stdout=output, stderr=subprocess.STDOUT,
                                   check=False, timeout=timeout + 2)
    with path.open("rb") as stream:
        data = stream.read(file_limit + 1)
    if len(data) > file_limit:
        raise EncodingLimit("external log exceeds bounded output size")
    return subprocess.CompletedProcess(command, completed.returncode,
                                       data.decode("utf-8", errors="replace"), "")


class _Process(Protocol):
    def __call__(self, command: list[str], directory: Path, log: str, *, timeout: int,
                 file_limit: int) -> subprocess.CompletedProcess[str]: ...


def _digest(path: Path) -> str:
    if not path.is_file():
        raise CertificateError(f"expected regular file: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class Backend:
    """Native execution and provenance supplied by the embedding application.

    Callbacks run only after the optional query passes validation. The tools
    and source_identity callbacks must recompute their records on each call.
    """

    workspace: Callable[[], Path]
    tools: Callable[[], dict[str, Any]]
    source_identity: Callable[[], dict[str, str]]
    process: _Process = run_process
    assumptions: tuple[str, ...] = ()

    @classmethod
    def from_executables(cls, output: Path, *, checker: Path, producer: Path | None = None) -> Self:
        """Use caller-selected native binaries. No tools are downloaded or built."""
        output = output.resolve()
        paths = {"checker": checker.resolve()}
        if producer is not None:
            paths["producer"] = producer.resolve()

        def tools() -> dict[str, Any]:
            return {"checker_endpoint": "caller-supplied native LRAT checker",
                    "executables": {name: {"path": str(path), "sha256": _digest(path)}
                                    for name, path in paths.items()}}

        def source_identity() -> dict[str, str]:
            return {f"arenaplan/{path.name}": _digest(path)
                    for path in (Path(__file__), Path(__file__).with_name("_bitcnf.py"),
                                 Path(planner.__file__))}

        return cls(workspace=lambda: output, tools=tools, source_identity=source_identity)


def _certify(instance: planner.Instance, retained: planner.Placement | None,
             heights: dict[str, int] | None, bound: int | None, caps: dict[str, int],
             backend: Backend, *, digest: str,
             certificate_path: Path | None = None, limits: Limits = DEFAULT_LIMITS,
             conflict_budget: int = 10000, timeout: int = 30,
             input_sha256: dict[str, str] | None = None,
             certificate_bytes: bytes | None = None,
             encoding: Encoding | None = None,
             identity: dict[str, Any] | None = None,
             dimacs: bytes | None = None,
             toolchain: dict[str, Any] | None = None,
             source_id: dict[str, str] | None = None) -> dict[str, Any]:
    objective: dict[str, Any] = {"metric": "sum-pool-extents-in-bytes", "pool_limits": caps,
                                 "strictly_better_query_bound": bound}
    base_evidence: dict[str, Any] = {
        "status": "unknown", "certificate_status": "unknown",
        "scope": evidence_scope(),
        "instance_digest": digest, "encoding_version": ENCODING_VERSION,
        "objective": objective,
        "limits": asdict(limits), "conflict_budget": conflict_budget, "timeout_seconds": timeout,
        "assumptions": [*instance.assumptions,
                        "Caller size, alias and coexistence facts are sound.",
                        "Python domain extraction and DIMACS emission implement the finite encoding.",
                        "The supplied native checker and its runtime correctly verify binary LRAT.",
                        "No instance LRAT certificate is replayed by the Rocq kernel.",
                        *backend.assumptions],
    }
    if retained is not None:
        base_evidence.update(status="checked feasible", pool_heights=heights)
    result: dict[str, Any] = {"placement": retained, "evidence": base_evidence,
                              "input_sha256": dict(input_sha256 or {})}
    try:
        if encoding is None:
            encoding = encode(instance, objective_bound=bound, pool_limits=caps, limits=limits)
        if identity is None or dimacs is None:
            identity, dimacs = encoding.identity_and_dimacs()
        if source_id is None:
            source_id = backend.source_identity()
        if toolchain is None:
            toolchain = backend.tools()
        base_evidence.update(encoding_version=encoding.version, encoding_sha256=identity["encoding_sha256"],
                             cnf_sha256=identity["cnf_sha256"],
                             variables=encoding.variable_count, clauses=len(encoding.clauses),
                             encoding_work=encoding.work, source_sha256=source_id,
                             toolchain=toolchain)
        output = backend.workspace().resolve()
        output.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix=identity["encoding_sha256"][:12] + "-", dir=output))
        cnf_path, lrat_path = directory / "instance.cnf", directory / "proof.lrat"
        cnf_path.write_bytes(dimacs)
        del dimacs
        (directory / "encoding.json").write_bytes(_json(identity))
        base_evidence["artifacts"] = {"directory": str(directory), "cnf": str(cnf_path),
                                      "lrat": str(lrat_path)}
        if certificate_bytes is not None:
            if len(certificate_bytes) > limits.max_certificate_bytes:
                raise EncodingLimit("supplied certificate exceeds max_certificate_bytes")
            lrat_path.write_bytes(certificate_bytes)
        elif certificate_path is not None:
            if certificate_path.stat().st_size > limits.max_certificate_bytes:
                raise EncodingLimit("supplied certificate exceeds max_certificate_bytes")
            with certificate_path.open("rb") as stream:
                certificate = stream.read(limits.max_certificate_bytes + 1)
            if len(certificate) > limits.max_certificate_bytes:
                raise EncodingLimit("supplied certificate grew beyond its byte budget")
            lrat_path.write_bytes(certificate)
        else:
            if "producer" not in toolchain["executables"]:
                raise CertificateError("supply a producer or an LRAT certificate")
            producer = toolchain["executables"]["producer"]["path"]
            command = [producer, "-q", "--lrat", "-c", str(conflict_budget), str(cnf_path), str(lrat_path)]
            solved = backend.process(command, directory, "producer.log", timeout=timeout,
                                     file_limit=limits.max_certificate_bytes)
            base_evidence["producer_returncode"] = solved.returncode
            if solved.returncode == 10 and "s SATISFIABLE" in solved.stdout.splitlines():
                literals = [int(word) for line in solved.stdout.splitlines() if line.startswith("v ")
                            for word in line[2:].split() if word != "0"]
                result["counterexample"] = decode_assignment(instance, encoding, literals)
                base_evidence["reason"] = "independently checked satisfying layout refutes the requested bound"
                if retained is None:
                    result["placement"] = result["counterexample"]
                    base_evidence["status"] = "checked feasible"
                    base_evidence["pool_heights"] = planner.pool_heights(instance, result["placement"])
                return result
            if solved.returncode != 20 or "s UNSATISFIABLE" not in solved.stdout.splitlines():
                base_evidence["reason"] = "producer stopped without a certificate; infeasibility is unknown"
                return result
        if lrat_path.stat().st_size > limits.max_certificate_bytes:
            raise EncodingLimit("produced certificate exceeds max_certificate_bytes")
        base_evidence["certificate_sha256"] = _digest(lrat_path)
        # Recompute CNF after external work; producer mutation cannot change the
        # formula whose identity and placement encoding this receipt certifies.
        if _digest(cnf_path) != identity["cnf_sha256"]:
            raise CertificateError("producer changed the encoded formula")
        if backend.tools() != toolchain:
            raise CertificateError("toolchain build receipt changed during external work")
        checker = toolchain["executables"]["checker"]["path"]
        checked = backend.process([checker, str(cnf_path), str(lrat_path)], directory, "checker.log",
                                  timeout=timeout, file_limit=limits.max_certificate_bytes)
        base_evidence["checker_returncode"] = checked.returncode
        base_evidence["checker_output"] = checked.stdout[:4096]
        if checked.returncode != 0 or checked.stdout.splitlines() != ["s VERIFIED UNSAT"]:
            base_evidence["reason"] = "external LRAT checker rejected the certificate"
            return result
        if (_digest(cnf_path) != identity["cnf_sha256"] or
                _digest(lrat_path) != base_evidence["certificate_sha256"]):
            raise CertificateError("checker input changed during verification")
        if backend.tools() != toolchain or backend.source_identity() != base_evidence["source_sha256"]:
            raise CertificateError("toolchain or implementation sources changed during verification")
        checked_evidence = {**base_evidence,
                            "status": "checked optimal" if retained is not None else "checked infeasible",
                            "certificate_status": "checked LRAT refutation",
                            "proof_endpoint": toolchain["checker_endpoint"]}
        (directory / "receipt.json").write_bytes(_json({**result, "evidence": checked_evidence}))
        result["evidence"] = checked_evidence
    except (ValueError, OSError, OverflowError, subprocess.SubprocessError, KeyError, TypeError) as error:
        base_evidence["reason"] = str(error)
    return result


def certify(instance: planner.Instance, candidate: object, backend: Backend, *,
            certificate_path: Path | None = None, pool_limits: dict[str, int] | None = None,
            limits: Limits = DEFAULT_LIMITS, conflict_budget: int = 10000,
            timeout: int = 30, input_sha256: dict[str, str] | None = None,
            certificate_bytes: bytes | None = None) -> dict[str, Any]:
    """Keep checked feasibility while asking the native LRAT checker about optimality.

    None asks pure feasibility of the given pools; a supplied candidate asks to
    refute every strictly smaller SUM of extents. A supplied LRAT file bypasses
    search but never encoding regeneration or independent certificate checking.
    SAT counterexamples are decoded and independently checked, never deployed.
    """
    instance = _snapshot(instance)
    if certificate_bytes is not None and certificate_path is not None:
        raise CertificateError("supply certificate bytes or a path, not both")
    _number(conflict_budget, "conflict_budget")
    _number(timeout, "timeout", 1)
    caps = _pool_limits(instance, pool_limits)
    digest = planner._digest(instance)
    retained = None
    heights = None
    bound = None
    if candidate is not None:
        rows: planner.Placement = []
        findings = planner._check_placement(instance, candidate, canonical=rows)
        if findings:
            return {"placement": None, "evidence": {
                "status": "unknown", "certificate_status": "unknown",
                "scope": evidence_scope(),
                "instance_digest": digest, "encoding_version": ENCODING_VERSION,
                "objective": {"metric": "sum-pool-extents-in-bytes", "pool_limits": caps,
                              "strictly_better_query_bound": None},
                "limits": asdict(limits), "conflict_budget": conflict_budget, "timeout_seconds": timeout,
                "assumptions": [*instance.assumptions,
                                "Caller size, alias and coexistence facts are sound.",
                                "Python domain extraction and DIMACS emission implement the finite encoding.",
                                "The supplied native checker and its runtime correctly verify binary LRAT.",
                                "No instance LRAT certificate is replayed by the Rocq kernel.",
                                *backend.assumptions],
                "findings": findings, "reason": "invalid candidate refused before optional work"},
                "input_sha256": dict(input_sha256 or {})}
        retained = rows
        heights = planner._extents(instance, retained)
        if any(heights[pool] > cap for pool, cap in caps.items()):
            raise CertificateError("candidate exceeds specified pool limits")
        bound = sum(heights.values()) - 1
    return _certify(instance, retained, heights, bound, caps, backend, digest=digest,
                    certificate_path=certificate_path, limits=limits,
                    conflict_budget=conflict_budget, timeout=timeout,
                    input_sha256=input_sha256, certificate_bytes=certificate_bytes)


def replay(instance: planner.Instance, report: object, backend: Backend, *,
           limits: Limits = DEFAULT_LIMITS, timeout: int = 30,
           input_sha256: dict[str, str] | None = None) -> dict[str, Any]:
    """Regenerate the query and recheck the recorded LRAT bytes with the supplied checker."""
    try:
        return _replay(instance, report, backend, limits=limits, timeout=timeout, input_sha256=input_sha256)
    except CertificateError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as error:
        raise CertificateError(f"malformed certificate receipt: {error}") from error


def _replay(instance: planner.Instance, report: object, backend: Backend, *,
            limits: Limits, timeout: int, input_sha256: dict[str, str] | None) -> dict[str, Any]:
    if not isinstance(report, dict) or not isinstance(report.get("evidence"), dict):
        raise CertificateError("expected a complete certificate result")
    evidence = report["evidence"]
    # Canonical bytes distinguish JSON false from 0, unlike Python dict equality.
    if _json(evidence.get("scope")) != _json(evidence_scope()):
        raise CertificateError("receipt must retain the fixed non-admission evidence scope")
    if evidence.get("status") not in {"checked optimal", "checked infeasible"}:
        raise CertificateError("result contains no checked optimality or infeasibility claim")
    if (evidence.get("certificate_status") != "checked LRAT refutation" or
            type(evidence.get("checker_returncode")) is not int or evidence["checker_returncode"] != 0 or
            not isinstance(evidence.get("checker_output"), str) or
            evidence["checker_output"].splitlines() != ["s VERIFIED UNSAT"]):
        raise CertificateError("receipt does not record successful native LRAT acceptance")
    instance = _snapshot(instance)
    digest = planner._digest(instance)
    if evidence.get("instance_digest") != digest:
        raise CertificateError("instance digest mismatch")
    source_id = backend.source_identity()
    if evidence.get("source_sha256") != source_id:
        raise CertificateError("encoding or checker source changed")
    # A receipt cannot enlarge the caller's replay budget.
    recorded = evidence["limits"]
    caller_limits = asdict(limits)
    if not isinstance(recorded, dict) or recorded.keys() != caller_limits.keys():
        raise CertificateError("incomplete or unrecognized encoding limits")
    limits = Limits(**{name: min(_number(recorded[name], name, 1), _number(cap, name, 1))
                       for name, cap in caller_limits.items()})
    timeout = min(_number(evidence["timeout_seconds"], "timeout_seconds", 1), _number(timeout, "timeout", 1))
    candidate = report["placement"]
    if evidence["status"] == "checked infeasible" and (
            candidate is not None or evidence.get("pool_heights") is not None):
        raise CertificateError("infeasibility receipt carries a placement or pool heights")
    if evidence["status"] == "checked optimal" and candidate is None:
        raise CertificateError("optimality receipt is missing its feasible witness")
    retained: planner.Placement | None = None
    heights: dict[str, int] | None = None
    if candidate is not None:
        canonical: planner.Placement = []
        findings = planner._check_placement(instance, candidate, canonical=canonical)
        if findings:
            raise CertificateError("receipt candidate failed independent validation")
        retained = canonical
        heights = planner._extents(instance, retained)
    bound = sum(heights.values()) - 1 if heights is not None else None
    caps = _pool_limits(instance, evidence["objective"]["pool_limits"])
    expected_objective = {"metric": "sum-pool-extents-in-bytes", "pool_limits": caps,
                          "strictly_better_query_bound": bound}
    if _json(evidence["objective"]) != _json(expected_objective):
        raise CertificateError("objective does not match the candidate")
    if heights is not None:
        if _json(evidence.get("pool_heights")) != _json(heights):
            raise CertificateError("recorded pool heights do not match the independently checked candidate")
        if any(heights[pool] > cap for pool, cap in caps.items()):
            raise CertificateError("candidate exceeds specified pool limits")
    encoding = encode(instance, objective_bound=bound, pool_limits=caps, limits=limits)
    if evidence.get("encoding_version") != encoding.version:
        raise CertificateError("unsupported encoding version")
    identity, dimacs = encoding.identity_and_dimacs()
    if any(evidence.get(key) != identity[key] for key in ("encoding_sha256", "cnf_sha256")):
        raise CertificateError("encoded formula or binding mismatch")
    toolchain = backend.tools()
    if (_json(evidence.get("toolchain")) != _json(toolchain) or
            evidence.get("proof_endpoint") != toolchain["checker_endpoint"]):
        raise CertificateError("receipt checker provenance differs from the checked native toolchain")
    path = Path(evidence["artifacts"]["lrat"]).resolve()
    if not path.is_relative_to(backend.workspace().resolve()) or not path.is_file():
        raise CertificateError("expected a certificate file in the selected workspace")
    if path.stat().st_size > limits.max_certificate_bytes:
        raise CertificateError("certificate exceeds byte budget")
    with path.open("rb") as stream:
        data = stream.read(limits.max_certificate_bytes + 1)
    if len(data) > limits.max_certificate_bytes or _sha(data) != evidence["certificate_sha256"]:
        raise CertificateError("certificate bytes changed")
    # Pass the exact proof bytes that matched the receipt, even if the file changes.
    return _certify(instance, retained, heights, bound, caps, backend, digest=digest,
                    certificate_bytes=data, limits=limits, timeout=timeout,
                    input_sha256=input_sha256, encoding=encoding, identity=identity,
                    dimacs=dimacs, toolchain=toolchain, source_id=source_id)
