# SPDX-License-Identifier: Apache-2.0
"""Compare HoldFast and Python interval first fit on a portable ArenaPlan instance."""

import argparse
import json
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


def prove(gallina: str) -> None:
    """Replay the scan theorems over a fresh translation of the candidate."""
    ledger = import_module("toolchain.solver_ledger")
    rocq = import_module("toolchain.rocq_cache")
    proof = ROOT / "arenaplan/proofs/HoldFastFirstFit.v"
    units = [("FirstFitSource.v", gallina), (proof.name, proof.read_text(encoding="utf-8"))]
    for name, unit in units:
        ledger.check_kernel_profile(unit)
        if ledger.ledger(unit):
            raise ValueError(f"unexpected assumptions in {name}")
    axioms, _, _ = rocq.verify_gallina_units(
        [(name, unit.encode()) for name, unit in units],
        audit_imports=("HoldFastFirstFit",),
        theorem_refs=[f"FirstFitProof.{name}" for name in THEOREMS],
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
        raise ValueError(f"{instance.name}: HoldFast {placement!r} differs from Python {expected!r}")
    return placement


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--holdfast-root", type=Path, required=True, help="trusted HoldFast checkout")
    parser.add_argument("--instance", type=Path, default=ROOT / "examples/instance.json")
    parser.add_argument("--prove", action="store_true", help="verify the first-fit scan in Rocq")
    parser.add_argument("--native", action="store_true", help="also compile and compare u64 HoldFast")
    args = parser.parse_args()
    try:
        instance = parse_instance(read_json(args.instance, {}))
        compiler = compiler_at(args.holdfast_root)
        candidate = HoldFastCandidate(compiler.evaluate)
        placement = compare(instance, candidate)
        if args.native:
            compare(instance, load_native(args.holdfast_root))
        if args.prove:
            prove(compiler.translate(candidate.source).gallina)
    except (ImportError, OSError, ValueError, RuntimeError, subprocess.SubprocessError, AssertionError) as error:
        parser.error(str(error))
    print(json.dumps({
        "instance": instance.name,
        **({"native_checked": True} if args.native else {}),
        **({"rocq_checked": THEOREMS} if args.prove else {}),
        "status": "unknown" if placement is None else "checked feasible",
        "placement": placement,
        "pool_heights": None if placement is None else pool_heights(instance, placement),
    }, indent=2))


if __name__ == "__main__":
    main()
