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
THEOREMS = ("fits_spec", "advance_spec", "scan_spec", "fit_exists",
            "bounded_fits", "bounded_advance")
SEARCH = ("grid_spec", "growth_spec", "half_open", "priorities",
          "padding_spec", "hole_spec", "grid_bound", "sparse_budget", "skip_block", "subset_cost")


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


def prove(gallina: str, word: str | None = None, observed: str | None = None,
          sweep: str | None = None, subset: str | None = None, finite: str | None = None) -> None:
    """Replay the scan theorems over a fresh translation of the candidate."""
    ledger = import_module("toolchain.solver_ledger")
    rocq = import_module("toolchain.rocq_cache")
    proof = ROOT / "arenaplan/proofs/HoldFastFirstFit.v"
    units = [("FirstFitSource.v", gallina), (proof.name, proof.read_text(encoding="utf-8"))]
    refs = [f"FirstFitProof.{name}" for name in THEOREMS]
    search = ROOT / "arenaplan/holdfast/search.hf"
    policy = proof.with_name("HoldFastSearch.v")
    units.extend([("SearchSource.v", import_module("toolchain").translate(search.read_bytes()).gallina),
                  (policy.name, policy.read_text(encoding="utf-8"))])
    refs.extend(f"SearchProof.{name}" for name in SEARCH)
    imports = ["HoldFastFirstFit", "HoldFastSearch"]
    if word is not None or observed is not None:
        if not word or not observed:
            raise ValueError("missing u64 proof unit")
        units.extend([("FirstFitWord.v", word), ("Observed.v", observed)])
        imports.append("Observed")
        refs.append("Observed.decisions")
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
            entry = f"HoldFast_{module}.{names[0]}"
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
    args = parser.parse_args()
    if args.qualify:
        args.native = args.prove = True
    report = {}
    try:
        instance = parse_instance(read_json(args.instance, {}))
        if args.qualify:
            revision = verify_compiler(args.holdfast_root)
        compiler = compiler_at(args.holdfast_root)
        candidate = HoldFastCandidate(compiler.evaluate)
        placement = compare(instance, candidate)
        if args.native:
            native = load_native(args.holdfast_root)
            compare(instance, native)
            if args.qualify:
                from scripts.qualify_holdfast import qualify

                report = qualify(args.holdfast_root, compiler, candidate, native, prove)
                if verify_compiler(args.holdfast_root) != revision:
                    raise ValueError("HoldFast pin changed during qualification")
                report["holdfast_revision"] = revision
        if args.prove and not args.qualify:
            prove(compiler.translate(candidate.source).gallina)
    except (ImportError, OSError, ValueError, RuntimeError, subprocess.SubprocessError, AssertionError) as error:
        parser.error(str(error))
    print(json.dumps({
        "instance": instance.name,
        **({"qualification": report} if args.qualify else {}),
        **({"native_checked": True} if args.native else {}),
        **({"rocq_checked": (*THEOREMS, *SEARCH, "Observed.decisions") if args.qualify else (*THEOREMS, *SEARCH)}
           if args.prove else {}),
        "status": "unknown" if placement is None else "checked feasible",
        "placement": placement,
        "pool_heights": None if placement is None else pool_heights(instance, placement),
    }, indent=2))


if __name__ == "__main__":
    main()
