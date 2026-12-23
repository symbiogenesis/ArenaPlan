# SPDX-License-Identifier: Apache-2.0
"""Optional pinned MiniMalloc integration. Run as python -m benchmarks.minimalloc_run."""

import hashlib
import json
from itertools import pairwise
from pathlib import Path
from typing import Any

from arenaplan import adapters, core

TIMEOUT = 5
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _problem(instance: core.Instance, mm: Any) -> adapters.MiniProblem:
    if (len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts
            or not instance.buffers or any(not b.intervals or not b.size or b.alias_of
                                           for b in instance.buffers)):
        raise core.UnsupportedError("MiniMalloc benchmark requires one unreserved pool, positive sizes "
                                    "and interval lifetimes without aliases or explicit edges")
    # Leave room in signed arithmetic for time * size and capacity bisection.
    if max(instance.pools[0].capacity, sum(b.size for b in instance.buffers),
           *(max(b.alignment, b.fixed_offset or 0, b.intervals[-1][1])
             for b in instance.buffers)) >= 1 << 31:
        raise core.UnsupportedError("MiniMalloc benchmark numerical range exceeded")
    buffers = []
    for b in instance.buffers:
        span = mm.Interval(b.intervals[0][0], b.intervals[-1][1])
        gaps = [mm.Gap(mm.Interval(end, start), None)
                for (_, end), (start, _) in pairwise(b.intervals)]
        buffers.append(mm.Buffer(b.id, span, b.size, b.alignment, gaps, b.fixed_offset, None))
    return mm.Problem(buffers, instance.pools[0].capacity)


def _solver(mm: Any, minimize: bool) -> adapters.MiniBackend:
    params = mm.SolverParams()
    params.minimize_capacity = minimize
    params.timeout = TIMEOUT
    return mm.Solver(params)


def _checked(instance: core.Instance, mm: Any, problem: adapters.MiniProblem,
             solution: adapters.MiniSolution | None) -> core.Placement:
    if solution is None:
        raise RuntimeError("MiniMalloc returned no layout (timeout or solver refusal)")
    if mm.validate(problem, solution) != mm.ValidationResult.GOOD:
        raise RuntimeError("upstream validation failed")
    rows = [{"id": b.id, "pool": instance.pools[0].id, "offset": offset}
            for b, offset in zip(instance.buffers, solution.offsets, strict=True)]
    heights = core.pool_heights(instance, rows)
    if type(solution.height) is not int or solution.height != heights[instance.pools[0].id]:
        raise RuntimeError("MiniMalloc height disagrees with the independent checker")
    return rows


def candidate(instance: core.Instance) -> core.Placement:
    """Return MiniMalloc's own solution with capacity minimization enabled."""
    import minimalloc as mm

    problem = _problem(instance, mm)
    return _checked(instance, mm, problem, _solver(mm, True).solve(problem))


def _execute(rows: core.Placement) -> list[int]:
    """Run a synthetic decode / difference filter / pairwise sum pipeline."""
    offsets = {row["id"]: row["offset"] for row in rows}
    start, middle, end = (offsets[k] for k in ("decode", "filter", "encode"))
    arena = bytearray(max(start + 4, middle + 3, end + 2))
    arena[start:start + 4] = bytes([1, 3, 6, 10])
    for index in range(3):
        arena[middle + index] = arena[start + index + 1] - arena[start + index]
    for index in range(2):
        arena[end + index] = arena[middle + index] + arena[middle + index + 1]
    return list(arena[end:end + 2])


def exercise() -> dict[str, Any]:
    import minimalloc as mm

    instance = core.parse_instance(json.loads((EXAMPLES / "instance.json").read_bytes()))
    original = json.loads((EXAMPLES / "baseline.json").read_bytes())
    problem = _problem(instance, mm)
    wrapper = adapters.MiniMallocSolver(mm, _solver(mm, False), work_budget=1000)
    solution = wrapper.solve(problem)
    selected = _checked(instance, mm, problem, solution)
    baseline = wrapper.last_evidence["baseline_placement"]
    ordinary = mm.Solution([r["offset"] for r in baseline],
                           wrapper.last_evidence["baseline_pool_heights"]["arena"])
    upstream = _checked(instance, mm, problem, ordinary)
    layouts = {"original": original, "upstream": upstream, "adapter": selected,
               "minimized": candidate(instance)}
    heights = {k: core.pool_heights(instance, rows)["scratch"] for k, rows in layouts.items()}
    outputs = {k: _execute(rows) for k, rows in layouts.items()}
    if heights["adapter"] > heights["upstream"] or any(v != [5, 7] for v in outputs.values()):
        raise RuntimeError("MiniMalloc adapter regression")
    return {"interface_commit": adapters.MINIMALLOC_COMMIT,
            "extension_sha256": hashlib.sha256(Path(mm._minimalloc.__file__).read_bytes()).hexdigest(),
            "timeout_seconds": TIMEOUT, "heights": heights, "layouts": layouts, "outputs": outputs}


if __name__ == "__main__":
    print(json.dumps(exercise(), indent=2))
