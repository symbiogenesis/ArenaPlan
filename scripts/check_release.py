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
import time
import tomllib
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
VERSION = PROJECT["version"]
STEM = f"arenaplan-{VERSION}"


def check_python_requirement(archive: Path, metadata: bytes) -> None:
    headers = BytesHeaderParser().parsebytes(metadata)
    expected = PROJECT["requires-python"]
    if headers.get_all("Requires-Python") != [expected]:
        raise ValueError(f"{archive.name} must declare Requires-Python: {expected}")


def check_archives(wheel: Path, sdist: Path) -> dict[str, str]:
    """Compare shipped source bytes without extracting either archive."""
    licenses = {"LICENSE.md", "LICENSE-docs.md", "NOTICE"}
    package = {"arenaplan/py.typed"}
    package.update(path.relative_to(ROOT).as_posix() for path in (ROOT / "arenaplan").rglob("*")
                   if path.suffix in {".py", ".cpp", ".h", ".rs", ".json", ".v", ".hf"})
    models = {f"arenaplan/proofs/MemoryPlanner{name}.hf"
              for name in ("Contracts", "Resources", "Certificates", "Placement", "Query")}
    if not models <= package or any(name.endswith(".v") for name in package) or not any(
            name.endswith(".cpp") for name in package):
        raise ValueError("expected HoldFast planner models and native sources without legacy proof files")
    extras = {"CHANGELOG.md", "CONTRIBUTING.md", "README.md"}
    for directory in ("examples", "docs", "tests", "viewer", "scripts", "schemas", "benchmarks"):
        extras.update(path.relative_to(ROOT).as_posix() for path in (ROOT / directory).rglob("*")
                      if path.is_file() and "__pycache__" not in path.parts)
    with zipfile.ZipFile(wheel) as archive:
        if any(name.endswith(".v") for name in archive.namelist()):
            raise ValueError("unexpected legacy proof in wheel")
        check_python_requirement(wheel, archive.read(f"{STEM}.dist-info/METADATA"))
        for name in sorted(package | licenses):
            member = f"{STEM}.dist-info/licenses/{name}" if name in licenses else name
            if archive.read(member) != (ROOT / name).read_bytes():
                raise ValueError(f"{wheel.name} differs from checkout at {member}")
    with tarfile.open(sdist, "r:gz") as archive:
        if any(name.endswith(".v") for name in archive.getnames()):
            raise ValueError("unexpected legacy proof in source distribution")
        metadata = archive.extractfile(f"{STEM}/PKG-INFO")
        if metadata is None:
            raise ValueError(f"{sdist.name} lacks release metadata")
        check_python_requirement(sdist, metadata.read())
        # uv reformats pyproject.toml when building the source distribution.
        config = archive.extractfile(f"{STEM}/pyproject.toml")
        if config is None or tomllib.load(config)["project"] != PROJECT:
            raise ValueError(f"{sdist.name} differs from checkout in [project]")
        for name in sorted(package | licenses | extras):
            member = archive.extractfile(f"{STEM}/{name}")
            if member is None or member.read() != (ROOT / name).read_bytes():
                raise ValueError(f"{sdist.name} differs from checkout at {name}")
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (wheel, sdist)}
    for name, digest in hashes.items():
        print(f"{digest}  {name}")
    return hashes


def missing_files(release: dict, hashes: dict[str, str]) -> set[str]:
    """Reject any unreviewed file immediately, even during a partial upload."""
    info = release["info"]
    if info["name"] != "arenaplan" or info["version"] != VERSION:
        raise ValueError(f"expected PyPI release {STEM}")
    missing = set(hashes)
    for entry in release["urls"]:
        name = entry["filename"]
        if name not in missing or entry["yanked"] is not False:
            raise ValueError(f"unexpected, duplicate or yanked PyPI file: {name}")
        if entry["digests"]["sha256"] != hashes[name]:
            raise ValueError(f"PyPI SHA-256 differs from reviewed file: {name}")
        missing.remove(name)
    return missing


def check_published(hashes: dict[str, str]) -> None:
    """Allow a short delay while PyPI makes both reviewed files visible."""
    url = f"https://pypi.org/pypi/arenaplan/{VERSION}/json"
    for delay in (0, 5, 10, 20, 30):
        if delay:
            print(f"Waiting {delay}s for {STEM} on PyPI", flush=True)
            time.sleep(delay)
        try:
            with urlopen(url, timeout=30) as response:
                missing = missing_files(json.load(response), hashes)
        except HTTPError as error:
            if error.code != 404:
                raise
            error.close()
            missing = set(hashes)
        if not missing:
            print(f"Both reviewed files match {url}")
            return
    raise ValueError(f"missing PyPI files: {sorted(missing)}")


def check_install(uv: list[str], source: Path | str, *, sha256: str | None = None) -> None:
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
            if not sha256:
                raise ValueError("public installation requires the reviewed wheel hash")
            requirements = work / "requirements.txt"
            requirements.write_text(f"{source} --hash=sha256:{sha256}\n", encoding="utf-8")
            install = ("--require-hashes", "--only-binary", ":all:", "-r", requirements)
        else:
            install = (source,)
        env["PYTHONNOUSERSITE"] = "1"

        def run(*command: Path | str) -> bytes:
            return subprocess.check_output(command, cwd=work, env=env)

        run(*uv, "venv", "--python", sys.executable, "venv")
        scripts = work / "venv" / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        cli = scripts / ("arenaplan.exe" if os.name == "nt" else "arenaplan")
        run(*uv, "pip", "install", "--python", python, "--no-deps", *install)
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
    phase.add_argument("--published", action="store_true",
                       help="compare PyPI with the reviewed --dist archives and install by version")
    args = parser.parse_args()
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ["GITHUB_REF_NAME"] != f"v{VERSION}":
        parser.error(f"expected tag v{VERSION}")
    if args.published and (args.build or args.offline):
        parser.error("--published cannot be combined with --build or --offline")
    uv = ["uv", "--offline"] if args.offline else ["uv"]
    dist = args.dist.resolve()
    if args.build:
        subprocess.run([*uv, "build", "--out-dir", dist], cwd=ROOT, check=True)
    wheel = dist / f"{STEM}-py3-none-any.whl"
    sdist = dist / f"{STEM}.tar.gz"
    if not args.installs_only:
        hashes = check_archives(wheel, sdist)
        if args.published:
            check_published(hashes)
            check_install(["uv", "--no-cache", "--no-config"], f"arenaplan=={VERSION}",
                          sha256=hashes[wheel.name])
            return
    if not args.archives_only:
        for source in wheel, sdist:
            check_install(uv, source)


if __name__ == "__main__":
    main()
