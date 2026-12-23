# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Optional idealloc bridge. Callers supply a separately built, pinned executable."""

import copy
import hashlib
import os
import subprocess
import tempfile
import time
from dataclasses import asdict
from math import gcd, lcm
from pathlib import Path
from typing import Any

from arenaplan import _corpus
from arenaplan import core as planner

MAX_OBJECTS = 4096
MAX_TOTAL_SIZE = (1 << 31) - 1
BRIDGE = Path(__file__).resolve().parent / "native/idealloc/bridge.rs"


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _protocol(instance: planner.Instance) -> tuple[planner.Instance, int]:
    """Validate the original byte quantities before converting to job units."""
    instance = planner.parse_instance(asdict(instance))
    if len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts:
        raise planner.UnsupportedError("idealloc requires one unreserved pool and interval-only conflicts")
    if not 1 <= len(instance.buffers) <= MAX_OBJECTS:
        raise planner.UnsupportedError(f"idealloc requires 1..{MAX_OBJECTS} buffers")
    for buffer in instance.buffers:
        if (buffer.size == 0 or len(buffer.intervals) != 1
                or buffer.fixed_offset is not None or buffer.alias_of is not None):
            raise planner.UnsupportedError("idealloc requires positive single-interval buffers without fixed offsets or aliases")
    if sum(b.size for b in instance.buffers) > MAX_TOTAL_SIZE:
        raise planner.UnsupportedError("idealloc adapter's reviewed numerical range exceeded")
    # Test divisibility before computing the LCM so even adversarial
    # alignments cannot produce an unbounded product. The smallest valid
    # unit preserves byte-for-byte inputs for unit-aligned instances.
    divisor = gcd(*(b.size for b in instance.buffers))
    if any(divisor % b.alignment for b in instance.buffers):
        raise planner.UnsupportedError("idealloc requires every size to be a multiple of every alignment")
    return instance, lcm(*(b.alignment for b in instance.buffers))


def supported(instance: planner.Instance) -> planner.Instance:
    """Return the validated instance in bytes, retaining every alignment."""
    return _protocol(instance)[0]


def encode_jobs(instance: planner.Instance) -> str:
    """[start,end) becomes (2*rank(start),2*rank(end)) over discrete open time.

Every nonempty interval has an interior point. Strict endpoint ordering and
equality are preserved, hence so is pairwise coexistence, including adjacency.
Sizes use the least common multiple of the alignments as one job unit.
"""
    return _encode(*_protocol(instance))


def _encode(instance: planner.Instance, unit: int) -> str:
    points = sorted({point for b in instance.buffers for point in b.intervals[0]})
    rank = {point: index * 2 for index, point in enumerate(points)}
    return "".join(f"{b.size // unit}\t{rank[b.intervals[0][0]]}\t{rank[b.intervals[0][1]]}\n"
                   for b in instance.buffers)


def decode_jobs(instance: planner.Instance, text: str) -> planner.Placement:
    """Restore identities and exact byte offsets before placement checking."""
    instance, unit = _protocol(instance)
    rows: dict[int, int] = {}
    for line in text.splitlines():
        values = line.split("\t")
        if len(values) != 2 or any(not value.isascii() or not value.isdecimal() for value in values):
            raise ValueError("malformed idealloc result row")
        index, offset = map(int, values)
        if index in rows or not 0 <= index < len(instance.buffers):
            raise ValueError("duplicate or unknown idealloc identity")
        if offset > planner.MAX_INTEGER // unit:
            raise ValueError("idealloc byte offset exceeds the planner's integer range")
        rows[index] = offset * unit
    if set(rows) != set(range(len(instance.buffers))):
        raise ValueError("missing idealloc identity")
    return [{"id": b.id, "pool": instance.pools[0].id, "offset": rows[index]}
            for index, b in enumerate(instance.buffers)]


def greedy_candidate(instance: planner.Instance) -> planner.Placement:
    """Authored deterministic size-descending first fit, no exact-optimality claim."""
    instance = supported(instance)
    placed: list[tuple[planner.Buffer, int]] = []
    for buffer in sorted(instance.buffers, key=lambda b: (-b.size, b.id)):
        start, end = buffer.intervals[0]
        occupied = sorted((offset, offset + other.size) for other, offset in placed
                          if start < other.intervals[0][1] and other.intervals[0][0] < end)
        offset = 0
        for left, right in occupied:
            if offset + buffer.size <= left:
                break
            offset = max(offset, right)
        placed.append((buffer, offset))
    return [{"id": b.id, "pool": instance.pools[0].id, "offset": offset}
            for b, offset in placed]


def separate_baseline(instance: planner.Instance) -> planner.Placement:
    return _corpus.separate_baseline(supported(instance))


class IdeallocCandidate:
    """A subprocess candidate with explicit timeout and full rejection diagnostics."""

    def __init__(self, executable: Path, executable_sha256: str, output: Path,
                 *, timeout: float = 30, iterations: int = 1) -> None:
        if (type(timeout) not in (float, int) or not 0 < timeout <= 300
                or type(iterations) is not int or not 1 <= iterations <= 100):
            raise ValueError("invalid idealloc process limits")
        self.executable = executable.resolve()
        self.executable_sha256 = executable_sha256
        self.output = output.resolve()
        self.timeout = timeout
        self.iterations = iterations
        self.last_evidence: dict[str, Any] = {}

    def __call__(self, instance: planner.Instance) -> planner.Placement:
        self.last_evidence = {"status": "unsupported", "stochastic_search": True,
                              "timeout_seconds": self.timeout, "iterations": self.iterations}
        try:
            return self._invoke(instance)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.last_evidence.update(status="rejected/unsupported", reason=str(error))
            raise

    def _invoke(self, instance: planner.Instance) -> planner.Placement:
        instance, unit = _protocol(instance)
        self.last_evidence["unit_bytes"] = unit
        encoded = _encode(instance, unit)
        if _digest(self.executable) != self.executable_sha256:
            raise ValueError("idealloc executable identity changed")
        self.output.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=self.output) as temporary:
            directory = Path(temporary)
            source, result, log = directory / "input.tsv", directory / "output.tsv", directory / "run.log"
            source.write_text(encoded, encoding="utf-8", newline="")
            begin = time.perf_counter()
            command = [str(self.executable), str(source), str(result), str(self.iterations)]
            # One upstream Rayon thread limits the large per-thread stack reservation.
            with log.open("w", encoding="utf-8", newline="") as stream:
                done = subprocess.run(command, cwd=directory, env=dict(os.environ, RAYON_NUM_THREADS="1"),
                                      stdout=stream, stderr=subprocess.STDOUT, check=False, timeout=self.timeout)
            self.last_evidence.update(status="candidate returned", seconds=time.perf_counter() - begin,
                                      returncode=done.returncode, input_sha256=_digest(source),
                                      log_sha256=_digest(log), executable_sha256=self.executable_sha256)
            if done.returncode or _digest(self.executable) != self.executable_sha256:
                raise ValueError("idealloc process failed or executable identity changed")
            if not result.is_file() or result.is_symlink() or result.stat().st_size > MAX_OBJECTS * 64:
                raise ValueError("idealloc result exceeds protocol bound")
            candidate = decode_jobs(instance, result.read_text(encoding="utf-8"))
            self.last_evidence["output_sha256"] = _digest(result)
            findings = planner.check_placement(instance, candidate)
            self.last_evidence.update(status="checked candidate" if not findings else "rejected candidate", findings=findings)
            if findings:
                raise ValueError("idealloc candidate violates original portable instance")
            self.last_evidence["pool_heights"] = planner.pool_heights(instance, candidate)
            return candidate


def comparison_corpus() -> list[planner.Instance]:
    """Use the same synthetic traces as ArenaPlan's two-stack report."""
    return _corpus.comparison_corpus()


def compare(executable: Path, executable_sha256: str, output: Path, *,
            timeout: float = 30, iterations: int = 1) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for instance in comparison_corpus():
        events: dict[int, int] = {}
        for buffer in instance.buffers:
            start, end = buffer.intervals[0]
            events[start] = events.get(start, 0) + buffer.size
            events[end] = events.get(end, 0) - buffer.size
        live = peak = 0
        for point in sorted(events):
            live += events[point]
            peak = max(peak, live)
        baseline = separate_baseline(instance)
        begin = time.perf_counter()
        greedy = planner.plan(instance, baseline, candidates=(greedy_candidate,))
        greedy_seconds = time.perf_counter() - begin
        candidate = IdeallocCandidate(executable, executable_sha256, output, timeout=timeout, iterations=iterations)
        begin = time.perf_counter()
        selected = planner.plan(instance, greedy["placement"], candidates=(candidate,))
        total_seconds = time.perf_counter() - begin
        exact: dict[str, Any] = {"status": "not requested: larger synthetic trace"}
        if len(instance.buffers) <= 4:
            exact = planner.plan(instance, selected["placement"], work_budget=10000,
                                 certify=True, replay_budget=100000)["evidence"]
        corrupted = copy.deepcopy(selected["placement"])
        corrupted[0]["offset"] = instance.pools[0].capacity + 1
        refusal = planner.plan(instance, selected["placement"], candidates=(corrupted,))
        if refusal["placement"] != selected["placement"] or not refusal["evidence"]["rejected"]:
            raise ValueError("corrupted candidate was not rejected with baseline retained")
        results.append({"instance": asdict(instance), "instance_digest": planner.instance_digest(instance),
                        "objects": len(instance.buffers), "separate_span": sum(planner.pool_heights(instance, baseline).values()),
                        "live_load_lower_bound": peak,
                        "greedy_span": sum(planner.pool_heights(instance, greedy["placement"]).values()),
                        "upstream_span": sum(candidate.last_evidence["pool_heights"].values())
                        if "pool_heights" in candidate.last_evidence else None,
                        "selected_span": sum(planner.pool_heights(instance, selected["placement"]).values()),
                        "greedy_seconds": greedy_seconds, "idealloc_and_check_seconds": total_seconds,
                        "candidate": candidate.last_evidence, "selected": selected,
                        "exact_small_instance": exact, "corrupted_candidate_rejected": True})
    failures = [row["instance"]["name"] for row in results if row["candidate"]["status"] != "checked candidate"]
    return {"schema": "arenaplan-idealloc-comparison-v1", "status": "failed" if failures else "passed", "failures": failures,
            "scope": "synthetic interval corpus; host elapsed measurements include independent checks; no target or million-buffer claim",
            "results": results}
