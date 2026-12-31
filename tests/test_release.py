# SPDX-License-Identifier: Apache-2.0
"""Exercise the publication checks without contacting PyPI or running uv."""

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import check_release as release

WHEEL = f"{release.STEM}-cp315-cp315-manylinux_2_28_aarch64.whl"
SDIST = f"{release.STEM}.tar.gz"
HASHES = {WHEEL: "1" * 64, SDIST: "2" * 64}


def pypi_response(files, version=release.VERSION):
    return io.BytesIO(json.dumps({
        "info": {"name": "arenaplan", "version": version},
        "urls": files,
    }).encode())


class TestRelease(unittest.TestCase):
    def setUp(self):
        self.files = [{"filename": name, "digests": {"sha256": digest}, "yanked": False}
                      for name, digest in HASHES.items()]
        self.dist = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.dist / WHEEL).touch()
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(sys, "argv", ["check_release.py", "--dist", str(self.dist), "--published"]))
        self.archives = self.enterContext(patch.object(release, "check_archives", return_value=HASHES))
        self.fetch = self.enterContext(patch.object(release, "urlopen"))
        self.sleep = self.enterContext(patch.object(release.time, "sleep"))
        self.run = self.enterContext(patch.object(release.subprocess, "check_output"))

    def test_python_requirement(self):
        self.assertEqual(release.PROJECT["requires-python"], ">=3.15")
        prefix = "Programming Language :: Python :: 3."
        minors = [int(c.removeprefix(prefix)) for c in release.PROJECT["classifiers"]
                  if c.startswith(prefix)]
        self.assertEqual(min(minors), 15)

        wheel = release.ROOT / "dist" / WHEEL
        header = b"Requires-Python: >=3.15\n"
        release.check_python_requirement(wheel, header)
        for metadata in (b"", b"Requires-Python: >=3.14\n", header * 2):
            with self.subTest(metadata=metadata), self.assertRaisesRegex(ValueError, "Requires-Python"):
                release.check_python_requirement(wheel, metadata)

    def test_public_install_pins_reviewed_wheel_and_replays_examples(self):
        self.fetch.return_value = pypi_response(self.files[::-1])
        self.enterContext(patch.dict(os.environ, {"UV_INDEX": "private", "UV_FIND_LINKS": "."}))

        def installed(command, *, cwd, env):
            if "install" in command:
                self.assertEqual(env["UV_DEFAULT_INDEX"], "https://pypi.org/simple/")
                self.assertNotIn("UV_INDEX", env)
                self.assertNotIn("UV_FIND_LINKS", env)
                for flag in ("--no-cache", "--no-config", "--require-hashes", "--only-binary"):
                    self.assertIn(flag, command)
                pin = command[command.index("-r") + 1].read_text(encoding="utf-8").strip()
                self.assertEqual(pin, f"arenaplan=={release.VERSION} --hash=sha256:{HASHES[WHEEL]}")
            elif "-c" in command:
                return release.VERSION.encode()
            elif "demo" in command:
                return json.dumps({"evidence": {"baseline_pool_heights": {"scratch": 28 << 20},
                                                 "pool_heights": {"scratch": 16 << 20}}}).encode()
            elif "plan" in command or "verify" in command:
                return (b'{"evidence":{"baseline_pool_heights":{"scratch":9},'
                        b'"pool_heights":{"scratch":7},"status":"checked optimal"}}')
            return b""

        self.run.side_effect = installed
        release.main()
        self.archives.assert_called_once_with([self.dist / WHEEL], self.dist / SDIST)
        self.fetch.assert_called_once_with(
            f"https://pypi.org/pypi/arenaplan/{release.VERSION}/json", timeout=30)
        self.assertIn("verify", self.run.call_args.args[0])

    def test_all_platform_wheels_pinned(self):
        second = f"{release.STEM}-cp315-cp315-win_amd64.whl"
        (self.dist / second).touch()
        self.archives.return_value = {**HASHES, second: "3" * 64}
        self.fetch.return_value = pypi_response([*self.files, {
            "filename": second, "digests": {"sha256": "3" * 64}, "yanked": False,
        }])
        with patch.object(release, "check_install") as install:
            release.main()
        install.assert_called_once()
        self.assertEqual(install.call_args.kwargs["hashes"], [HASHES[WHEEL], "3" * 64])

    def test_refuse_different_release_before_install(self):
        wheel, sdist = self.files
        for files in ([wheel, sdist, wheel], [wheel, sdist, {**wheel, "filename": "other.whl"}],
                      [wheel, {**sdist, "yanked": True}],
                      [{**wheel, "digests": sdist["digests"]}, sdist],
                      [wheel, {**sdist, "digests": wheel["digests"]}]):
            with self.subTest(files=files), self.assertRaises(ValueError):
                self.fetch.return_value = pypi_response(files)
                release.main()
        self.fetch.return_value = pypi_response(self.files, version="wrong")
        with self.assertRaisesRegex(ValueError, "expected PyPI release"):
            release.main()
        self.sleep.assert_not_called()
        self.run.assert_not_called()

    def test_wait_for_both_files(self):
        self.fetch.side_effect = [HTTPError("url", 404, "not found", {}, None),
                                  pypi_response(self.files[:1]), pypi_response(self.files)]
        with patch.object(release, "check_install") as install:
            release.main()
        self.assertEqual(self.sleep.call_count, 2)
        install.assert_called_once()

    def test_stop_waiting_for_an_incomplete_release(self):
        self.fetch.side_effect = lambda *args, **kwargs: pypi_response(self.files[1:])
        with self.assertRaisesRegex(ValueError, "missing PyPI files"):
            release.main()
        self.assertEqual(self.fetch.call_count, 5)
        self.run.assert_not_called()

    def test_offline_install_uses_archives_only(self):
        with patch.object(sys, "argv", ["check_release.py", "--dist", str(self.dist), "--offline"]), \
                patch.object(release, "check_install") as install:
            release.main()
        self.assertEqual([args.args for args in install.call_args_list],
                         [(["uv", "--offline"], self.dist / name) for name in HASHES])
        self.fetch.assert_not_called()


class TestNativeWheel(unittest.TestCase):
    def test_native_tag_alone_is_insufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / WHEEL
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("arenaplan/_holdfast.py", "")
            with self.assertRaisesRegex(ValueError, "native HoldFast extension"):
                release.check_archives([wheel], Path(tmp) / SDIST)
