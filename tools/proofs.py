# SPDX-License-Identifier: Apache-2.0
"""Replay the HoldFast laws, models and span restoration proofs in Rocq."""

import argparse
from pathlib import Path

from generate import compiler, load

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("root", type=Path, help="pinned HoldFast checkout")
    args = cli.parse_args()
    with compiler(args.root) as host:
        from toolchain import hosted_scan, rocq_cache
        from toolchain.finite_contracts import finite_contracts

        host.hosted_scan, host.rocq_cache = hosted_scan, rocq_cache
        host.finite_contracts, host.print = finite_contracts, print
        load(host, "tools/proofs.hf").Replay()
