# SPDX-License-Identifier: Apache-2.0
"""Compare HoldFast and Python interval first fit on a portable ArenaPlan instance."""

import argparse
import json
import sys
from importlib import import_module
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arenaplan import Instance, Placement, _search, parse_instance, pool_heights
from arenaplan.cli import read_json
from arenaplan.holdfast import HoldFastCandidate, NoFit

ROOT = Path(__file__).resolve().parents[1]


def load(root: Path) -> HoldFastCandidate:
    tools = root.resolve(strict=True) / "tools"
    entry = tools / "toolchain" / "__init__.py"
    if not entry.is_file():
        raise ValueError(f"missing HoldFast toolchain at {entry}")
    sys.path.insert(0, str(tools))
    try:
        compiler = import_module("toolchain")
    finally:
        sys.path.pop(0)
    if not compiler.__file__ or not entry.samefile(compiler.__file__):
        raise ValueError("another HoldFast toolchain is already loaded")
    return HoldFastCandidate(compiler.evaluate)


def compare(instance: Instance, candidate: HoldFastCandidate) -> Placement | None:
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
    args = parser.parse_args()
    try:
        instance = parse_instance(read_json(args.instance, {}))
        placement = compare(instance, load(args.holdfast_root))
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    print(json.dumps({
        "instance": instance.name,
        "status": "unknown" if placement is None else "checked feasible",
        "placement": placement,
        "pool_heights": None if placement is None else pool_heights(instance, placement),
    }, indent=2))


if __name__ == "__main__":
    main()
