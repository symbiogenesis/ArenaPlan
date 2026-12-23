# SPDX-License-Identifier: Apache-2.0
"""Optional bridge to TFLite Micro's GreedyMemoryPlanner on padded row traces."""

import subprocess
from pathlib import Path

from arenaplan import core

TIMEOUT = 5


def _input(instance: core.Instance) -> str:
    buffers = instance.buffers
    if (len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts
            or not 1 <= len(buffers) <= 4096):
        raise core.UnsupportedError("TFLM benchmark requires 1..4096 buffers in one unreserved pool "
                                    "without additional conflicts")
    alignment = buffers[0].alignment
    if sum(b.size for b in buffers) >= 1 << 31:
        raise core.UnsupportedError("TFLM aggregate size exceeds signed int")
    rows = [f"{len(buffers)} {alignment}"]
    for b in buffers:
        if (not b.size or len(b.intervals) != 1 or b.fixed_offset is not None or b.alias_of
                or b.alignment != alignment or b.size % alignment):
            raise core.UnsupportedError("TFLM online planning requires positive uniformly padded sizes, "
                                        "one interval each, no views or fixed offsets")
        start, end = b.intervals[0]
        if end - 1 >= 1 << 31:
            raise core.UnsupportedError("TFLM last use exceeds signed int")
        rows.append(f"{b.size} {start} {end - 1}")
    return "\n".join(rows) + "\n"


def candidate(instance: core.Instance, executable: Path) -> core.Placement:
    """Use the upstream greedy offsets verbatim, then check the original instance."""
    data = _input(instance)
    run = subprocess.run([executable.resolve()], input=data, capture_output=True,
                         text=True, check=True, timeout=TIMEOUT)
    fields = run.stdout.split()
    if len(fields) != len(instance.buffers) + 1 or any(
            not f.isascii() or not f.isdecimal() or len(f) > 10 for f in fields):
        raise ValueError("malformed GreedyMemoryPlanner output")
    pool = instance.pools[0].id
    rows = [{"id": b.id, "pool": pool, "offset": int(offset)}
            for b, offset in zip(instance.buffers, fields[1:], strict=True)]
    if core.pool_heights(instance, rows)[pool] != int(fields[0]):
        raise ValueError("GreedyMemoryPlanner height disagrees with independent check")
    return rows
