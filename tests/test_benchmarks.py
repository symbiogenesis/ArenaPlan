# SPDX-License-Identifier: Apache-2.0
"""Replay retained decisions without importing optional frameworks."""

import csv
import json
import subprocess
import unittest
from unittest.mock import patch

import arenaplan as ap
from benchmarks import audio, compare


class TestBenchmarks(unittest.TestCase):
    def test_allocation_comparison_covers_the_same_workers_as_the_scorecard(self):
        small = json.loads((compare.HERE / "results.json").read_bytes())
        hard = json.loads((compare.HERE / "challenge.json").read_bytes())
        expected = [(c["name"], c["runs"]["ArenaPlan"][0]["worker_kib"]) for c in small["cases"]]
        expected.extend((c["csv"][0], c["runs"]["ArenaPlan"]["worker_kib"]) for c in hard["cases"])
        with (compare.HERE / "allocations.csv").open(encoding="utf-8", newline="") as stream:
            for row, (name, peak) in zip(csv.DictReader(stream), expected, strict=True):
                self.assertEqual(row["case"], name)
                self.assertEqual(int(row["current_worker_kib"]), peak)
                for field in ("previous_worker_kib", "previous_peak_bytes", "current_peak_bytes"):
                    self.assertGreater(int(row[field]), 0)

    def test_measured_audio_trace_and_runtime_equivalence(self):
        record = json.loads((compare.HERE / "audio.json").read_bytes())
        self.assertEqual(audio.trace(), record)
        instance = ap.parse_instance(record["instance"])
        self.assertEqual(ap.pool_heights(instance, record["baseline"]), {"scratch": 1760})
        selected = record["provenance"]["replayed_placement"]
        self.assertEqual(ap.pool_heights(instance, selected), {"scratch": 960})
        for pattern in (b"\0\0\0\0", b"\x00\x80\xff\x7f", b"\xff\x7f\xff\x7f"):
            block = pattern * audio.FRAMES
            self.assertEqual(audio.process(block, record["baseline"]), audio.process(block, selected))

    def test_exported_residual_trace(self):
        record = json.loads((compare.HERE / "residual.json").read_bytes())
        instance = ap.parse_instance(record["instance"])
        self.assertEqual(record["provenance"]["compared_bytes"], 384)
        self.assertNotEqual(record["placement"], record["baseline"])
        for name in ("baseline", "placement"):
            self.assertEqual(ap.pool_heights(instance, record[name]), {"1": 384})

    def test_retained_measurements_recompute_every_layout_and_gap(self):
        report = json.loads((compare.HERE / "results.json").read_bytes())
        table = compare.render(report)
        self.assertEqual(table, (compare.HERE / "results.md").read_text(encoding="utf-8"))
        self.assertEqual(len(report["cases"]), 7)
        for case in report["cases"]:
            runs = case["runs"]
            self.assertEqual(runs["ArenaPlan"][0]["status"], "checked")
            self.assertEqual(runs["ArenaPlan"][0]["optimality"]["replay_work"], 0)
            if runs["idealloc"][0]["status"] == "checked":
                self.assertEqual(len(runs["idealloc"]), 3)
        case = report["cases"][0]
        with patch.dict(case["runs"]["ArenaPlan"][0], optimality={}):
            with self.assertRaisesRegex(ValueError, "optimality proof"):
                compare.render(report)
        case["runs"]["ArenaPlan"][0]["heights"]["scratch"] += 1
        with self.assertRaisesRegex(ValueError, "heights"):
            compare.render(report)

    def test_timeouts_and_unknown_bounds(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("solver", 1)):
            self.assertEqual(compare.trial("MiniMalloc", {}, {}), {"status": "timeout"})
        buffer = {"id": "root", "size": 1, "allowed_pools": ["a"], "intervals": [[0, 1]]}
        instance = ap.parse_instance({"name": "aliased", "pools": [{"id": "a", "capacity": 1}],
                                      "buffers": [buffer, dict(buffer, id="view", alias_of="root")]})
        self.assertIsNone(compare.live_bound(instance))
