# SPDX-License-Identifier: Apache-2.0
"""Check the release files against this checkout and exercise each clean install."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
VERSION = PROJECT["version"]
STEM = f"arenaplan-{VERSION}"


def check_archives(wheel: Path, sdist: Path) -> None:
    """Compare shipped source bytes without extracting either archive."""
    licenses = {"LICENSE.md", "LICENSE-docs.md", "NOTICE"}
    package = {"arenaplan/py.typed"}
    package.update(path.relative_to(ROOT).as_posix() for path in (ROOT / "arenaplan").rglob("*")
                   if path.suffix in {".py", ".cpp", ".h", ".rs", ".json", ".v"})
    if not any(name.endswith(".v") for name in package) or not any(
            name.endswith(".cpp") for name in package):
        raise ValueError("checkout lacks proof or native source files")
    extras = {"CHANGELOG.md", "CONTRIBUTING.md", "README.md", "PLAN.md"}
    for directory in ("examples", "docs", "tests", "viewer", "scripts", "schemas", "benchmarks"):
        extras.update(path.relative_to(ROOT).as_posix() for path in (ROOT / directory).rglob("*")
                      if path.is_file() and "__pycache__" not in path.parts)
    with zipfile.ZipFile(wheel) as archive:
        for name in sorted(package | licenses):
            member = f"{STEM}.dist-info/licenses/{name}" if name in licenses else name
            if archive.read(member) != (ROOT / name).read_bytes():
                raise ValueError(f"{wheel.name} differs from checkout at {member}")
    with tarfile.open(sdist, "r:gz") as archive:
        for name in sorted(package | licenses | extras):
            member = archive.extractfile(f"{STEM}/{name}")
            if member is None or member.read() != (ROOT / name).read_bytes():
                raise ValueError(f"{sdist.name} differs from checkout at {name}")
    for path in wheel, sdist:
        print(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")


def check_install(uv: list[str], source: Path | str) -> None:
    """Check the installed entry point and replay its saved result via python -m."""
    with tempfile.TemporaryDirectory(prefix="arenaplan-install-") as temporary:
        work = Path(temporary)
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            env.pop(key, None)
        if isinstance(source, str):
            # Resolve the public version against PyPI even on a build host
            # configured to use extra indexes or local distributions.
            for key in ("UV_DEFAULT_INDEX", "UV_INDEX", "UV_INDEX_URL",
                        "UV_EXTRA_INDEX_URL", "UV_FIND_LINKS"):
                env.pop(key, None)
            env["UV_DEFAULT_INDEX"] = "https://pypi.org/simple/"
        env["PYTHONNOUSERSITE"] = "1"

        def run(*command: Path | str) -> bytes:
            return subprocess.check_output(command, cwd=work, env=env)

        run(*uv, "venv", "--python", sys.executable, "venv")
        scripts = work / "venv" / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        cli = scripts / ("arenaplan.exe" if os.name == "nt" else "arenaplan")
        run(*uv, "pip", "install", "--python", python, "--no-deps", source)
        version = run(python, "-I", "-c",
                      "from importlib.metadata import version; print(version('arenaplan'))")
        if version.decode().strip() != VERSION:
            raise ValueError(f"expected {VERSION}, installed {version!r}")
        demo = json.loads(run(cli, "demo", "--json"))["evidence"]
        if (demo["baseline_pool_heights"] != {"scratch": 28 << 20}
                or demo["pool_heights"] != {"scratch": 16 << 20}):
            raise ValueError(f"unexpected worker layout in {source}")
        instance = ROOT / "examples/instance.json"
        result = run(cli, "plan", "--instance", instance, "--baseline", ROOT / "examples/baseline.json",
                     "--two-stack", "--two-stack-max-objects", "3", "--certify", "--json")
        evidence = json.loads(result)["evidence"]
        if (evidence["baseline_pool_heights"] != {"scratch": 9}
                or evidence["pool_heights"] != {"scratch": 7}
                or evidence["status"] != "checked optimal"):
            raise ValueError(f"unexpected pipeline layout in {source}")
        (work / "result.json").write_bytes(result)
        verified = run(python, "-I", "-m", "arenaplan", "verify", "--instance", instance,
                       "--evidence", "result.json", "--json")
        if json.loads(verified)["evidence"]["status"] != "checked optimal":
            raise ValueError(f"failed to replay pipeline in {source}")
        print(f"{source} passed in a clean environment on {sys.version}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--build", action="store_true", help="build both files first using uv")
    parser.add_argument("--offline", action="store_true", help="disable network access in uv")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--archives-only", action="store_true", help="inspect both archives without installing")
    phase.add_argument("--installs-only", action="store_true", help="use already inspected files")
    phase.add_argument("--published", action="store_true", help="install this exact version from PyPI")
    args = parser.parse_args()
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ["GITHUB_REF_NAME"] != f"v{VERSION}":
        parser.error(f"expected tag v{VERSION}")
    if args.published:
        if args.build or args.offline:
            parser.error("--published cannot be combined with --build or --offline")
        check_install(["uv", "--no-cache", "--no-config"], f"arenaplan=={VERSION}")
        return
    uv = ["uv", "--offline"] if args.offline else ["uv"]
    dist = args.dist.resolve()
    if args.build:
        subprocess.run([*uv, "build", "--out-dir", dist], cwd=ROOT, check=True)
    wheel = dist / f"{STEM}-py3-none-any.whl"
    sdist = dist / f"{STEM}.tar.gz"
    if not args.installs_only:
        check_archives(wheel, sdist)
    if not args.archives_only:
        for source in wheel, sdist:
            check_install(uv, source)


if __name__ == "__main__":
    main()
