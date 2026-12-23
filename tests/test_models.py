# SPDX-License-Identifier: Apache-2.0
"""Offline checks on the captured TFLM planner calls and inference results."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import arenaplan as ap
from benchmarks import models


class TestTFLMModels(unittest.TestCase):
    def test_captured_layouts_outputs_and_lifetimes(self):
        expected = {"hello_world_float": (4, 128), "hello_world_int8": (4, 32),
                    "micro_speech_quantized": (5, 5968), "person_detect": (32, 55296)}
        changed = set()
        for key, digest in models.MODELS.items():
            name = Path(key).stem
            with self.subTest(name=name):
                trace = json.loads((models.HERE / "models" / (name + ".json")).read_bytes())
                source = trace["provenance"]
                self.assertEqual(source["input_sha256"], digest)
                self.assertIn(models.PIN["commit"], source["source"])
                self.assertTrue(source["source"].endswith(key))
                self.assertEqual(source["license"], "Apache-2.0")
                instance = ap.parse_instance(trace["instance"])
                original = trace["baseline"]
                replayed = source["replayed_placement"]
                self.assertEqual((len(instance.buffers), instance.pools[0].capacity), expected[name])
                for rows in original, replayed:
                    self.assertEqual(ap.pool_heights(instance, rows), {"arena": expected[name][1]})
                if original != replayed:
                    changed.add(name)
                self.assertTrue(all(buf.alignment == 16 and buf.size % 16 == 0 for buf in instance.buffers))
                self.assertEqual(source["baseline_outputs_hex"], source["replayed_outputs_hex"])
                self.assertEqual(len(source["baseline_outputs_hex"]), 4)
                self.assertEqual(source["output_bytes_compared"],
                                 sum(len(bytes.fromhex(out)) for out in source["baseline_outputs_hex"]))
        self.assertEqual(changed, {"hello_world_int8", "person_detect"})

    def test_inclusive_endpoints_and_export_order(self):
        rows = [[16, 0, 1, 16], [16, 1, 1, 0], [16, 2, 3, 0]]
        raw, baseline = models._convert("test", rows, 16)
        instance = ap.parse_instance(raw)
        self.assertEqual(instance.buffers[1].intervals, ((1, 2),))
        self.assertEqual(models._export(instance, baseline[::-1]), "32 3\n16 0 1 16\n16 1 1 0\n16 2 3 0\n")
        with self.assertRaisesRegex(ap.PlannerError, "overlap"):
            models._convert("test", [[16, 0, 1, 0], [16, 1, 1, 0]], 16)

    def test_different_outputs_abort_extraction(self):
        first = (["aa"] * 4, [[16, 0, 0, 0]], 16)
        replay = (["aa"] * 3 + ["bb"], [], 0)
        with (patch.object(models, "_require_hash"), patch.object(models, "_run", side_effect=[first, replay]),
              self.assertRaisesRegex(ValueError, "changed output")):
            models.trace(Path("fixture"), Path("upstream"), next(iter(models.MODELS)))
