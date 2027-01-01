# SPDX-License-Identifier: Apache-2.0
# Generated from tools/release.hf by HoldFast 4004a2db1b62cf91a9bc4ffb67f2a288636a03b5
# release.hf SHA256 b5a30ac204d76a4d781930e3836adab5ec1b918fc3863bee9b642dedc779d6b0

import datetime
import os
import pathlib
import sys
import tomllib


def Main() -> None:
    project = tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8'))
    version = project['project']['version']
    if (os.environ['GITHUB_REF'] != ('refs/tags/v' + version)):
        message = (('Select tag v' + version) + ' to publish')
        sys.exit(message)
    prefix = (('## ' + version) + ' (')
    changes = pathlib.Path('CHANGELOG.md').read_text(encoding='utf-8')
    for line in changes.splitlines():
        if (not line.startswith('## ')):
            continue
        if ((not line.startswith(prefix)) or (not line.endswith(')'))):
            break
        datetime.date.fromisoformat(line.removeprefix(prefix).removesuffix(')'))
        return
    expected = (('Expected changelog heading ' + prefix) + 'YYYY-MM-DD)')
    sys.exit(expected)


if __name__ == "__main__":
    Main()
