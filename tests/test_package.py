# SPDX-License-Identifier: Apache-2.0
"""Public API and command-line behavior outside the FreeHold command environment."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import arenaplan
from arenaplan import adapters, cli, resources

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class TestPackage(unittest.TestCase):
    def test_checkout_rejects_older_python_before_loading_planner(self) -> None:
        result = subprocess.run(
            [sys.executable, "-S", "-c", "import sys; sys.version_info = (3, 14, 0); import arenaplan"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImportError: ArenaPlan requires Python 3.15 or newer, found 3.14", result.stderr)

    def test_simple_solve_skips_optional_modules(self) -> None:
        # Start fresh so imports performed by other tests cannot hide eager loads.
        script = """
import sys
from arenaplan.cli import main

status = main(["solve", "--instance", "examples/instance.json", "--certify"])
print(*sorted(name for name in sys.modules if name.startswith("arenaplan.")))
raise SystemExit(status)
"""
        result = subprocess.run([sys.executable, "-S", "-c", script], cwd=ROOT,
                                check=True, capture_output=True, text=True)
        self.assertIn("checked optimal", result.stdout)
        loaded = set(result.stdout.splitlines()[-1].split())
        self.assertIn("arenaplan._search", loaded)
        self.assertIn("arenaplan._holdfast", loaded)
        self.assertFalse(loaded & {"arenaplan.adapters", "arenaplan.idealloc", "arenaplan.contracts",
                                   "arenaplan.resources", "arenaplan.holdfast", "arenaplan._corpus", "arenaplan._packing",
                                   "arenaplan._pool_bounds", "arenaplan._large_intervals"})

    def test_documented_pipeline(self) -> None:
        raw = json.loads((EXAMPLES / "instance.json").read_bytes())
        baseline = json.loads((EXAMPLES / "baseline.json").read_bytes())
        instance = arenaplan.parse_instance(raw)
        result = arenaplan.plan(instance, baseline, candidates=[arenaplan.TwoStackCandidate(max_objects=3)],
                                certify=True)
        self.assertEqual(arenaplan.pool_heights(instance, baseline), {"scratch": 9})
        self.assertEqual(arenaplan.pool_heights(instance, result["placement"]), {"scratch": 7})
        self.assertEqual(arenaplan.verify_evidence(instance, result)["status"], "checked optimal")
        raw["buffers"][0]["intervals"][0][1] = 3
        delayed = arenaplan.parse_instance(raw)
        self.assertTrue(arenaplan.check_placement(delayed, result["placement"]))
        self.assertEqual(arenaplan.verify_evidence(delayed, result)["status"], "unknown")

    def test_module_solve_and_verify(self) -> None:
        cmd = [sys.executable, "-m", "arenaplan"]
        args = ["--instance", str(EXAMPLES / "instance.json"), "--json"]
        solved = subprocess.run([*cmd, "solve", *args, "--certify"], check=True, capture_output=True)
        self.assertEqual(json.loads(solved.stdout)["evidence"]["status"], "checked optimal")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "evidence.json"
            file.write_bytes(solved.stdout)
            verified = subprocess.run([*cmd, "verify", *args, "--evidence", str(file)],
                                      check=True, capture_output=True)
        self.assertEqual(json.loads(verified.stdout)["evidence"]["status"], "checked optimal")

    def test_duplicate_nested_keys_retain_file_identity(self) -> None:
        raw = br'{"nested": [{"a": 1, "\u0061": 2}]}'
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "input.json"
            file.write_bytes(raw)
            inputs = {}
            with self.assertRaisesRegex(ValueError, "duplicate JSON field: a"):
                cli.read_json(file, inputs)
            self.assertEqual(inputs, {str(file): hashlib.sha256(raw).hexdigest()})

    def test_proof_demo_and_unscaled_input(self) -> None:
        report = cli.run(cli.parser().parse_args(["resource-proof"]), {})
        self.assertIn("Take(4194304)", report["holdfast_source"])
        source = resources.demo_resources()
        source["step_bounds"]["complete"] += 10_000_000
        source["reuse_deadline"] += 10_000_000
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "resource.json"
            file.write_text(json.dumps(source), encoding="utf-8")
            args = cli.parser().parse_args(["resource-proof", "--resource-budget", str(file)])
            emitted = cli.run(args, {})["holdfast_source"]
            self.assertIn("Take(4194304)", emitted)
            self.assertIn("sum_ticks(Items(1, 1, 10000004, 2, 2, 1)) <= 10000011", emitted)

    def test_source_inventory(self) -> None:
        package = Path(arenaplan.__file__).resolve().parent
        files = {p.relative_to(package.parent).as_posix() for p in package.rglob("*")
                 if p.suffix in {".py", ".v", ".h", ".c", ".cpp", ".json", ".rs", ".hf"}}
        self.assertEqual(set(cli.source_identity()), files)

    def test_demo_rejects_wrong_download_before_compiling(self) -> None:
        with patch.object(adapters, "urlopen") as fetch, patch.object(adapters.subprocess, "run") as run:
            fetch.return_value.__enter__.return_value.read.return_value = b"changed"
            with self.assertRaisesRegex(ValueError, "content hash mismatch"):
                adapters.tflm_demo()
            run.assert_not_called()

    def test_explicit_demo_directory_keeps_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            with patch.object(adapters, "urlopen") as fetch, patch.object(adapters.subprocess, "run") as run:
                metadata = json.loads((Path(adapters.__file__).parent / "native/interfaces.json").read_bytes())
                pin = metadata["tflite_micro"]
                digest = hashlib.sha256(b"fixture").hexdigest()
                pin["license_sha256"] = digest
                for entry in pin["headers"]:
                    entry["sha256"] = digest
                fetch.return_value.__enter__.return_value.read.return_value = b"fixture"
                run.return_value = subprocess.CompletedProcess([], 1, "compile", "failed")
                with patch.object(adapters.json, "loads", return_value=metadata):
                    with self.assertRaisesRegex(ValueError, "compilation failed"):
                        adapters.tflm_demo(output=target)
                self.assertEqual((target / "compile.log").read_text(), "compilefailed")
                self.assertEqual(run.call_args.kwargs["cwd"], target.resolve())
