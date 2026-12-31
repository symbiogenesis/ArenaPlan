# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Check and improve portable fixed-instance memory plans with separate evidence."""

import argparse
import hashlib
import json
from functools import partial
from pathlib import Path
from typing import Any
lazy import subprocess

from arenaplan import _native_cli, structure
from arenaplan import core as planner
lazy from arenaplan import adapters, contracts, resources
lazy from arenaplan._corpus import service_demo


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject repeated field names at every nesting level."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="arenaplan", description=__doc__, allow_abbrev=False)
    result.add_argument("action", choices=("plan", "check", "solve", "verify", "demo", "contracts",
                                          "resources", "resource-proof", "demo-tflm", "structure-corpus",
                                          "certify-lrat", "replay-lrat"))
    result.add_argument("--instance", type=Path, help="portable instance JSON")
    result.add_argument("--baseline", type=Path, help="standing placement JSON, checked first")
    result.add_argument("--allow-pool-regression", action="store_true",
                        help="plan only: waive per-pool baseline protection for a strictly smaller total. "
                             "Each pool must still fit its declared capacity.")
    result.add_argument("--candidate", type=Path, action="append", default=[],
                        help="candidate placement JSON; repeat for a portfolio")
    result.add_argument("--holdfast-root", type=Path,
                        help="try interval first fit with a trusted HoldFast checkout")
    result.add_argument("--holdfast-native", action="store_true",
                        help="rebuild native kernels from the supplied checkout for comparison on LP64 Linux")
    result.add_argument("--contract", type=Path, help="bounded component contract JSON")
    result.add_argument("--resource-budget", type=Path,
                        help="resource contract JSON including placement, budgets and event costs")
    result.add_argument("--evidence", type=Path, help="complete result JSON for independent replay")
    result.add_argument("--mode", choices=("global", "limited"), help="solve scope (default global)")
    result.add_argument("--pool-limits", type=Path, help="JSON map of per-pool limits for limited solve or LRAT")
    result.add_argument("--reuse-penalties", type=Path,
                        help="JSON array of [left ID, right ID, cost] triples. Limited solve may spend "
                             "up to the explicit pool limits to reduce reuse cost.")
    result.add_argument("--auto", action="store_true",
                        help="enable automatic search for plan (already enabled for solve)")
    _native_cli.add_options(result)
    result.add_argument("--work-budget", type=int,
                        help="search steps (default 100000 for solve, --auto or nonempty reuse costs, otherwise 0)")
    result.add_argument("--certify", action="store_true", help="request independent finite optimality replay")
    result.add_argument("--replay-budget", type=int, help="independent replay limit (default: 100000)")
    result.add_argument("--two-stack", action="store_true",
                        help="try the recognized bipartite-crossing candidate; requires an explicit object limit")
    result.add_argument("--two-stack-max-objects", type=int,
                        help="declared object-count limit for --two-stack or structure-corpus")
    result.add_argument("--json", action="store_true", help="emit the full result and evidence")
    return result


def read_json(path: Path, inputs: dict[str, str]) -> object:
    """Hash the bytes actually parsed, without rereading a mutable input."""
    data = path.read_bytes()
    inputs[str(path)] = hashlib.sha256(data).hexdigest()
    return json.loads(data, object_pairs_hook=unique_object)


def source_identity() -> dict[str, str]:
    """Use the same package-relative names in the checkout and installed wheels."""
    package = Path(__file__).resolve().parent
    names = ("__init__.py", "__main__.py", "cli.py", "core.py", "contracts.py",
             "_search.py", "_contour.py", "_clique.py", "_packing.py", "_portfolio.py", "_native_cli.py",
             "_pool_bounds.py", "_large_intervals.py", "reuse.py", "resources.py", "adapters.py",
             "structure.py", "_stacks.py", "_reorder.py", "_finite.py",
             "_intervals.py", "_corpus.py", "proofs/MemoryPlannerContracts.hf",
             "proofs/MemoryPlannerResources.hf", "proofs/MemoryPlannerCertificates.hf",
             "proofs/MemoryPlannerPlacement.hf", "proofs/MemoryPlannerQuery.hf", "native/interfaces.json",
             "idealloc.py", "supermalloc.py", "native/idealloc/bridge.rs",
             "holdfast/__init__.py", "_decisions.py", "holdfast/search.hf", "holdfast/first_fit.hf", "holdfast/first_fit_u64.hf",
             "holdfast/sweep.hf", "holdfast/subset.hf", "holdfast/finite.hf",
             "holdfast/credit.hf", "proofs/Credit.hf", "proofs/FirstFit.hf", "proofs/Search.hf",
             "certificates.py", "_bitcnf.py", "native/certificates/checker_main.cpp",
             "native/module.c", "native/holdfast.h", "native/holdfast_runtime.h", "native/first_fit.c", "native/sweep.c",
             "native/tflm_demo.cpp", "native/tflm_checked_plan.h")
    return {f"arenaplan/{name}": hashlib.sha256((package / name).read_bytes()).hexdigest()
            for name in names}


def load_candidate(path: Path, inputs: dict[str, str], _: planner.Instance) -> planner.Placement:
    """Optional input is read only after the baseline has been checked and retained."""
    raw = read_json(path, inputs)
    if not isinstance(raw, list):
        raise TypeError("candidate placement must be an array")
    return raw


def run(args: argparse.Namespace, inputs: dict[str, str]) -> dict[str, Any]:
    # Refuse unused inputs and controls before dispatch can silently replace a
    # caller's standing plan, contract, evidence or requested work with defaults.
    option_actions: dict[str, set[str] | frozenset[str]] = {
        **_native_cli.OPTIONS,
        "instance": {"plan", "check", "solve", "verify", "certify-lrat", "replay-lrat"},
        "mode": {"solve"},
        "pool_limits": {"solve", "certify-lrat"},
        "reuse_penalties": {"solve", "plan"},
        "auto": {"plan", "solve"},
        "holdfast_root": {"plan", "solve"},
        "holdfast_native": {"plan", "solve"},
        "baseline": {"plan"},
        "allow_pool_regression": {"plan"},
        "candidate": {"plan", "check", "certify-lrat"},
        "contract": {"contracts"},
        "resource_budget": {"resources", "resource-proof"},
        "evidence": {"verify", "replay-lrat"},
        "work_budget": {"plan", "solve", "demo"},
        "replay_budget": {"plan", "solve", "demo", "verify", "resources", "resource-proof"},
        "certify": {"plan", "solve", "demo"},
        "two_stack": {"plan", "demo"},
        "two_stack_max_objects": {"plan", "demo", "structure-corpus"},
    }
    flags = {"holdfast_native", "candidate", "certify", "auto", "two_stack", "allow_pool_regression"}
    for option, actions in option_actions.items():
        value = getattr(args, option)
        supplied = bool(value) if option in flags else value is not None
        if supplied and args.action not in actions:
            flag = "--" + option.replace("_", "-")
            raise ValueError(f"{flag} is only supported by {', '.join(sorted(actions))}")
    _native_cli.validate(args)
    if args.holdfast_native and args.holdfast_root is None:
        raise ValueError("--holdfast-native requires --holdfast-root")
    if args.action == "solve" and (args.mode == "limited") != (args.pool_limits is not None):
        raise ValueError("--pool-limits is required exactly when --mode limited is used")
    if args.auto and args.two_stack:
        raise ValueError("--auto already includes two-stack placement")
    default_work = 100000 if args.action == "solve" or args.auto else 0
    work_budget = default_work if args.work_budget is None else args.work_budget
    replay_budget = 100000 if args.replay_budget is None else args.replay_budget
    if work_budget < 0 or replay_budget < 1:
        raise ValueError("work budget must be nonnegative and replay budget positive")
    wants_structure = args.two_stack or args.action == "structure-corpus"
    if wants_structure and args.two_stack_max_objects is None:
        raise ValueError("--two-stack-max-objects is required for the two-stack candidate")
    if args.two_stack_max_objects is not None:
        if not wants_structure:
            raise ValueError("--two-stack-max-objects requires --two-stack or structure-corpus")
        structure.object_limit(args.two_stack_max_objects)
    if args.action == "structure-corpus":
        return structure.corpus_report(max_objects=args.two_stack_max_objects)
    if args.action in {"resources", "resource-proof"}:
        raw = read_json(args.resource_budget, inputs) if args.resource_budget else resources.demo_resources()
        report = resources.analyze_resources(raw, max_work=replay_budget)
        result = {"resource_contract": report, "status": report["status"], "errors": report["errors"]}
        if args.action == "resource-proof" and not report["errors"]:
            result["holdfast_source"] = resources._render_certificate(report)
        return result
    if args.action == "contracts":
        raw = read_json(args.contract, inputs) if args.contract else contracts.demo_contract()
        result = contracts.extract_contract(raw)
        planner.parse_instance(result["instance"])
        return result
    if args.action == "demo-tflm":
        return adapters.tflm_demo()
    if args.action == "demo":
        raw, baseline, candidate = service_demo()
        instance = planner.parse_instance(raw)
        candidates: list[planner.Candidate] = [candidate]
    else:
        if args.instance is None:
            raise ValueError("--instance is required for this action")
        instance = planner.parse_instance(read_json(args.instance, inputs))
    penalties = None
    if args.reuse_penalties:
        penalties = read_json(args.reuse_penalties, inputs)
        if not isinstance(penalties, list):
            raise ValueError("--reuse-penalties requires an array of weighted pairs")
        if penalties and args.work_budget is None:
            work_budget = 100000
    optional: list[planner.Candidate] = []
    if args.holdfast_root is not None:
        from .holdfast import CheckoutCandidate

        optional.append(CheckoutCandidate(args.holdfast_root, args.holdfast_native))
    if args.action in {"plan", "demo"}:
        if args.action == "plan":
            if args.baseline is None:
                raise ValueError("plan requires --baseline")
            baseline = read_json(args.baseline, inputs)
            candidates = [partial(load_candidate, path, inputs) for path in args.candidate]
            candidates.extend(optional)
        two_stack = structure.TwoStackCandidate(max_objects=args.two_stack_max_objects) if args.two_stack else None
        if two_stack is not None:
            candidates.append(two_stack)
        result = planner.plan(instance, baseline, candidates=candidates,
                              auto=False if args.two_stack else (args.auto or None),
                              reuse_penalties=penalties,
                              allow_pool_regression=args.allow_pool_regression,
                              idealloc=_native_cli.bridge(args), work_budget=work_budget,
                              certify=args.certify, replay_budget=replay_budget)
        if two_stack is not None:
            result["two_stack_candidate"] = two_stack.last_evidence
        if args.action == "demo":
            result.update(instance=raw, baseline=baseline,
                          measurement_scope="constructed non-ML scratch example, not a target benchmark")
        return result
    limits = read_json(args.pool_limits, inputs) if args.pool_limits is not None else None
    if args.pool_limits is not None and not isinstance(limits, dict):
        raise ValueError("--pool-limits requires a JSON object")
    if args.action in _native_cli.LRAT:
        source = args.candidate[0] if args.candidate else args.evidence
        payload = read_json(source, inputs) if source else None
        return _native_cli.run_lrat(args, instance, inputs, payload, limits)
    if args.action == "solve":
        return planner.solve(instance, mode=args.mode or "global", pool_limits=limits, candidates=optional,
                             reuse_penalties=penalties,
                             idealloc=_native_cli.bridge(args), work_budget=work_budget,
                             certify=args.certify, replay_budget=replay_budget)
    if args.action == "verify":
        if args.evidence is None:
            raise ValueError("verify requires --evidence")
        report = read_json(args.evidence, inputs)
        checked = planner.verify_evidence(instance, report, work_budget=replay_budget)
        placement = checked.get("feasible_placement")
        if checked["status"] in {"checked feasible", "checked optimal"}:
            placement = report["placement"]
        return {"placement": placement, "evidence": checked}
    if args.action == "check":
        if len(args.candidate) != 1:
            raise ValueError("check requires exactly one --candidate")
        placement = read_json(args.candidate[0], inputs)
        return planner.plan(instance, placement, work_budget=0)
    raise ValueError(f"unknown action: {args.action}")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    inputs: dict[str, str] = {}
    result: dict[str, Any]
    try:
        result = run(args, inputs)
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as err:
        result = {"evidence": {"status": "unknown/unsupported", "findings": [str(err)]}}
        code = 2
    else:
        evidence = result.get("evidence", {})
        if args.action in {"plan", "check", "demo", "solve"}:
            code = 0 if result.get("placement") is not None else 1
        elif args.action in _native_cli.LRAT:
            code = 0 if evidence.get("certificate_status") == "checked LRAT refutation" else 1
        elif args.action == "verify":
            code = 0 if evidence.get("status") in {"checked feasible", "checked optimal", "checked infeasible"} else 1
        else:
            code = 1 if result.get("errors") or evidence.get("findings") else 0
    if args.json:
        result["input_sha256"] = inputs
        result["sources_sha256"] = source_identity()
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        evidence = result.get("evidence", {})
        if "results" in result:
            rows = result["results"]
            print(f"{sum(row['eligible'] for row in rows)} of {len(rows)} traces support two-stack placement")
        else:
            print(evidence.get("status", result.get("status", "unknown")))
        objective = evidence.get("objective", {})
        if "pool_limits" in objective:
            mode = objective.get("mode", "LRAT")
            limits = ", ".join(f"{pool}={limit:,}" for pool, limit in objective["pool_limits"].items())
            print(f"  {mode} search, pool limits in bytes  {limits}")
            if mode == "total-only":
                print("  Per-pool baseline protection waived. Individual pools may grow.")
        if evidence.get("selected_candidate") is not None:
            print(f"  selected {evidence['selected_candidate']} after {evidence['search_work']:,} search steps")
        if "reuse" in evidence:
            reuse = evidence["reuse"]
            print(f"  reuse cost {reuse['cost']:,} across {reuse['pair_count']:,} pairs "
                  f"after {reuse['work']:,} refinement steps. Certificates cover bytes only.")
        for pool, height in (evidence.get("pool_heights") or {}).items():
            before = evidence.get("baseline_pool_heights", {}).get(pool)
            usage = f"  {pool} uses {height:,} {'byte' if height == 1 else 'bytes'}"
            if before is not None and before != height:
                direction = "up" if height > before else "down"
                usage += f", {direction} from {before:,}"
            print(usage)
        if evidence.get("reason"):
            print(f"  {evidence['reason']}")
        for error in result.get("errors", []):
            print(f"  {error}")
        for finding in evidence.get("findings", []):
            print(f"  {finding}")
        print("Use --json for placements, input identities, assumptions and evidence.")
    return code
