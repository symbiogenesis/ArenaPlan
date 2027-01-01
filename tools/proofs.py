# SPDX-License-Identifier: Apache-2.0
"""Replay HoldFast proofs and optionally check a freshly built CPython extension."""

import argparse
from importlib.machinery import ExtensionFileLoader, PathFinder
from importlib.util import module_from_spec
from pathlib import Path

from generate import compiler, load, require

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("root", type=Path, help="pinned HoldFast checkout")
    cli.add_argument("--extension", type=Path, help="directory containing the compiled arenaplan module")
    args = cli.parse_args()
    with compiler(args.root) as host:
        from toolchain import hosted_scan, rocq_cache
        from toolchain.finite_contracts import finite_contracts

        host.hosted_scan, host.rocq_cache = hosted_scan, rocq_cache
        host.finite_contracts, host.print = finite_contracts, print
        load(host, "tools/proofs.hf").Replay()
        if args.extension:
            from toolchain import arena_lifetimes, arena_placement

            spec = PathFinder.find_spec("arenaplan", [str(args.extension.resolve(strict=True))])
            require(spec and isinstance(spec.loader, ExtensionFileLoader), "missing arenaplan extension")
            host.arenaplan = module_from_spec(spec)
            spec.loader.exec_module(host.arenaplan)
            host.arena_lifetimes, host.arena_placement = arena_lifetimes, arena_placement
            load(host, "tests/placement.hf").CheckPlacement()
