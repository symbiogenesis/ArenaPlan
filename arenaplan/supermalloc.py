# SPDX-License-Identifier: Apache-2.0
"""Optional, checked SuperMalloc proposals for the single-interval subset."""

import hashlib
import math
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import core as ap

VERSION = "1.0.0"
SUPER_SHA256 = "818bdc30ab8e4c574ee7b9fadb3a16220a0b213259a2f219c651953dc9c884c5"


def _require_version() -> None:
    try:
        if version("omnimalloc") == VERSION:
            return
    except PackageNotFoundError:
        pass
    raise ap.UnsupportedError(f"install omnimalloc=={VERSION} for generation or SuperMalloc trials")


def _unit(inst: ap.Instance) -> int:
    if (len(inst.pools) != 1 or inst.pools[0].reserved or inst.conflicts or not inst.buffers
            or any(b.alias_of is not None or b.fixed_offset is not None or len(b.intervals) != 1 or not b.size
                   for b in inst.buffers)):
        raise ap.UnsupportedError("SuperMalloc requires one free pool and movable positive single intervals")
    # The 1.0.0 wheel accepts no alignment argument. Exact common units avoid rounding sizes.
    common = math.gcd(*(b.size for b in inst.buffers))
    if any(common % b.alignment for b in inst.buffers):
        raise ap.UnsupportedError("sizes must be divisible by all alignments")
    unit = math.lcm(*(b.alignment for b in inst.buffers))
    if sum(b.size // unit for b in inst.buffers) >= 1 << 63:
        raise ap.UnsupportedError("total size exceeds native signed range")
    return unit


def _native():
    _require_version()
    from omnimalloc import Allocation, _cpp
    from omnimalloc.allocators import supermalloc

    source = Path(supermalloc.__file__).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(source).hexdigest() != SUPER_SHA256:
        raise ap.UnsupportedError("unexpected SuperMalloc policy source")
    extension = hashlib.sha256(Path(_cpp.__file__).read_bytes()).hexdigest()
    identity = {"version": VERSION, "extension_sha256": extension,
                "allocator_sha256": SUPER_SHA256}
    return Allocation, supermalloc.SupermallocAllocator, identity


def _solve(inst: ap.Instance, threads: int, seconds: int):
    if type(threads) is not int or not 1 <= threads <= 256:
        raise ValueError("threads must be an integer in 1..256")
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("seconds must be an integer in 1..3600")
    inst = ap._snapshot(inst)
    unit = _unit(inst)
    allocation, allocator, identity = _native()
    objects = tuple(allocation(id=b.id, size=b.size // unit, start=b.intervals[0][0], end=b.intervals[0][1])
                    for b in inst.buffers)
    solver = allocator(num_threads=threads, timeout=seconds)
    start = time.perf_counter_ns()
    result = solver.allocate(objects)
    elapsed = time.perf_counter_ns() - start
    rows = []
    for a in result:
        if type(a.offset) is not int:
            raise ValueError("invalid SuperMalloc address")
        rows.append({"id": a.id, "pool": inst.pools[0].id, "offset": a.offset * unit})
    # Validate against original shapes and byte identities before reordering.
    ap.pool_heights(inst, rows)
    return rows, elapsed, identity


def candidate(instance: ap.Instance, *, threads: int = 1, seconds: int = 5) -> ap.Placement:
    """Optional in-process proposal for plan or solve. Reject any overflow at the original capacity."""
    return _solve(instance, threads, seconds)[0]
