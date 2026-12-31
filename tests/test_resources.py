# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Independent credit oracle, physical-budget checks and delayed-reuse mutations."""

import copy
import re
import unittest
from collections.abc import Callable
from itertools import product

from arenaplan import contracts, resources
from scripts.check_holdfast import _resource_inventory
from tests import ensure


def _reject(fn: Callable[[], object], text: str) -> None:
    try:
        fn()
    except ValueError as exc:
        ensure(text in str(exc), f"expected {text!r}, got {exc}")
    else:
        raise AssertionError(f"expected refusal: {text}")


class TestResources(unittest.TestCase):
    def test_finite_credit_oracle(self) -> None:
        alphabet = [(kind, amount) for kind in ("take", "return") for amount in (1, 2, 3)]
        for length in range(5):
            for trace in product(alphabet, repeat=length):
                used = peak = issued = refunded = 0
                for kind, amount in trace:
                    used += amount if kind == "take" else -amount
                    peak = max(peak, used)
                    issued += amount if kind == "take" else 0
                    refunded += amount if kind == "return" else 0
                events = list(trace)
                ensure(resources.required_credit(events) == peak,
                       "backward potential must equal independently measured maximum prefix demand")
                for initial in range(13):
                    final = resources.run_credit(events, initial)
                    ensure((final is not None) == (initial >= peak), "success must be exact at the credit boundary")
                    if final is not None:
                        ensure(final + issued == initial + refunded, "credit cannot disappear or duplicate")

    def test_credit_step_boundaries(self) -> None:
        for n in (0, 1, 2**64, 2**140):
            events = [("take", n), ("return", n)]
            self.assertEqual(resources.required_credit(events), n)
            self.assertEqual(resources.run_credit(events, n), n)
            self.assertIsNone(resources.run_credit([("take", n + 1)], n))
            self.assertEqual(resources.required_credit([("return", n + 1), ("take", n)]), 0)
        raw = resources.demo_resources()
        raw["reserved_bytes"]["scratch"] = 0
        report = resources.analyze_resources(raw)
        self.assertEqual(len(report["errors"]), 2)
        self.assertIn("physical budget", report["errors"][0])
        self.assertIn("slot credits", report["errors"][1])

    def test_backed_slots_and_release_bounds(self) -> None:
        raw = resources.demo_resources()
        report = resources.analyze_resources(raw)
        ensure(not report["errors"], "the backed demo should satisfy its declared resource contract")
        pool = report["pools"][0]
        ensure(pool["occupancy_bound"] == 16 * 1024 * 1024 + 64,
               "independent slots and always-live overhead are all charged")
        ensure(report["maximum_release_bound"] == 11,
               "release operation, device wait, sweep and scrub all belong to reuse latency")
        for path in report["paths"]:
            for release in path["releases"]:
                ensure(sum(release["step_bounds"]) == release["elapsed_bound"], "deadline vector must replay")
                ensure(release["clock_origin"] == "release request/start of release operation"
                       and release["clock_end"] == "reuse barrier completion",
                       "release evidence must state the complete request-to-reuse clock interval")
            for meter in path["meters"]:
                events = [(e["kind"], e["bytes"]) for e in meter["events"]]
                ensure(resources.run_credit(events, meter["required_credit"]) == meter["required_credit"],
                       "terminal slot state must restore every prepaid byte")

    def test_underfunding_and_overhead(self) -> None:
        raw = resources.demo_resources()
        raw["reserved_bytes"]["scratch"] -= 1
        report = resources.analyze_resources(raw)
        ensure(report["errors"] and report["status"] == "refused resource contract",
               "a single missing overhead byte must lose guaranteed success")
        _reject(lambda: resources.emit_resource_certificate(raw), "refused resource contract")
        raw = resources.demo_resources()
        raw["placement"][2]["offset"] = 0
        _reject(lambda: resources.analyze_resources(raw), "fixed placement rejected")

    def test_delayed_device_and_exceptional_cleanup(self) -> None:
        raw = resources.demo_resources()
        raw["step_bounds"]["complete"] += 1
        report = resources.analyze_resources(raw)
        ensure(len(report["errors"]) == 4, "every normal and exceptional device cleanup must meet its bound")
        raw = resources.demo_resources()
        raw["contract"] = contracts.demo_contract(late_completion=True)
        _reject(lambda: resources.analyze_resources(raw), "fixed placement rejected")
        raw = resources.demo_resources()
        terminal = raw["contract"]["body"][-1]["branches"][-1]["body"]
        terminal[:] = [e for e in terminal if e["op"] != "barrier"]
        _reject(lambda: resources.analyze_resources(raw), "terminal outcome retains")

    def test_release_cost_alone_misses_deadline(self) -> None:
        raw = resources.demo_resources()
        ensure(not resources.analyze_resources(raw)["errors"], "the original deadline must be sufficient")
        raw["step_bounds"]["release"] += 1
        report = resources.analyze_resources(raw)
        ensure(report["maximum_release_bound"] == 12 and len(report["errors"]) == 4,
               "release cost alone must invalidate every outcome's request-to-reuse bound")
        for path in report["paths"]:
            exceeded = [release for release in path["releases"]
                        if release["elapsed_bound"] > report["reuse_deadline"]]
            ensure(len(exceeded) == 1, "only the device-bearing lease should miss this deadline")
            ensure(sum(exceeded[0]["step_bounds"][1:]) <= report["reuse_deadline"],
                   "omitting release's own cost would incorrectly accept this path")
        _reject(lambda: resources.emit_resource_certificate(raw), "refused resource contract")

    def test_input_guards_and_replay(self) -> None:
        raw = resources.demo_resources()
        before = copy.deepcopy(raw)
        report = resources.analyze_resources(raw)
        ensure(raw == before and not resources.replay_resources(raw, report), "input isolation and replay")
        for replacement in (False, 0.0):
            mistyped = copy.deepcopy(report)
            mistyped["paths"][0]["meters"][0]["slot"] = replacement
            ensure(bool(resources.replay_resources(raw, mistyped)),
                   "equal-valued booleans and floats must not replace integer receipt fields")
        report["paths"][0]["meters"][0]["events"][1]["kind"] = "take"
        ensure(bool(resources.replay_resources(raw, report)), "altered credit evidence must fail replay")
        del raw["step_bounds"]["complete"]
        _reject(lambda: resources.analyze_resources(raw), "every used operation")
        raw = resources.demo_resources()
        raw["step_bounds"]["complete"] = True
        _reject(lambda: resources.analyze_resources(raw), "expected an integer")
        _reject(lambda: resources.analyze_resources(resources.demo_resources(), max_work=10), "budget")
        _reject(lambda: resources.emit_resource_certificate(resources.demo_resources(), max_work=10), "budget")
        _reject(lambda: resources.emit_holdfast_certificate(resources.demo_resources(), max_work=10), "budget")
        _reject(lambda: resources.required_credit([("invent", 1)]), "invalid credit")

    def test_certificate_is_fresh_and_numeric(self) -> None:
        raw = resources.demo_resources(compact=True)
        emitted = resources.emit_resource_certificate(raw)
        ensure("Require Import MemoryPlannerResources." in emitted and "Take 4" in emitted,
               "certificate must replay the actual normalized credit actions")
        ensure("sum_ticks [1; 1; 4; 2; 2; 1] <= 11" in emitted,
               "certificate must recompute request-to-reuse addition including release inside Rocq")
        ensure("Input SHA256:" in emitted and "report SHA256:" in emitted, "both endpoints need identities")

    def test_holdfast_resource_inventory(self) -> None:
        raw = resources.demo_resources(compact=True)
        report = resources.analyze_resources(raw)
        client = resources.emit_holdfast_certificate(raw)
        legacy = resources.emit_resource_certificate(raw)
        self.assertIn(report["input_sha256"], client)
        self.assertIn("Sum(Items(4, 4, 4, 4)) + 1 <= 17", client)
        self.assertIn("Items(Take(4), Return(4), Take(3), Return(3))", client)
        self.assertIn("required_credit(events_0()) == 4", client)
        self.assertIn("run_credit(events_0(), 4) == Some(4)", client)
        self.assertIn("sum_ticks(Items(1, 1, 4, 2, 2, 1)) <= 11", client)
        names = tuple(re.findall(r"public theorem (\w+)\(", client))
        _resource_inventory(report, legacy, names)
        for name in ("backing_0", "credit_0", "deadline_4"):
            missing = tuple(n for n in names if n != name)
            altered = legacy.replace(f"Example {name} ", "Example other ")
            _reject(lambda: _resource_inventory(report, legacy, missing), "obligations")
            _reject(lambda: _resource_inventory(report, altered, names), "obligations")
            # Both outputs agreeing on the same omission must still fail.
            omitted = legacy.replace(f"Example {name} ", "")
            _reject(lambda: _resource_inventory(report, omitted, missing), "obligations")
        extra = legacy + "Lemma extra : True. Proof. trivial. Qed.\n"
        _reject(lambda: _resource_inventory(report, extra, names), "obligations")

    def test_binary_replay_boundaries(self) -> None:
        raw = resources.demo_resources()
        raw["step_bounds"]["complete"] = 4_000_000_000
        raw["reuse_deadline"] = 4_000_000_007
        emitted = resources.emit_resource_certificate(raw)
        client = resources.emit_holdfast_certificate(raw)
        self.assertIn("16777216 + 64 <= 16777280", client)
        self.assertIn("required_credit(events_0()) == 4194304", client)
        self.assertIn("sum_ticks(Items(1, 1, 4000000000, 2, 2, 1)) <= 4000000007", client)
        self.assertIn("Local Open Scope N_scope.", emitted)
        self.assertIn("16777216 + 64 <= 16777280", emitted)
        self.assertIn("fold_right N.add 64 [4194304; 4194304; 4194304; 4194304] <= 16777280", emitted)
        self.assertIn("required_credit events_0 = 4194304", emitted)
        self.assertIn("run_credit events_0 4194304 = Some 4194304", emitted)
        self.assertIn("sum_ticks [1; 1; 4000000000; 2; 2; 1] <= 4000000007", emitted)
        raw["step_bounds"]["complete"] += 1
        with self.assertRaisesRegex(resources.ResourceError, "refused resource contract"):
            resources.emit_resource_certificate(raw)
        with self.assertRaisesRegex(resources.ResourceError, "refused resource contract"):
            resources.emit_holdfast_certificate(raw)
        raw["reuse_deadline"] += 1
        raw["reserved_bytes"]["scratch"] -= 1
        with self.assertRaisesRegex(resources.ResourceError, "refused resource contract"):
            resources.emit_resource_certificate(raw)
        with self.assertRaisesRegex(resources.ResourceError, "refused resource contract"):
            resources.emit_holdfast_certificate(raw)
