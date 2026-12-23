# SPDX-License-Identifier: Apache-2.0
"""The schemas are standalone, versioned files. Replay remains authoritative."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

import arenaplan as ap
from arenaplan import core
from arenaplan.cli import unique_object

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

ROOT = Path(__file__).resolve().parents[1]


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_bytes(), object_pairs_hook=unique_object)


SCHEMAS = {name: load(f"schemas/{name}.schema.json") for name in ("instance", "placement", "evidence")}


class TestSchemas(unittest.TestCase):
    def test_local_definitions_and_version_constants(self):
        for name, schema in SCHEMAS.items():
            version = "v2" if name == "evidence" else "v1"
            self.assertTrue(schema["$id"].endswith(f"/{version}/{name}.schema.json"))
            self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
            for key in ("name", "quantity"):
                self.assertEqual(schema["$defs"][key], SCHEMAS["instance"]["$defs"][key])
            pending = [schema]
            while pending:
                value = pending.pop()
                if isinstance(value, dict):
                    if "$ref" in value:
                        self.assertIn(value["$ref"], {f"#/$defs/{key}" for key in schema["$defs"]})
                    pending.extend(value.values())
                elif isinstance(value, list):
                    pending.extend(value)
        defs = SCHEMAS["evidence"]["$defs"]
        self.assertEqual(defs["placement"], SCHEMAS["placement"]["$defs"]["placement"])
        self.assertEqual(defs["quantity"]["maximum"], core.MAX_INTEGER)
        header = defs["receipt"]["properties"]
        self.assertEqual(header["checker_version"]["const"], core.CHECKER_VERSION)
        self.assertEqual(header["claim_version"]["const"], core.CLAIM_VERSION)
        self.assertEqual(header["model"]["const"], core.MODEL)

    def test_migrate_by_replay_preserves_the_original_scope(self):
        instance = ap.parse_instance(load("examples/instance.json"))
        placement = load("examples/baseline.json")
        old = ap.plan(instance, placement)
        legacy = old["evidence"]
        legacy["checker_version"] = "portable-memory-checker-v1"
        del legacy["claim_version"], legacy["objective"]["mode"]
        checked = ap.verify_evidence(instance, old)
        self.assertEqual(checked["claim_version"], "arenaplan-claim-v2")
        self.assertEqual(checked["objective"]["mode"], "baseline")
        new = {"placement": old["placement"], "evidence": checked}
        self.assertEqual(ap.verify_evidence(instance, new)["status"], "checked feasible")
        new["evidence"]["claim_version"] = "arenaplan-claim-v99"
        self.assertEqual(ap.verify_evidence(instance, new)["status"], "unsupported")


@unittest.skipUnless(Draft202012Validator, "optional Draft 2020-12 validation requires jsonschema")
class TestDraft202012(unittest.TestCase):
    def test_overflow_requires_exactly_one_witness(self):
        validator = Draft202012Validator(SCHEMAS["evidence"])
        instance = ap.parse_instance(load("examples/instance.json"))
        result = ap.solve(instance, mode="limited", pool_limits={"scratch": 0}, replay_budget=0)
        validator.validate(result)
        certificate = result["evidence"]["certificate"]
        self.assertEqual(certificate["method"], "independent-demand-overflow")
        witness, = certificate["witnesses"]
        for rows in ([], [witness, witness]):
            certificate["witnesses"] = rows
            self.assertFalse(validator.is_valid(result))
        certificate.update(method="independent-demand-lower-bound", witnesses=[witness])
        self.assertFalse(validator.is_valid(result))

    def test_schemas_and_inputs(self):
        for schema in SCHEMAS.values():
            Draft202012Validator.check_schema(schema)
        raw = load("examples/instance.json")
        baseline = load("examples/baseline.json")
        instance = Draft202012Validator(SCHEMAS["instance"])
        placement = Draft202012Validator(SCHEMAS["placement"])
        instance.validate(raw)
        placement.validate(baseline)
        for change in ({"size": True}, {"alignment": 0}, {"alias_offset": 1}, {"extra": True},
                       {"intervals": [[2, 2]]}, {"allowed_pools": ["a", "a"]}):
            self.assertFalse(instance.is_valid({**raw, "buffers": [{**raw["buffers"][0], **change}]}))
        for offset in (True, None, -1, 1 << 63, 0.25):
            self.assertFalse(placement.is_valid([{**baseline[0], "offset": offset}]))

    def test_planner_results_and_mutations(self):
        instance = ap.parse_instance(load("examples/instance.json"))
        baseline = load("examples/baseline.json")
        validator = Draft202012Validator(SCHEMAS["evidence"])
        plan = ap.plan(instance, baseline, candidates=[ap.TwoStackCandidate(max_objects=3)], certify=True)
        for result in (
            plan, ap.plan(instance, []), ap.plan(instance, baseline, certify=True, replay_budget=0),
            ap.plan(instance, baseline, allow_pool_regression=True, auto=True, certify=True),
            ap.plan(instance, [], allow_pool_regression=True),
            ap.solve(instance, work_budget=0), ap.solve(instance, work_budget=1),
            ap.solve(instance, mode="limited", pool_limits={"scratch": 0}),
            ap.solve(ap.parse_instance({"name": "empty", "pools": [{"id": "a", "capacity": 0}],
                                        "buffers": []}), certify=True),
        ):
            validator.validate(result)
        self.assertEqual(plan["evidence"]["status"], "checked optimal")
        for key, value in (("tick", -1), ("pool", ""), ("buffers", ["decode", "decode"]),
                           ("reserved_bytes", True), ("lower_bound", -1)):
            bad = deepcopy(plan)
            bad["evidence"]["certificate"]["witnesses"][0][key] = value
            self.assertFalse(validator.is_valid(bad), key)
        for field in ("baseline_placement", "non_regression", "baseline_pool_heights",
                      "pool_heights", "claim_version", "objective", "certificate"):
            bad = deepcopy(plan)
            del bad["evidence"][field]
            self.assertFalse(validator.is_valid(bad), field)
        bad = deepcopy(plan)
        bad["evidence"]["objective"]["mode"] = "global"
        self.assertFalse(validator.is_valid(bad))
        bad["evidence"]["objective"]["mode"] = "total-only"
        self.assertFalse(validator.is_valid(bad))
        bad = deepcopy(plan)
        bad["evidence"]["certification"]["objective"]["mode"] = "baseline"
        self.assertFalse(validator.is_valid(bad))
        plan["evidence"]["pool_heights"] = {"scratch": True}
        self.assertFalse(validator.is_valid(plan))
