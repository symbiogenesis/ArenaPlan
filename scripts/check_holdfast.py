# SPDX-License-Identifier: Apache-2.0
"""Compare evaluated, offline and native HoldFast interval first fit on a portable ArenaPlan instance."""

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from importlib import import_module
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arenaplan import Instance, Placement, _search, parse_instance, pool_heights
from arenaplan.cli import read_json
from arenaplan.holdfast import HoldFastCandidate, NoFit, compiler_at, load_native

ROOT = Path(__file__).resolve().parents[1]
LAWS = ("fits_spec", "advance_spec", "Progress", "Minimal", "Stable", "Down",
        "bounded_fits", "bounded_advance")
CREDIT = ("credit_exact", "credit_conservation", "deadline_spec", "budget_spec")
SCAN = ("scan_spec", "fit_exists")
THEOREMS = (*LAWS, *SCAN, *CREDIT)
SEARCH = ("grid_spec", "growth_spec", "half_open", "priorities",
          "padding_spec", "hole_spec", "grid_bound", "sparse_budget", "skip_block", "subset_cost")


# Keep the public laws and counterexamples even when helper lemmas change.
REQUIRED = {
    "Contracts": (
        "barrier_sound", "late_device_blocks_barrier", "retained_alias_blocks_barrier",
        "retained_aliases_block_reuse", "drained_barrier_accepted", "late_device_barrier_rejected",
        "lexical_release_alone_is_not_reuse", "memberb_spec", "conflict_extraction_exact",
        "extracted_placement_safe", "coexisting_objects_cannot_touch_one_byte",
        "independent_slots_conflict", "exceptional_path_in_contract", "late_overlap_in_graph",
        "demo_members", "safe_layout_checked", "aliased_layout_rejected", "selection_preserves",
        "selection_nonregression", "selector_rejects_invalid_and_regressions",
        "selector_witness_valid_and_nonregressing", "invalid_baseline_violates_premise",
    ),
    "Certificates": (
        "legal_selection_has_encoded_witness", "decode_row_present", "encoded_witness_decodes_safely",
        "finite_encoding_equivalent", "unsat_excludes_every_legal_selection",
        "optimum_requires_encoding_completeness", "demo_selection_legal", "demo_assignment_satisfies",
        "conflicting_assignment_rejected",
    ),
    "Resources": (
        "required_credit_exact", "below_requirement_fails", "required_credit_app",
        "balanced_prefix_composes_by_max", "credit_conservation", "required_credit_prefix_exact",
        "run_credit_prefix_exact", "balanced_trace_restores_credit", "run_credit_app",
        "repeated_balanced_traces_fit", "resource_aware_refines_partial", "elapsed_bounds_sum",
        "release_deadline_sound", "crossing_credit_requirement", "enough_credit_guarantees_success",
        "insufficient_credit_rejected", "lost_obligation_is_not_restored",
        "equal_totals_have_different_prefix_requirements", "balanced_phases_reuse_the_larger_requirement",
        "an_unbalanced_first_phase_cannot_use_the_plain_maximum", "serial_prefixes_fit_four",
        "overlapping_prefix_exceeds_six", "equal_final_credit_does_not_equalize_peaks",
        "balanced_trace_can_require_any_credit", "final_balance_has_no_uniform_credit_bound",
        "cleanup_bound_satisfied", "delayed_cleanup_refuted", "mib_slot_full", "mib_slot_one_byte_over",
        "one_tick_over",
    ),
    "Placement": (
        "check_iff_legal", "reject_iff_illegal",
    ),
    "Query": (
        "unique_owner", "domain_covers", "layouts_cover", "valuations_exact", "verify_sound",
        "refutation_excludes_permitted",
    ),
}


def _resource_inventory(report: dict, client: str, extra: tuple[str, ...]) -> None:
    """Require one theorem in each client per pool, slot meter and release."""
    names = [f"backing_{i}" for i in range(len(report["pools"]))]
    serial = 0
    for path in report["paths"]:
        for kind, key in (("credit", "meters"), ("deadline", "releases")):
            for _ in path[key]:
                names.append(f"{kind}_{serial}")
                serial += 1
    legacy = re.findall(r"\b(?:Example|Theorem|Lemma|Corollary|Remark|Proposition|Fact)\s+(\w+)", client)
    if not names or tuple(names) != extra or legacy != names:
        raise ValueError("resource client obligations differ from the checked report")


def replay_models(dimacs: Path | None = None, placement: bytes | None = None,
                  query: bytes | None = None, resource: bytes | None = None) -> dict[str, int]:
    """Check every model and concrete client against the imported HoldFast compiler."""
    from arenaplan.resources import _render_certificates, analyze_resources, demo_resources

    def cases(module: str, *args: str) -> bytes:
        # The native compiler loads its own tests package during qualification.
        return subprocess.check_output([sys.executable, "-B", "-m", f"tests.test_{module}_proof", *args],
                                       cwd=ROOT, timeout=60)

    translate = import_module("toolchain.finite_contracts").finite_contracts
    directory = ROOT / "arenaplan/proofs"
    sources = {name: (directory / f"MemoryPlanner{name}.hf").read_bytes() for name in REQUIRED}
    units = []
    inventory = {}
    refs = []
    for name, required in REQUIRED.items():
        label = f"MemoryPlanner{name}"
        inputs = [sources[name]]
        if name == "Placement":
            inputs.append(cases("placement"))
            required = (*required, *(f"decision_{i}" for i in range(18)))
        elif name == "Query":
            inputs.insert(0, sources["Placement"])
            inputs.append(cases("query", "--dimacs", str(dimacs.resolve())) if dimacs else cases("query"))
            required = (*required, *(f"agreement_{i}" for i in range(7)),
                        "changed_bytes", "changed_bound", "missing_requirement")
        model = translate(*inputs)
        expected = "MemoryPlannerPlacement" if name == "Query" else label
        if model.name != expected or not set(required) <= set(model.theorems):
            raise ValueError(f"missing proof obligations in {label}")
        units.append((label + ".v", model.gallina.encode()))
        inventory[name] = len(model.theorems)
        refs.extend(f"{label}.{theorem}" for theorem in model.theorems)
    for label, client in (("Placement", placement), ("Query", query), ("Resources", resource)):
        if client is None:
            continue
        inputs = [sources["Resources" if label == "Resources" else "Placement"]]
        if label == "Query":
            inputs.append(sources["Query"])
        base = translate(*inputs)
        model = translate(*inputs, client)
        extra = set(model.theorems) - set(base.theorems)
        if not extra:
            raise ValueError(f"empty {label} replay")
        units.append((label + "Client.v", model.gallina.encode()))
        inventory[label + "Client"] = len(extra)
        refs.extend(f"{label}Client.{theorem}" for theorem in sorted(extra))
    raw = demo_resources()
    raw["step_bounds"]["complete"] = 4_000_000_000
    raw["reuse_deadline"] = 4_000_000_007
    report = analyze_resources(raw)
    clients = _render_certificates(report)
    concrete = translate(sources["Resources"], clients["holdfast_source"].encode())
    obligations = concrete.theorems[inventory["Resources"]:]
    _resource_inventory(report, clients["rocq_source"], obligations)
    units.append(("HoldFastResourceClient.v", concrete.gallina.encode()))
    units.append(("ResourceClient.v", clients["rocq_source"].encode()))
    for label in ("HoldFastResourceClient", "ResourceClient"):
        inventory[label] = len(obligations)
        refs.extend(f"{label}.{theorem}" for theorem in obligations)
    ledger = import_module("toolchain.solver_ledger")
    for name, source in units:
        ledger.check_kernel_profile(source.decode())
        if ledger.ledger(source.decode()):
            raise ValueError(f"unexpected assumptions in {name}")
    axioms, _, _ = import_module("toolchain.rocq_cache").verify_gallina_units(
        units, audit_imports=[name[:-2] for name, _ in units], theorem_refs=refs,
        module_name="PlannerModels", prefix="arenaplan-models-", use_cache=False)
    if axioms:
        raise ValueError(f"unexpected axioms: {axioms}")
    return inventory


def verify_compiler(root: Path) -> str:
    """Check the exact compiler before import and again before accepting evidence."""
    root = root.resolve(strict=True)
    revision = (ROOT / "scripts/holdfast-revision").read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{40}\n", revision):
        raise ValueError("malformed HoldFast qualification pin")

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(root), *args],
                                       timeout=60).strip()

    if (git("rev-parse", "--show-prefix") or
            git("rev-parse", "--verify", "HEAD^{commit}") != revision.strip()):
        raise ValueError("expected HoldFast checkout at " + revision.decode().strip())
    if git("status", "--porcelain", "--untracked-files=all", "--", "tools"):
        raise ValueError("modified or untracked HoldFast compiler files")
    return revision.decode().strip()


def properties(source: bytes, module: str):
    """Bind the checked implementation to its HoldFast laws without retyping any definitions."""
    laws = (ROOT / "arenaplan/proofs" / f"{module}.hf").read_bytes()
    header = f"// SPDX-License-Identifier: Apache-2.0\nmodule {module}Properties;\n".encode()
    if not laws.startswith(header):
        raise ValueError(f"unexpected {module} property module")
    return import_module("toolchain").check_source(source + b"\n" + laws[len(header):])


def _observation_entry(word: str, observed: str) -> str:
    """Match the original implementation under HoldFast's shared word literal optimization."""
    exports = import_module("toolchain.solver_ledger").math_exports
    base, extended = exports(word), exports(observed)
    if (not base or extended[:-1] != base
            or not re.fullmatch(r"holdfast_d[0-9]+_ObservedDecisions", extended[-1])):
        raise ValueError("expected exactly one HoldFast observation theorem")

    def implementation(unit: str, end: str) -> str:
        # Appending a theorem can cause literals to be shared across more declarations.
        literals = dict(re.findall(r"^Local Definition (holdfast_word_literal_\d+) := (.+)\.$", unit, re.MULTILINE))
        body = unit[unit.index(f"Definition {base[0]} :"):unit.index(end)]
        try:
            return re.sub(r"\bholdfast_word_literal_\d+\b", lambda m: literals[m[0]], body)
        except KeyError as error:
            raise ValueError("missing shared word literal in the HoldFast translation") from error

    if implementation(word, "End HoldFast_FirstFitU64.") != implementation(observed, f"Definition {extended[-1]} :"):
        raise ValueError("observation proof changed the original HoldFast translation")
    return f"Observed.HoldFast_FirstFitU64.{extended[-1]}"


def prove(source: bytes, word: str | None = None, observed: str | None = None,
          sweep: str | None = None, subset: str | None = None, finite: str | None = None) -> None:
    """Replay the scan theorems over a fresh translation of the candidate."""
    ledger = import_module("toolchain.solver_ledger")
    rocq = import_module("toolchain.rocq_cache")
    predicates = import_module("toolchain.hosted").predicate_proofs
    first = properties(source, "FirstFit")
    search = properties((ROOT / "arenaplan/holdfast/search.hf").read_bytes(), "Search")
    credit = properties((ROOT / "arenaplan/holdfast/credit.hf").read_bytes(), "Credit")
    units = [
        ("CreditSource.v", credit.translation.gallina),
        ("HoldFastCredit.v", predicates(credit, CREDIT, source_unit="CreditSource", proof_module="CreditProof")),
        ("FirstFitSource.v", first.translation.gallina),
        ("HoldFastFirstFit.v", predicates(first, LAWS, source_unit="FirstFitSource", proof_module="FirstFitLaws")),
        ("OrderedScan.v", import_module("toolchain.hosted_scan").ordered_scan(
            first, source_unit="FirstFitSource", property_unit="HoldFastFirstFit",
            property_module="FirstFitLaws", proof_module="FirstFitProof", step="Advance")),
        ("SearchSource.v", search.translation.gallina),
        ("HoldFastSearch.v", predicates(search, SEARCH, source_unit="SearchSource", proof_module="SearchProof")),
    ]
    refs = [f"FirstFitLaws.{name}" for name in LAWS]
    refs.extend(f"FirstFitProof.{name}" for name in SCAN)
    refs.extend(f"SearchProof.{name}" for name in SEARCH)
    refs.extend(f"CreditProof.{name}" for name in CREDIT)
    imports = ["HoldFastCredit", "HoldFastFirstFit", "OrderedScan", "HoldFastSearch"]
    if word is not None or observed is not None:
        if not word or not observed:
            raise ValueError("missing u64 proof unit")
        units.extend([("FirstFitWord.v", word), ("Observed.v", observed)])
        imports.append("Observed")
        refs.append(_observation_entry(word, observed))
    if sweep is not None:
        if not word:
            raise ValueError("missing native first-fit module")
        units.append(("Sweep.v", sweep))
        imports.extend(["FirstFitWord", "Sweep"])
        if not subset:
            raise ValueError("missing subset bound module")
        units.append(("Subset.v", subset))
        if not finite:
            raise ValueError("missing finite search module")
        units.append(("Finite.v", finite))
        imports.extend(["Subset", "Finite"])
        for source, module, operation in ((word, "FirstFitU64", "Place"), (word, "FirstFitU64", "PlaceSparse"),
                                          (sweep, "Sweep", "SweepRows"), (subset, "Subset", "SubsetBound"),
                                          (finite, "Finite", "FiniteSearch")):
            names = re.findall(rf"^Definition (holdfast_d[0-9]+_{operation}) :", source, re.MULTILINE)
            if len(names) != 1:
                raise ValueError(f"expected one translated {operation} entry")
            unit = "FirstFitWord" if module == "FirstFitU64" else module
            entry = f"{unit}.HoldFast_{module}.{names[0]}"
            refs.append(entry)
            refs.extend(f"{entry}_restores_0_{field}" for field in ("Base", "Length", "Tag", "PermRead", "PermWrite"))
    for name, unit in units:
        ledger.check_kernel_profile(unit)
        if ledger.ledger(unit):
            raise ValueError(f"unexpected assumptions in {name}")
    axioms, _, _ = rocq.verify_gallina_units(
        [(name, unit.encode()) for name, unit in units],
        audit_imports=imports,
        theorem_refs=refs,
        module_name="FirstFitProof",
        prefix="arenaplan-first-fit-",
        use_cache=False,
    )
    if axioms:
        raise ValueError(f"unexpected axioms: {axioms}")


def compare(instance: Instance, candidate: Callable[[Instance], Placement]) -> Placement | None:
    try:
        placement = candidate(instance)
    except NoFit:
        placement = None
    expected = _search.greedy(instance, {p.id: p.capacity for p in instance.pools})
    if placement != expected:
        raise ValueError(f"{instance.name}: HoldFast {placement!r} differs from offline bindings {expected!r}")
    return placement


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--holdfast-root", type=Path, required=True, help="trusted HoldFast checkout")
    parser.add_argument("--instance", type=Path, default=ROOT / "examples/instance.json")
    parser.add_argument("--prove", action="store_true", help="verify the first-fit scan in Rocq")
    parser.add_argument("--native", action="store_true", help="also compile and compare u64 HoldFast")
    parser.add_argument("--qualify", action="store_true", help="require differential and kernel replay")
    parser.add_argument("--models", action="store_true", help="audit the planner models and example clients")
    parser.add_argument("--dimacs", type=Path, help="external one-byte query for --models")
    parser.add_argument("--placement-client", type=Path, help="extra HoldFast placement cases")
    parser.add_argument("--query-client", type=Path, help="extra HoldFast query cases")
    parser.add_argument("--resource-client", type=Path, help="extra HoldFast resource cases")
    args = parser.parse_args()
    if args.models and (args.prove or args.native or args.qualify):
        parser.error("--models runs separately, and is included in --qualify")
    if not args.models and any((args.dimacs, args.placement_client, args.query_client, args.resource_client)):
        parser.error("extra inputs require --models")
    if args.qualify:
        args.native = args.prove = True
    report = {}
    try:
        if args.qualify or args.models:
            revision = verify_compiler(args.holdfast_root)
        compiler = compiler_at(args.holdfast_root)
        if args.models:
            inputs = (args.placement_client, args.query_client, args.resource_client)
            checks = replay_models(args.dimacs, *(p.read_bytes() if p else None for p in inputs))
            if verify_compiler(args.holdfast_root) != revision:
                raise ValueError("HoldFast pin changed during model replay")
            print(json.dumps({"holdfast_revision": revision, "model_checks": checks}, indent=2))
            return
        instance = parse_instance(read_json(args.instance, {}))
        candidate = HoldFastCandidate(compiler.evaluate)
        placement = compare(instance, candidate)
        if args.native:
            native = load_native(args.holdfast_root)
            compare(instance, native)
            if args.qualify:
                from scripts.qualify_holdfast import qualify

                report = qualify(args.holdfast_root, compiler, candidate, native, prove)
                report["model_checks"] = replay_models()
                if verify_compiler(args.holdfast_root) != revision:
                    raise ValueError("HoldFast pin changed during qualification")
                report["holdfast_revision"] = revision
        if args.prove and not args.qualify:
            prove(candidate.source)
    except (ImportError, OSError, ValueError, RuntimeError, subprocess.SubprocessError, AssertionError) as error:
        parser.error(str(error))
    print(json.dumps({
        "instance": instance.name,
        **({"qualification": report} if args.qualify else {}),
        **({"native_checked": True} if args.native else {}),
        **({"rocq_checked": (*THEOREMS, *SEARCH, "FirstFitU64.ObservedDecisions") if args.qualify else (*THEOREMS, *SEARCH)}
           if args.prove else {}),
        "status": "unknown" if placement is None else "checked feasible",
        "placement": placement,
        "pool_heights": None if placement is None else pool_heights(instance, placement),
    }, indent=2))


if __name__ == "__main__":
    main()
