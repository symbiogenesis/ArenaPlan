# SPDX-License-Identifier: Apache-2.0
"""Offline structured DSA conversion and independent placement checks."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import arenaplan as ap
from benchmarks import pypto


def capture():
    """Synthetic PyPTO-shaped fixture. Non-dense IDs and intentionally repeated names."""
    buffers = [{"id": i, "name": "x", "alignment": 4, "size": 4,
                "live_intervals": [{"lower": t, "upper": t + 1}], "allowed_pools": [p]}
               for i, t, p in ((9, 0, 2), (1, 1, 2), (5, 2, 2), (6, 1, 3))]
    problem = {
        "pools": [{"id": 2, "name": "Mat", "capacity": 12, "reserved_ranges": [{"begin": 0, "end": 4}]},
                  {"id": 3, "name": "Left", "capacity": 4, "reserved_ranges": []}],
        "buffers": buffers,
        "constraints": {"temporal_exclusions": [], "pinned_allocations": [], "colocations": [],
                        "separations": [{"first": 1, "second": 5, "reasons": ["cross_pipe"]}]},
        "objective": {"aggregation": "lexicographic", "terms": ["capacity_overflow", "reuse_cost"]},
        "cost_model": {"reuse_penalties": [{"first": 9, "second": 1, "cost": 1, "reason": "pipeline_serialization"}]},
        "pypto_structure": {"alias_classes": [], "pipeline_groups": []},
    }
    return {"schema_version": 1, "instance": "synthetic", "profile": "pypto_research_v1",
            "metadata": {"dsa_rp_edge_policy": "hard_v1"}, "problem": problem}


class TestPypto(unittest.TestCase):
    def test_hard_geometry_and_explicit_objective_projection(self):
        raw = capture()
        case = pypto._geometry(raw, "fixture")
        self.assertEqual(raw, capture())
        self.assertEqual(case.omitted_penalties, 1)
        self.assertNotIn("cost_model", case.document["problem"])
        self.assertEqual(case.document["problem"]["objective"], pypto.PEAK)
        self.assertEqual(case.instance.conflicts, (("1", "5"),))
        self.assertEqual(case.instance.buffers[1].intervals, ((1, 2),))
        self.assertEqual(case.instance.pools[0].reserved, ((0, 4),))
        self.assertEqual(case.instance.buffers[1].alignment, 4)
        rows = ap.solve(case.instance, auto=True)["placement"]
        self.assertEqual(ap.pool_heights(case.instance, rows), {"2": 12, "3": 4})

    def test_unsupported_fields_and_incomplete_corpus_are_refused(self):
        doc = capture()
        for key in ("colocations", "temporal_exclusions", "pinned_allocations", "no_partial_overlaps"):
            with self.subTest(key=key), patch.dict(doc["problem"]["constraints"], {key: [{}]}):
                with self.assertRaises(ap.UnsupportedError):
                    pypto._geometry(doc, "fixture")
        with patch.dict(doc["metadata"], dsa_rp_edge_policy="soft_v1"), self.assertRaises(ap.UnsupportedError):
            pypto._geometry(doc, "fixture")
        with patch.dict(doc["problem"]["pools"][0], id=True), self.assertRaises(ValueError):
            pypto._geometry(doc, "fixture")
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "complete PyPTO"):
            pypto._pypto(Path(tmp))

    def test_native_response_cannot_supply_invalid_addresses_or_totals(self):
        case = pypto._geometry(capture(), "fixture")
        solution = {"instance": "synthetic", "profile": "pypto_research_v1", "schema_version": 1,
                    "metadata": {"solver": "local-search"},
                    "placements": [{"buffer": 1, "pool": 2, "offset": 4},
                                   {"buffer": 6, "pool": 3, "offset": 0},
                                   {"buffer": 9, "pool": 2, "offset": 4},
                                   {"buffer": 5, "pool": 2, "offset": 8}]}
        info = {"instance": "synthetic", "status": "feasible", "solver": "local-search",
                "objective_terms": ["total_peak", "max_peak"], "total_peak": 16}

        def respond(cmd, *, cwd, **kwargs):
            self.assertEqual(json.loads(Path(cwd, "input.json").read_bytes()), case.document)
            Path(cwd, "solution.json").write_text(json.dumps(solution), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(info).encode())

        def external():
            return pypto._external(case, Path("fake"), "local-search", 20, 0)

        with patch.object(subprocess, "run", side_effect=respond):
            self.assertEqual(external()["heights"], {"2": 12, "3": 4})
            for change in ({"offset": 4}, {"offset": 0}, {"buffer": 1}, {"pool": True}):
                with self.subTest(change=change), patch.dict(solution["placements"][-1], change):
                    self.assertEqual(external()["status"], "rejected")
            with patch.dict(info, total_peak=15):
                self.assertEqual(external()["status"], "rejected")
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("fake", 1)):
            self.assertEqual(external()["status"], "timeout")

    def test_digest_and_saved_offsets_are_checked(self):
        cases = [pypto._geometry(capture(), "fixture")]
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            pypto.measure(cases, 100, Path(__file__), "0" * 64, ["local-search"], 20, 0)
        report = pypto.measure(cases, 100, None, None, [], 20, 0)
        self.assertIn("ArenaPlan | 1 | 1", pypto.render(report, cases))
        with tempfile.TemporaryDirectory() as directory:
            for name in ("data.json", "data.json.gz"):
                path = Path(directory, name)
                pypto._write(path, report)
                self.assertEqual(pypto._read(path), report)
        saved = report["cases"][0]
        with patch.dict(saved, omitted_reuse_penalties=0), self.assertRaises(ValueError):
            pypto.render(report, cases)
        run = saved["runs"]["ArenaPlan"]
        for edit in ({"work": 101}, {"work": True}, {"work": 0}, {"elapsed_ns": -1}):
            with patch.dict(run, edit), self.assertRaises(ValueError):
                pypto.render(report, cases)
        with patch.dict(run, status="unknown"), self.assertRaises(ValueError):
            pypto.render(report, cases)
        run["placement"][0]["offset"] = 0
        with self.assertRaises(ValueError):
            pypto.render(report, cases)

    def test_demand_overflow_requires_a_replayable_global_proof(self):
        raw = capture()
        raw["problem"]["pools"][0]["capacity"] = 8
        cases = [pypto._geometry(raw, "fixture")]
        report = pypto.measure(cases, 100, None, None, [], 20, 0)
        self.assertIn("checked infeasible 1", pypto.render(report, cases))
        evidence = report["cases"][0]["runs"]["ArenaPlan"]["proof"]
        self.assertEqual(evidence["certificate"]["method"], "independent-demand-overflow")
        evidence["instance_digest"] = "0" * 64
        with self.assertRaises(ValueError):
            pypto.render(report, cases)

    def test_standard_dsa_keeps_half_open_times_and_original_ids(self):
        cases = pypto._challenging()
        self.assertEqual(len(cases), 11)
        for case in cases:
            for row, b in zip(case.document["problem"]["buffers"], case.instance.buffers, strict=True):
                self.assertEqual((row["name"], row["size"]), (b.id, b.size))
                self.assertEqual(row["live_intervals"], [{"lower": b.intervals[0][0], "upper": b.intervals[0][1]}])
