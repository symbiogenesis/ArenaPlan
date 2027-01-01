# SPDX-License-Identifier: Apache-2.0
"""Run the hosted HoldFast cases against the installed CPython extension."""

from hashlib import sha256
from pathlib import Path
from runpy import run_path

source = Path(__file__).with_suffix(".hf")
module = source.parents[1] / "generated/binding.py"
revision = (source.parents[1] / "tools/holdfast-revision").read_text().strip()
digest = sha256(source.read_bytes()).hexdigest()
stamp = f"# Generated from tests/binding.hf by HoldFast {revision}\n# binding.hf SHA256 {digest}\n"
if stamp.encode() not in module.read_bytes()[:256]:
    raise SystemExit("Regenerate the binding tests with tools/generate.py (see CONTRIBUTING.md)")
run_path(str(module), run_name="__main__")
