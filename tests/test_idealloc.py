# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Portable protocol fixtures. No native build or network access required."""

import copy
import hashlib
import subprocess
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest.mock import patch

from arenaplan import core as planner
from arenaplan import idealloc as candidates


def model() -> planner.Instance:
    return candidates.comparison_corpus()[1]


def aligned_model() -> planner.Instance:
    raw = asdict(model())
    raw["pools"][0]["capacity"] *= 6
    for buffer, alignment in zip(raw["buffers"], (2, 3, 6), strict=True):
        buffer["size"] *= 6
        buffer["alignment"] = alignment
    return planner.parse_instance(raw)


class TestIdealloc(unittest.TestCase):
    def test_endpoint_conversion_preserves_conflicts(self) -> None:
        raw: dict[str, Any] = {"name": "all-endpoints", "pools": [{"id": "p", "capacity": 100}],
                               "buffers": [{"id": f"{start}:{end}", "size": 1,
                                            "allowed_pools": ["p"], "intervals": [[start, end]]}
                                           for start in (0, 1, 9, 9223372036854775806)
                                           for end in (1, 9, 9223372036854775807) if start < end]}
        instance = planner.parse_instance(raw)
        encoded = [tuple(map(int, line.split("\t"))) for line in candidates.encode_jobs(instance).splitlines()]
        for i, left in enumerate(instance.buffers):
            self.assertTrue(encoded[i][2] - encoded[i][1] >= 2, "nonempty interval lost its interior")
            for j, right in enumerate(instance.buffers):
                original = left.intervals[0][0] < right.intervals[0][1] and right.intervals[0][0] < left.intervals[0][1]
                converted = encoded[i][1] < encoded[j][2] and encoded[j][1] < encoded[i][2]
                self.assertTrue(original == converted, "rank conversion changed coexistence")

    def test_richer_models_are_refused(self) -> None:
        mutations = [
            lambda raw: raw["buffers"][0].update(size=0),
            lambda raw: raw["buffers"][0].update(alignment=3),
            lambda raw: raw["buffers"][0].update(intervals=[[0, 1], [3, 4]]),
            lambda raw: raw["buffers"][0].update(fixed_offset=0),
            lambda raw: raw["buffers"][1].update(alias_of=raw["buffers"][0]["id"]),
            lambda raw: raw.update(conflicts=[[raw["buffers"][0]["id"], raw["buffers"][1]["id"]]]),
            lambda raw: raw["pools"][0].update(reserved=[[0, 1]]),
            lambda raw: raw["pools"].append({"id": "other", "capacity": 100}),
            lambda raw: raw["buffers"][0].update(size=1 << 31, alignment=2),
        ]
        for mutate in mutations:
            raw = asdict(model())
            raw["buffers"] = list(raw["buffers"])
            raw["pools"] = list(raw["pools"])
            mutate(raw)
            instance = planner.parse_instance(raw)
            try:
                candidates.encode_jobs(instance)
            except planner.UnsupportedError:
                continue
            raise AssertionError("a richer instance was silently narrowed")

    def test_exact_size_units_and_byte_helpers(self) -> None:
        # Sizes alone have a larger common divisor than the alignment unit.
        # The unit-aligned instance must still be passed upstream in bytes.
        jobs = "2\t0\t4\n2\t2\t6\n2\t4\t8\n"
        for instance, unit in ((model(), 1), (aligned_model(), 6)):
            self.assertEqual(candidates.supported(instance), instance)
            self.assertEqual(candidates.encode_jobs(instance), jobs)
            placement = candidates.decode_jobs(instance, "2\t0\n0\t0\n1\t2\n")
            self.assertEqual([row["offset"] for row in placement], [0, 2 * unit, 0])
            self.assertEqual(planner.check_placement(instance, placement), [])
            self.assertEqual(candidates.greedy_candidate(instance), placement)
            separate = candidates.separate_baseline(instance)
            self.assertEqual([row["offset"] for row in separate], [0, 2 * unit, 4 * unit])
            self.assertEqual(planner.check_placement(instance, separate), [])

    def test_incompatible_units_and_offset_overflow(self) -> None:
        raw = asdict(aligned_model())
        # The first size satisfies its own alignment but cannot be expressed
        # exactly in the unit needed by the second and third jobs.
        raw["buffers"][0]["size"] = 10
        instance = planner.parse_instance(raw)
        for operation in (candidates.encode_jobs, candidates.greedy_candidate, candidates.separate_baseline):
            with self.assertRaisesRegex(planner.UnsupportedError, "multiple of every alignment"):
                operation(instance)
        with self.assertRaisesRegex(ValueError, "byte offset"):
            candidates.decode_jobs(aligned_model(), f"0\t0\n1\t{planner.MAX_INTEGER // 6 + 1}\n2\t0\n")

    def test_protocol_identity_is_strict(self) -> None:
        instance = model()
        for invalid in ("0\t0\n", "0\t0\n0\t1\n2\t2\n", "0\t0\n1\t2\n9\t4\n",
                        "0\t0\n1\t2\n2\t-1\n", "0\t0\textra\n1\t2\n2\t4\n"):
            try:
                candidates.decode_jobs(instance, invalid)
            except ValueError:
                continue
            raise AssertionError("malformed identity protocol accepted")
        valid = candidates.decode_jobs(instance, "2\t0\n0\t0\n1\t2\n")
        self.assertTrue(not planner.check_placement(instance, valid), "adjacent offsets lost original identity")

    def test_rejected_upstream_retains_baseline(self) -> None:
        instance = model()
        baseline = candidates.separate_baseline(instance)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            executable = output / "fixture-binary"
            executable.write_bytes(b"a fixture, never upstream execution")
            candidate = candidates.IdeallocCandidate(executable, hashlib.sha256(executable.read_bytes()).hexdigest(), output)

            def corrupt(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                Path(command[2]).write_text("0\t0\n1\t0\n2\t0\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)

            with patch.object(candidates.subprocess, "run", side_effect=corrupt):
                result = planner.plan(instance, baseline, candidates=(candidate,))
            self.assertTrue(result["placement"] == baseline, "overlapping upstream candidate displaced baseline")
            self.assertTrue(candidate.last_evidence["findings"], "original-model checker diagnostic lost")
            with patch.object(candidates.subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)):
                result = planner.plan(instance, baseline, candidates=(candidate,))
            self.assertTrue(result["placement"] == baseline and result["evidence"]["rejected"], "timeout lost fallback")
            executable.write_bytes(b"changed")
            with patch.object(candidates.subprocess, "run") as run:
                result = planner.plan(instance, baseline, candidates=(candidate,))
                self.assertTrue(not run.called and result["placement"] == baseline, "changed executable was launched")

    def test_invalid_baseline_stops_optional_work(self) -> None:
        instance = model()
        baseline = candidates.separate_baseline(instance)
        baseline[0]["offset"] = 1000
        with patch.object(candidates, "greedy_candidate") as callback:
            result = planner.plan(instance, baseline, candidates=(callback,))
            self.assertTrue(not callback.called and result["placement"] is None, "candidate ran before valid baseline")

    def test_corpus_candidates_are_checked_and_repeatable(self) -> None:
        for instance in candidates.comparison_corpus():
            before = copy.deepcopy(asdict(instance))
            candidate = candidates.greedy_candidate(instance)
            self.assertTrue(candidate == candidates.greedy_candidate(instance), "local heuristic is nondeterministic")
            self.assertTrue(not planner.check_placement(instance, candidate), "local heuristic placement invalid")
            self.assertTrue(asdict(instance) == before, "local heuristic mutated input")

    def test_accept_checked_proposal(self) -> None:
        self.assertTrue(candidates.BRIDGE.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bridge"
            path.write_bytes(b"fixture")
            candidate = candidates.IdeallocCandidate(
                path, hashlib.sha256(path.read_bytes()).hexdigest(), Path(tmp))

            def valid(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                self.assertEqual(Path(command[1]).read_text(), candidates.encode_jobs(instance))
                Path(command[2]).write_text("2\t0\n0\t0\n1\t2\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)

            for instance, unit in ((model(), 1), (aligned_model(), 6)):
                with patch.object(candidates.subprocess, "run", side_effect=valid):
                    result = planner.plan(instance, candidates.separate_baseline(instance), candidates=(candidate,))
                self.assertEqual(candidate.last_evidence["status"], "checked candidate")
                self.assertEqual(candidate.last_evidence["unit_bytes"], unit)
                self.assertEqual(planner.pool_heights(instance, result["placement"]), {"arena": 4 * unit})

            def out_of_bounds(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                Path(command[2]).write_text("0\t0\n1\t6\n2\t0\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)

            instance = aligned_model()
            baseline = candidates.separate_baseline(instance)
            with patch.object(candidates.subprocess, "run", side_effect=out_of_bounds):
                result = planner.plan(instance, baseline, candidates=(candidate,))
            self.assertEqual(result["placement"], baseline)
            self.assertIn("capacity: buffer-1", candidate.last_evidence["findings"])

    def test_reject_invalid_limits_before_execution(self) -> None:
        for timeout, iterations in [(0, 1), (float("nan"), 1), (10, True), (1, 101), (30, 1.5)]:
            with self.assertRaises(ValueError):
                candidates.IdeallocCandidate(Path("unused"), "", Path("."), timeout=timeout, iterations=iterations)
