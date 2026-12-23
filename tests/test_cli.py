# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Portable command receipts and refusal paths, independent of framework adapters."""

import hashlib
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any

from arenaplan import cli, resources
from arenaplan import core as planner
from tests import ensure


def invoke(arguments: list[str]) -> tuple[int, dict[str, Any]]:
    output = StringIO()
    with redirect_stdout(output):
        code = cli.main([*arguments, "--json"])
    return code, json.loads(output.getvalue())


class TestCli(unittest.TestCase):
    def test_service_overlay(self) -> None:
        code, report = invoke(["demo"])
        instance = planner.parse_instance(report["instance"])
        ensure(code == 0 and not planner.check_placement(instance, report["placement"]),
               "non-ML service returns an independently valid plan")
        before = planner.pool_heights(instance, report["baseline"])["scratch"]
        after = planner.pool_heights(instance, report["placement"])["scratch"]
        ensure(before == 28 * 1024 * 1024 and after == 16 * 1024 * 1024,
               "exclusive scratch phases save capacity across independent workers")
        bad = [dict(row, offset=0) for row in report["placement"]]
        ensure(bool(planner.check_placement(instance, bad)), "cross-worker sharing remains forbidden")

    def test_input_binding_and_refusal(self) -> None:
        raw, baseline, _ = cli.service_demo()
        with tempfile.TemporaryDirectory() as directory:
            instance = Path(directory) / "instance.json"
            candidate = Path(directory) / "candidate.json"
            instance.write_text(json.dumps(raw), encoding="utf-8")
            candidate.write_text(json.dumps(baseline), encoding="utf-8")
            code, report = invoke(["check", "--instance", str(instance), "--candidate", str(candidate)])
            ensure(code == 0, "valid external placement accepted")
            ensure(report["input_sha256"][str(candidate)] == hashlib.sha256(candidate.read_bytes()).hexdigest(),
                   "receipt binds exact candidate bytes")
            baseline[1]["offset"] = 1
            candidate.write_text(json.dumps(baseline), encoding="utf-8")
            code, report = invoke(["check", "--instance", str(instance), "--candidate", str(candidate)])
            ensure(code != 0 and report["placement"] is None,
                   "misaligned baseline cannot become a compatibility fallback")
            instance.write_text("{", encoding="utf-8")
            code, report = invoke(["plan", "--instance", str(instance), "--baseline", str(candidate)])
            ensure(code == 2 and report["evidence"]["status"] == "unknown/unsupported",
                   "malformed input is not infeasibility")
            instance.write_text('{"name":"a","name":"b"}', encoding="utf-8")
            code, report = invoke(["check", "--instance", str(instance), "--candidate", str(candidate)])
            ensure(code == 2 and "duplicate JSON field" in report["evidence"]["findings"][0],
                   "duplicate keys cannot silently replace a supplied constraint")

    def test_contract_route_and_source_binding(self) -> None:
        code, report = invoke(["contracts"])
        ensure(code == 0 and bool(planner.parse_instance(report["instance"]).buffers),
               "bounded contract demo exports a core-compatible instance")
        root = Path(cli.__file__).resolve().parents[1]
        for name, digest in report["sources_sha256"].items():
            ensure(hashlib.sha256((root / name).read_bytes()).hexdigest() == digest,
                   "receipt binds actual implementation bytes")

    def test_optional_input_failure_retains_baseline(self) -> None:
        raw, baseline, _ = cli.service_demo()
        with tempfile.TemporaryDirectory() as directory:
            instance = Path(directory) / "instance.json"
            standing = Path(directory) / "baseline.json"
            candidate = Path(directory) / "candidate.json"
            instance.write_text(json.dumps(raw), encoding="utf-8")
            standing.write_text(json.dumps(baseline), encoding="utf-8")
            arguments = ["plan", "--instance", str(instance), "--baseline", str(standing),
                         "--candidate", str(candidate)]
            code, report = invoke(arguments)
            ensure(code == 0 and report["placement"] == baseline,
                   "unreadable optional candidate cannot destroy a valid fallback")
            candidate.write_text("{", encoding="utf-8")
            code, report = invoke(arguments)
            ensure(code == 0 and report["placement"] == baseline and report["evidence"]["rejected"],
                   "malformed optional candidate is rejected after baseline validation")
            standing.write_text("[]", encoding="utf-8")
            code, report = invoke(arguments)
            ensure(code == 1 and str(candidate) not in report["input_sha256"],
                   "invalid baseline must prevent optional work")

    def test_bad_arguments(self) -> None:
        for arguments in (["plan"], ["demo", "--work-budget", "-1"],
                          ["demo", "--replay-budget", "0"]):
            code, _ = invoke(arguments)
            ensure(code == 2, "invalid options return a typed error")

    def test_baseline_route_and_unused_inputs(self) -> None:
        raw = {"name": "standing-placement", "pools": [{"id": "a", "capacity": 4}],
               "buffers": [{"id": "buffer", "size": 1, "allowed_pools": ["a"]}]}
        baseline = [{"id": "buffer", "pool": "a", "offset": 3}]
        with tempfile.TemporaryDirectory() as directory:
            instance = Path(directory) / "instance.json"
            standing = Path(directory) / "baseline.json"
            evidence = Path(directory) / "evidence.json"
            instance.write_text(json.dumps(raw), encoding="utf-8")
            standing.write_text(json.dumps(baseline), encoding="utf-8")
            code, report = invoke(["plan", "--instance", str(instance), "--baseline", str(standing)])
            ensure(code == 0 and report["placement"] == baseline,
                   "plan retains the supplied checked baseline without optional search")
            ensure(str(standing) in report["input_sha256"], "the retained baseline is bound to its input bytes")
            code, report = invoke(["solve", "--instance", str(instance), "--baseline", str(standing)])
            ensure(code == 2 and report["evidence"]["status"] == "unknown/unsupported"
                   and "--baseline" in report["evidence"]["findings"][0],
                   "solve must refuse a standing baseline instead of silently discarding it")
            ensure(not report["input_sha256"], "incompatible options are refused before reading any input")
            code, checked = invoke(["check", "--instance", str(instance), "--candidate", str(standing)])
            ensure(code == 0 and checked["placement"] == baseline, "check still consumes a candidate file")
            code, solved = invoke(["solve", "--instance", str(instance), "--work-budget", "4", "--certify"])
            ensure(code == 0 and solved["placement"][0]["offset"] == 0,
                   "solve without a supplied baseline still finds a checked placement")
            evidence.write_text(json.dumps(solved), encoding="utf-8")
            code, verified = invoke(["verify", "--instance", str(instance), "--evidence", str(evidence)])
            ensure(code == 0 and verified["evidence"]["status"] == "checked optimal",
                   "verify still consumes serialized evidence")
            for action, option in (("solve", "--candidate"), ("check", "--baseline"),
                                   ("verify", "--candidate"), ("plan", "--evidence"),
                                   ("demo", "--instance"), ("contracts", "--candidate"),
                                   ("plan", "--contract"), ("demo-tflm", "--baseline"),
                                   ("demo", "--resource-budget")):
                code, refused = invoke([action, option, str(Path(directory) / "unread-input.json")])
                ensure(code == 2 and option in refused["evidence"]["findings"][0],
                       f"{action} must identify the input it cannot consume: {option}")
                ensure(not refused["input_sha256"], "a rejected input must never be opened")

    def test_planner_controls_are_action_specific(self) -> None:
        unsupported = (
            ("--work-budget", ("0", "1"),
             ("check", "verify", "contracts", "demo-tflm", "resources", "resource-proof")),
            ("--replay-budget", ("1", "100000"), ("check", "contracts", "demo-tflm")),
            ("--certify", (None,), ("check", "verify", "contracts", "demo-tflm", "resources", "resource-proof")),
        )
        for option, values, actions in unsupported:
            for value in values:
                for action in actions:
                    arguments = [action, option, *([value] if value is not None else [])]
                    if action in {"check", "verify"}:
                        arguments.extend(["--instance", "unread-instance.json"])
                    code, report = invoke(arguments)
                    ensure(code == 2 and report["evidence"]["status"] == "unknown/unsupported"
                           and option in report["evidence"]["findings"][0],
                           f"{action} must refuse the unused control {option}={value}")
                    ensure(not report["input_sha256"], "unused controls are refused before opening inputs")

        raw = {"name": "bounded-replay", "pools": [{"id": "a", "capacity": 4}],
               "buffers": [{"id": name, "size": 2, "allowed_pools": ["a"], "intervals": [[0, 1]]}
                           for name in ("first", "second")]}
        with tempfile.TemporaryDirectory() as directory:
            instance = Path(directory) / "instance.json"
            evidence = Path(directory) / "evidence.json"
            instance.write_text(json.dumps(raw), encoding="utf-8")
            code, report = invoke(["solve", "--instance", str(instance), "--work-budget", "20",
                                   "--certify", "--replay-budget", "20"])
            ensure(code == 0 and report["evidence"]["status"] == "checked optimal",
                   "solve consumes supported search and certification controls")
            evidence.write_text(json.dumps(report), encoding="utf-8")
            arguments = ["verify", "--instance", str(instance), "--evidence", str(evidence)]
            code, limited = invoke([*arguments, "--replay-budget", "1"])
            ensure(code == 1 and limited["evidence"]["status"] == "unknown"
                   and limited["evidence"]["reason"] == "replay budget exhausted",
                   "verify consumes its replay limit and makes no claim after exhaustion")
            code, complete = invoke([*arguments, "--replay-budget", "20"])
            ensure(code == 0 and complete["evidence"]["status"] == "checked optimal",
                   "verify still accepts a sufficient independent replay budget")

    def test_resource_contract_cli(self) -> None:
        raw = resources.demo_resources()
        with tempfile.TemporaryDirectory() as directory:
            budget = Path(directory) / "budget.json"
            budget.write_text(json.dumps(raw), encoding="utf-8")
            code, report = invoke(["resources", "--resource-budget", str(budget)])
            ensure(code == 0 and not report.get("errors"), "prepaid backing accepts the resource demo")
            ensure(not resources.replay_resources(raw, report["resource_contract"]),
                   "CLI metadata must preserve the independently replayable resource report")
            ensure(report["input_sha256"][str(budget)] == hashlib.sha256(budget.read_bytes()).hexdigest(),
                   "resource evidence binds the complete contract, backing and event costs")
            code, proof = invoke(["resource-proof", "--resource-budget", str(budget)])
            ensure(code == 0 and "MemoryPlannerResources" in proof["rocq_source"],
                   "the proof action emits the actual resource-model replay source")
            raw["reserved_bytes"] = dict.fromkeys(raw["reserved_bytes"], 0)
            budget.write_text(json.dumps(raw), encoding="utf-8")
            code, report = invoke(["resources", "--resource-budget", str(budget)])
            ensure(code != 0 and bool(report.get("errors")), "unfunded backing cannot claim guaranteed success")
            code, report = invoke(["resource-proof", "--resource-budget", str(budget)])
            ensure(code != 0 and "rocq_source" not in report, "refused resources emit no replay proof")
            for arguments in (["demo", "--resource-budget", str(budget)],
                              ["resources", "--contract", str(budget)], ["resources", "--certify"]):
                code, _ = invoke(arguments)
                ensure(code == 2, "resource input is never ignored by a different action")

    def test_scope_and_cutoff_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = {"name": "trade", "pools": [{"id": "A", "capacity": 9, "reserved": [[0, 1]]},
                                              {"id": "B", "capacity": 1}],
                   "buffers": [{"id": "x", "size": 1, "alignment": 8, "allowed_pools": ["A", "B"]}]}
            instance, baseline, limits, saved = (Path(tmp, name) for name in ("i", "b", "l", "s"))
            instance.write_text(json.dumps(raw))
            baseline.write_text(json.dumps([{"id": "x", "offset": 8, "pool": "A"}]))
            limits.write_text(json.dumps({"A": 9, "B": 0}))
            for command, mode, cap, total in (
                (["solve", "--mode", "global"], "global", 1, 2),
                (["solve", "--mode", "limited", "--pool-limits", str(limits)], "limited", 0, 9),
                (["plan", "--baseline", str(baseline)], "baseline", 0, 9),
            ):
                args = [*command, "--instance", str(instance), "--auto", "--certify"]
                code, report = invoke(args)
                self.assertEqual(code, 0)
                self.assertEqual(report["evidence"]["objective"]["mode"], mode)
                self.assertEqual(report["evidence"]["objective"]["pool_limits"], {"A": 9, "B": cap})
                self.assertEqual(sum(report["evidence"]["pool_heights"].values()), total)
                saved.write_text(json.dumps(report))
                verify = ["verify", "--instance", str(instance), "--evidence", str(saved)]
                self.assertEqual(invoke(verify)[1]["evidence"]["status"], "checked optimal")
                code, partial = invoke([*verify, "--replay-budget", "1"])
                self.assertEqual(code, 1)
                self.assertEqual(partial["placement"], report["placement"])
                text = StringIO()
                with redirect_stdout(text):
                    self.assertEqual(cli.main(args), 0)
                self.assertIn(f"{mode} search", text.getvalue())
                self.assertIn(f"A=9, B={cap}", text.getvalue())
            for name in ("baseline_placement", "baseline_pool_heights", "non_regression"):
                del report["evidence"][name]
            saved.write_text(json.dumps(report))
            self.assertEqual(invoke(verify)[0], 1)
            raw["pools"] = [{"id": "A", "capacity": 1 << 20}]
            raw["buffers"] = [{"id": str(k), "size": 4, "intervals": [[0, 1]], "allowed_pools": ["A"]}
                              for k in range(3)]
            instance.write_text(json.dumps(raw))
            args = ["solve", "--instance", str(instance)]
            self.assertEqual(invoke(args)[1]["evidence"]["pool_heights"], {"A": 12})
            self.assertEqual(invoke([*args, "--work-budget", "0"])[0], 1)
