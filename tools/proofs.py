# SPDX-License-Identifier: Apache-2.0
"""Replay the HoldFast laws, models and span restoration proofs in Rocq."""

import argparse
from hashlib import sha256
from pathlib import Path

from generate import compiler

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PROOFS = ROOT / "proofs"
TESTS = ROOT / "tests"


def replay(root: Path) -> None:
    with compiler(root) as host:
        hf = host.toolchain
    from toolchain import elaborate, hosted, hosted_scan, parser, rocq_cache, solver_ledger
    from toolchain.finite_contracts import finite_contracts

    units = {}
    refs = []

    # Check predicates against the actual source definitions in one pure module.
    for stem, name, laws in (
        ("credit", "Credit", "credit_exact credit_conservation deadline_spec budget_spec"),
        ("search", "Search", "grid_spec growth_spec half_open priorities padding_spec hole_spec "
                             "grid_bound sparse_budget skip_block subset_cost"),
        ("first_fit", "FirstFit", "fits_spec advance_spec Progress Minimal Stable Down "
                                  "bounded_fits bounded_advance"),
    ):
        source = (SRC / f"{stem}.hf").read_bytes()
        properties = (PROOFS / f"{name}.hf").read_bytes()
        header = f"// SPDX-License-Identifier: Apache-2.0\nmodule {name}Properties;\n".encode()
        if not properties.startswith(header):
            raise ValueError(f"unexpected property module for {name}")
        checked = hf.check_source(source + b"\n" + properties[len(header):])
        unit, proof = name + "Source", name + "Laws"
        units[unit] = checked.translation.gallina
        units[name + "Properties"] = hosted.predicate_proofs(
            checked, tuple(laws.split()), source_unit=unit, proof_module=proof)
        refs.extend(f"{proof}.{law}" for law in laws.split())
        if name == "FirstFit":
            units["OrderedScan"] = hosted_scan.ordered_scan(
                checked, source_unit=unit, property_unit="FirstFitProperties",
                property_module=proof, proof_module="ScanProof", step="Advance")
            refs.extend(("ScanProof.scan_spec", "ScanProof.fit_exists"))

    # The finite contract elaborator takes a chain of modules in import order.
    placement = PROOFS / "MemoryPlannerPlacement.hf"
    for name, cases in (("Contracts", None), ("Certificates", None), ("Resources", "resource"),
                        ("Placement", "placement"), ("Query", "query")):
        unit = "MemoryPlanner" + name
        inputs = [PROOFS / f"{unit}.hf"]
        if name == "Query":
            inputs.insert(0, placement)
        if cases:
            inputs.append(TESTS / f"{cases}_cases.hf")
        model = finite_contracts(*(path.read_bytes() for path in inputs))
        units[unit] = model.gallina
        refs.extend(f"{unit}.{law}" for law in model.theorems)

    with parser.cached_build(root.resolve()) as build:
        for path, entries in (
            (SRC / "first_fit_u64.hf", ("SetBuffer", "GetOffset", "PlanBytes", "Place", "PlaceSparse")),
            (SRC / "sweep.hf", ("SweepRows",)),
            (SRC / "subset.hf", ("SubsetBound",)),
            (SRC / "finite.hf", ("FiniteSearch",)),
            (TESTS / "consumer.hf", ("Operation", "Argument", "Accept")),
        ):
            source = path.read_bytes()
            parsed = parser.parse_source(build, source, surface=True)
            native = elaborate.elaborate(source, parsed)
            if native.source_sha256 != sha256(source).hexdigest():
                raise ValueError(f"stale translation of {path}")
            unit = native.module
            units[unit] = native.gallina
            exports = solver_ledger.math_exports(native.gallina)
            for name in entries:
                symbols = [s for s in exports if s.endswith("_" + name)]
                if len(symbols) != 1:
                    raise ValueError(f"expected one translation of {unit}.{name}")
                ref = f"{unit}.{hf.gallina_module_name(unit)}.{symbols[0]}"
                refs.append(ref)
                if path.parent == SRC and name not in ("PlanBytes", "GetOffset"):
                    for field in ("Base", "Length", "Tag", "PermRead", "PermWrite"):
                        refs.append(f"{ref}_restores_0_{field}")

    for name, code in units.items():
        solver_ledger.check_kernel_profile(code)
        if solver_ledger.ledger(code):
            raise ValueError(f"unexpected assumptions in {name}")
    axioms, _, _ = rocq_cache.verify_gallina_units(
        [(name + ".v", code.encode()) for name, code in units.items()],
        audit_imports=list(units), theorem_refs=refs, module_name="ArenaPlan", use_cache=False)
    if axioms:
        raise ValueError(f"unexpected axioms {axioms}")
    print(f"Checked {len(refs)} declarations in {len(units)} Rocq units")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="pinned HoldFast checkout")
    replay(cli.parse_args().root)
