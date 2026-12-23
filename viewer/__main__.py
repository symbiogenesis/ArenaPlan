# SPDX-License-Identifier: Apache-2.0
"""Write an interactive offline layout comparison. Omit all inputs for the pipeline demo."""

import argparse
from pathlib import Path

import arenaplan as ap
from arenaplan.cli import read_json
from viewer import comparison, demo, render


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m viewer", description=__doc__)
    parser.add_argument("--instance", type=Path, help="ArenaPlan instance JSON")
    parser.add_argument("--baseline", type=Path, help="baseline placement or result JSON")
    parser.add_argument("--selected", type=Path, help="selected placement or result JSON")
    parser.add_argument("--output", type=Path, required=True, help="standalone output HTML file")
    args = parser.parse_args(argv)
    inputs = (args.instance, args.baseline, args.selected)
    if any(inputs) and not all(inputs):
        parser.error("supply --instance, --baseline and --selected together")
    try:
        if all(inputs):
            if args.output.exists() and any(args.output.samefile(path) for path in inputs):
                parser.error("output must differ from the input files")
            instance, baseline, selected = (read_json(path, {}) for path in inputs)
            scenarios = [comparison(ap.parse_instance(instance), baseline, selected)]
        else:
            scenarios = demo()
        args.output.write_text(render(scenarios), encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
