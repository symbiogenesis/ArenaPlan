# SPDX-License-Identifier: Apache-2.0
"""Bootstrap the pinned HoldFast compiler and check or regenerate ArenaPlan."""

import argparse
import re
import subprocess
import sys
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(host, filename: str):
    """Run only the repository's trusted hosted sources, with explicit imports."""
    source = ROOT / filename
    code = host.emit(host.parse(source.read_bytes()))
    with TemporaryDirectory() as tmp:
        script = Path(tmp) / f"{source.name}.py"
        script.write_bytes(code.encode())
        return SimpleNamespace(**run_path(str(script), init_globals={"Host": host}))


@contextmanager
def compiler(root: Path):
    """Check the pin before importing any compiler code or emitting hosted functions."""
    root = root.resolve(strict=True)
    revision = (ROOT / "tools/holdfast-revision").read_text().strip()
    git = ["git", "--no-replace-objects", "-C", str(root)]
    if (not re.fullmatch("[0-9a-f]{40}", revision)
            or subprocess.check_output([*git, "rev-parse", "--show-prefix"]).strip()
            or subprocess.check_output([*git, "rev-parse", "HEAD"]).decode().strip() != revision
            or subprocess.check_output([*git, "status", "--porcelain", "--untracked-files=all", "--", "tools"])):
        raise ValueError(f"expected a clean HoldFast compiler at {revision}")
    tools = root / "tools"
    sys.path.insert(0, str(tools))
    import toolchain
    from toolchain import cheriasm_pin

    cheriasm_pin.prepare(tools)
    from toolchain import (
        contract_diff,
        elaborate,
        hosted,
        parser,
        signature_fields,
        solver_ledger,
        surface_host,
    )

    with parser.cached_build(root) as build:
        host = SimpleNamespace(
            root=ROOT, Path=Path, Any=Any, revision=revision, require=require, sha256=sha256, toolchain=toolchain,
            parse=partial(parser.parse_source, build, surface=True), emit=surface_host.emit,
            elaborate=elaborate.elaborate, public_interface=contract_diff.public_interface,
            signature=signature_fields.search_fields, hosted=hosted, solver_ledger=solver_ledger,
        )
        kernels = load(host, "tools/kernels.hf")
        host.Kernels, host.Native = kernels.Kernels, kernels.Native
        yield host


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path, help="HoldFast checkout")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    with compiler(args.root) as host:
        from toolchain.sync_lowering import lower_module

        host.re, host.lower = re, lower_module
        load(host, "tools/generate.hf").Generate(args.write)
