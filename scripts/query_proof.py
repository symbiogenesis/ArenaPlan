# SPDX-License-Identifier: Apache-2.0
"""Emit a HoldFast check of a small concrete ArenaPlan SAT query."""

import argparse
import hashlib
from pathlib import Path

from arenaplan import Instance, parse_instance
from arenaplan.certificates import ENCODING_VERSION, encode
from arenaplan.cli import read_json
from scripts.placement_proof import Translate, pairs, sequence

IMPORTS = """// SPDX-License-Identifier: Apache-2.0
module QueryCases;
import MemoryPlannerQuery;
"""


def emit_case(data: Instance, *, objective_bound: int | None = None,
              pool_limits: dict[str, int] | None = None, dimacs: bytes | None = None,
              index: int = 0) -> str:
    if type(index) is not int or index < 0:
        raise ValueError("invalid example index")
    encoding = encode(data, objective_bound=objective_bound, pool_limits=pool_limits)
    # The independent proof considers all bit vectors and all addresses,
    # including invalid ones. Refuse an oversized product before generating it.
    if encoding.version != ENCODING_VERSION or encoding.variable_count > 14:
        raise ValueError("query exceeds the small Rocq replay budget")
    count = 1 << encoding.variable_count
    choices = sum(p.capacity + 1 for p in data.pools)
    for _ in data.buffers:
        count *= choices
        if count > 16384:
            break
    if count > 16384 or len(data.buffers) > 16:
        raise ValueError("query exceeds the small Rocq replay budget")
    if dimacs is None:
        dimacs = encoding.dimacs().encode("ascii")
    elif dimacs != encoding.dimacs().encode("ascii"):
        raise ValueError("saved DIMACS differs from this query")
    translator = Translate()
    instance = translator.instance(data)
    caps = pairs((translator.name(p.id), p.capacity if pool_limits is None else pool_limits[p.id])
                 for p in data.pools)
    bound = "None" if objective_bound is None else f"Some({objective_bound + 1})"
    clauses = sequence(sequence(f"({'true' if lit > 0 else 'false'}, {abs(lit)})" for lit in clause)
                       for clause in encoding.clauses)
    cells = sequence(
        f"({variable}, Row({translator.name(b.id)}, {translator.name(pool)}, {offset}))"
        for i, b in enumerate(data.buffers)
        for variable, (pool, offset) in zip(encoding.groups[i], encoding.buffer_choices[i], strict=True))
    inputs = f"problem_{index}(), formula_{index}(), bytes_{index}()"
    return "\n".join([
        "",
        f"// Instance {encoding.instance_digest}. DIMACS {hashlib.sha256(dimacs).hexdigest()}.",
        f"public definition Instance problem_{index}() => {instance};",
        f"public definition Query formula_{index}() =>",
        f"    Query({caps}, {bound}, {encoding.variable_count}, {clauses}, {cells});",
        f"public definition List<Nat> bytes_{index}() => {sequence(dimacs)};",
        f"public theorem agreement_{index}()",
        f"    ensures corresponds({inputs})",
        f"    proof by Use(verify_sound({inputs}), Evaluate());",
        "",
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", type=Path)
    parser.add_argument("--objective-bound", type=int)
    parser.add_argument("--pool-limits", type=Path, help="JSON object mapping pools to byte limits")
    parser.add_argument("--dimacs", type=Path, help="saved DIMACS file to compare byte for byte")
    args = parser.parse_args()
    data = parse_instance(read_json(args.instance, {}))
    limits = read_json(args.pool_limits, {}) if args.pool_limits else None
    if args.pool_limits and not isinstance(limits, dict):
        parser.error("pool limits must be an object")
    source = emit_case(data, pool_limits=limits, objective_bound=args.objective_bound,
                       dimacs=args.dimacs.read_bytes() if args.dimacs else None)
    print(IMPORTS + source, end="")


if __name__ == "__main__":
    main()
