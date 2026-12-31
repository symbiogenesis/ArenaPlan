# SPDX-License-Identifier: Apache-2.0
"""Optional interval first fit using evaluated or compiled HoldFast decisions."""

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

from . import _search
from .core import (
    Buffer,
    Instance,
    Placement,
    PlannerError,
    Pool,
    UnsupportedError,
    _check_placement,
    _snapshot,
)

type Evaluator = Callable[[bytes, str, Literal["Nat", "bool"]], Any]


class NoFit(PlannerError):
    """First fit ran out of space. Another order may still fit."""


class HoldFastCandidate:
    """Pass toolchain.evaluate from a trusted HoldFast environment."""

    def __init__(self, evaluate: Evaluator) -> None:
        self._evaluate = evaluate
        self._source = (Path(__file__).parent / "native/first_fit.hf").read_bytes()

    @property
    def source(self) -> bytes:
        """The exact HoldFast bytes supplied to the evaluator."""
        return self._source

    def _advance(self, *values: int) -> int:
        call = f"Advance({', '.join(map(str, values))})"
        return self._evaluate(self.source, call, "Nat").value

    def _fits(self, *values: int) -> bool:
        call = f"Fits({', '.join(map(str, values))})"
        return self._evaluate(self.source, call, "bool").value

    def __call__(self, instance: Instance) -> Placement:
        return _place(instance, self._advance, self._fits)


# HoldFast emits static inline functions. Export the typed placement entry points.
_EXPORTS = """
#include <limits.h>
_Static_assert(ULONG_MAX == 18446744073709551615UL, "HoldFast u64 requires 64-bit unsigned long");
typedef unsigned long word;
word ap_advance(word pos, word size, word step, word start, word end,
                word left, word right, word other_start, word other_end) {
    return Advance(pos, size, step, start, end, left, right, other_start, other_end);
}
int ap_fits(word pos, word size, word step, word capacity) {
    return Fits(pos, size, step, capacity);
}
word ap_frame_bytes(word count) { return FrameBytes(count); }
word ap_dense(word count) { return Dense(count); }
word ap_place(unsigned char *bytes, word length, word count, word capacity) {
    struct holdfast_span_byte data = {0UL, 0UL, length, 1, 1, 1};
    return Place(bytes, &data, count, capacity);
}
word ap_sparse(unsigned char *bytes, word length, word count, word capacity) {
    struct holdfast_span_byte data = {0UL, 0UL, length, 1, 1, 1};
    return PlaceSparse(bytes, &data, count, capacity);
}
"""


_SWEEP = """
unsigned long ap_sweep(unsigned char *bytes, unsigned long length, unsigned long count, unsigned long capacity) {
    struct holdfast_span_byte data = {0UL, 0UL, length, 1, 1, 1};
    return SweepRows(bytes, &data, count, capacity);
}
"""


_SUBSET = """
unsigned long ap_subset(unsigned char *bytes, unsigned long length, unsigned long count, unsigned long blocks) {
    struct holdfast_span_byte data = {0UL, 0UL, length, 1, 1, 1};
    return SubsetBound(bytes, &data, count, blocks);
}
"""


_FINITE = """
unsigned long ap_finite(unsigned char *bytes, unsigned long length, unsigned long count, unsigned long budget) {
    struct holdfast_span_byte data = {0UL, 0UL, length, 1, 1, 1};
    return FiniteSearch(bytes, &data, count, budget);
}
"""


class NativeHoldFastCandidate:
    """Build once with the trusted HoldFast lower_file function and Linux C compiler."""

    def __init__(self, root: Path, lower_file: Callable[..., dict[str, object]]) -> None:
        import ctypes
        import hashlib
        import subprocess
        import sys
        import tempfile

        if sys.platform != "linux" or ctypes.sizeof(ctypes.c_ulong) != 8:
            raise UnsupportedError("native HoldFast requires LP64 Linux or WSL")
        directory = Path(__file__).parent / "native"
        with tempfile.TemporaryDirectory(prefix="arenaplan-holdfast-") as tmp:
            library = Path(tmp) / "first_fit.so"

            def checked(name, exports):
                source = directory / (name + ".hf")
                original = source.read_bytes()
                output = Path(tmp) / (name + ".c")
                receipt = lower_file(root.resolve(), source, output_c=output)
                body = output.read_bytes()
                digest = hashlib.sha256(body).hexdigest()
                if (receipt.get("source_sha256") != hashlib.sha256(original).hexdigest()
                        or receipt.get("lowered_c_sha256") != digest):
                    raise PlannerError("HoldFast lowering receipt mismatch")
                output.write_bytes(body + exports.encode())
                return original, digest, str(output)

            self.source, self.lowered_c_sha256, first = checked("first_fit_u64", _EXPORTS)
            self.sweep_source, self.sweep_c_sha256, sweep = checked("sweep", _SWEEP)
            self.subset_source, self.subset_c_sha256, subset = checked("subset", _SUBSET)
            self.finite_source, self.finite_c_sha256, finite = checked("finite", _FINITE)
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-fPIC", "-shared", first, sweep, subset, finite, "-o", str(library)],
                check=True, timeout=60,
            )
            self._lib = ctypes.CDLL(str(library))
        self._lib.ap_advance.argtypes = [ctypes.c_ulong] * 9
        self._lib.ap_advance.restype = ctypes.c_ulong
        self._lib.ap_fits.argtypes = [ctypes.c_ulong] * 4
        self._lib.ap_fits.restype = ctypes.c_int
        for entry in (self._lib.ap_frame_bytes, self._lib.ap_dense):
            entry.argtypes = [ctypes.c_ulong]
            entry.restype = ctypes.c_ulong
        for entry in (self._lib.ap_place, self._lib.ap_sparse, self._lib.ap_sweep,
                      self._lib.ap_subset, self._lib.ap_finite):
            entry.argtypes = [ctypes.POINTER(ctypes.c_ubyte)] + [ctypes.c_ulong] * 3
            entry.restype = ctypes.c_ulong

    def _fits(self, *values: int) -> bool:
        result = self._lib.ap_fits(*values)
        if result not in (0, 1):
            raise PlannerError("HoldFast returned an invalid fit decision")
        return result == 1

    def __call__(self, instance: Instance) -> Placement:
        instance = _validated(instance)
        return _checked(instance, self._packed(instance))

    def finite(self, groups, locations, arcs, budget: int, supports: int) -> tuple[list[int] | None, int]:
        """Exchange one bounded search frame. The checked caller expands views and replays the layout."""
        import ctypes
        from struct import Struct

        n = len(groups)
        directory = 132 + 3 * n
        data = bytearray(8 * (directory + n * n))
        word = Struct("<Q")
        word.pack_into(data, 16, supports)
        pool_ids = {p: i for i, p in enumerate(sorted({p for row in locations for p, _ in row}))}
        pair = Struct("<QQ")
        header = Struct("<QQQ")
        for i, (group, options) in enumerate(zip(groups, locations, strict=True)):
            header.pack_into(data, 8 * (132 + 3 * i), group.root.size, len(options), len(data) // 8)
            for pool, offset in options:
                data.extend(pair.pack(pool_ids[pool], offset))
        for i, row in enumerate(arcs):
            for j, masks in sorted(row.items()):
                word.pack_into(data, 8 * (directory + i * n + j), len(data) // 8)
                for mask in masks:
                    data.extend(mask.to_bytes(32, "little"))
        data.extend(bytes(8 * 6 * (n + 1)**2))
        backing = (ctypes.c_ubyte * len(data)).from_buffer(data)
        status = self._lib.ap_finite(backing, len(data), n, min(budget, 2**64 - 1))
        work, = word.unpack_from(data, 8)
        if status not in (1, 2) or not 1 <= work <= budget:
            raise PlannerError("HoldFast rejected the search frame or returned invalid work")
        if status == 1:
            return None, work
        choices = [word.unpack_from(data, 8 * (4 + i))[0] for i in range(n)]
        if any(k >= len(row) for k, row in zip(choices, locations, strict=True)):
            raise PlannerError("HoldFast returned an invalid location index")
        return choices, work

    def subset(self, roots: list[Buffer], pool: Pool) -> int:
        """Compute an exact subset bound for an already validated packing group."""
        import ctypes
        from struct import Struct

        if len(roots) > 14 or len(pool.reserved) > 16:
            raise UnsupportedError("HoldFast subset bound exceeds the packing limits")
        free = [(b.size, b.alignment) for b in roots if b.fixed_offset is None]
        blocks = sorted([*pool.reserved, *((b.fixed_offset, b.fixed_offset + b.size)
                                          for b in roots if b.fixed_offset is not None)])
        pair = Struct("<QQ")
        count = 1 << len(free)
        data = bytearray(pair.size * (len(free) + len(blocks) + count))
        for i, entry in enumerate(free + blocks):
            pair.pack_into(data, pair.size * i, *entry)
        backing = (ctypes.c_ubyte * len(data)).from_buffer(data)
        if self._lib.ap_subset(backing, len(data), len(free), len(blocks)) != count:
            raise PlannerError("HoldFast rejected the packing frame")
        bound = int.from_bytes(data[-pair.size:], "little")
        floor = max((end for _, end in blocks), default=0)
        if not max(floor, sum(n for n, _ in free)) <= bound <= floor + sum(n + a - 1 for n, a in free):
            raise PlannerError("HoldFast returned an invalid packing bound")
        return bound

    def _packed(self, instance: Instance) -> Placement:
        """Pass one frame to HoldFast and consume only a complete layout."""
        import ctypes
        from struct import Struct

        pool, = instance.pools
        count = len(instance.buffers)
        large = count > _search.INTERVAL_LIMIT
        if large:
            record = Struct("<QQQQQ")
            data = bytearray(self._lib.ap_frame_bytes(count))
            place = self._lib.ap_sparse
        else:
            record = Struct("<QQQQQH")
            data = bytearray(record.size * count)
            place = self._lib.ap_place
        fields = Struct("<QQQQ")
        for i, b in enumerate(instance.buffers):
            fields.pack_into(data, i * record.size, b.size, b.alignment, *b.intervals[0])
        backing = (ctypes.c_ubyte * len(data)).from_buffer(data)
        status = place(backing, len(data), count, pool.capacity)
        if large and status == self._lib.ap_dense(count):
            status = self._lib.ap_sweep(backing, len(data), count, pool.capacity)
        if status < count:
            raise NoFit(f"HoldFast first fit exhausted capacity at {instance.buffers[status].id}")
        if status != count:
            raise PlannerError("HoldFast returned an invalid layout decision")
        return [{"id": b.id, "pool": pool.id, "offset": record.unpack_from(data, i * record.size)[4]}
                for i, b in enumerate(instance.buffers)]


def compiler_at(root: Path) -> ModuleType:
    import sys

    tools = root.resolve(strict=True) / "tools"
    entry = tools / "toolchain" / "__init__.py"
    if not entry.is_file():
        raise ValueError(f"missing HoldFast toolchain at {entry}")
    sys.path.insert(0, str(tools))
    try:
        compiler = import_module("toolchain")
    finally:
        sys.path.pop(0)
    if not compiler.__file__ or not entry.samefile(compiler.__file__):
        raise ValueError("another HoldFast toolchain is already loaded")
    return compiler


def load_native(root: Path) -> NativeHoldFastCandidate:
    import sys

    compiler_at(root)
    tools = root.resolve() / "tools"
    import_module("toolchain.cheriasm_pin").verify(tools)
    sys.path.insert(0, str(tools))
    try:
        assembler = import_module("cheriasm")
        if not assembler.__file__ or not (tools / "cheriasm/__init__.py").samefile(assembler.__file__):
            raise ValueError("another CheriAsm is already loaded")
        lowering = import_module("toolchain.sync_lowering")
        return NativeHoldFastCandidate(root, lowering.lower_file)
    finally:
        sys.path.pop(0)


@dataclass(frozen=True)
class CheckoutCandidate:
    """Defer imports and compilation until the planner has validated the baseline."""

    root: Path
    native: bool = False

    def __call__(self, instance: Instance) -> Placement:
        if self.native:
            return load_native(self.root)(instance)
        return HoldFastCandidate(compiler_at(self.root).evaluate)(instance)


def _validated(instance: Instance) -> Instance:
    # Revalidate every input before building expressions or converting to machine words.
    instance = _snapshot(instance)
    if not _search._simple_intervals(instance) or not instance.buffers:
        raise UnsupportedError("HoldFast requires simple interval buffers in one pool")

    return instance


def _place(instance: Instance, advance: Callable[..., int], fits_slot: Callable[..., bool]) -> Placement:
    instance = _validated(instance)

    def checked_advance(*values: int) -> int:
        offset = advance(*values)
        if type(offset) is not int or not 0 <= offset < 2**64:
            raise PlannerError("HoldFast returned an invalid offset")
        return offset

    def checked_fit(pos: int, size: int, step: int, limit: int) -> bool:
        fits = fits_slot(pos, size, step, limit)
        if type(fits) is not bool:
            raise PlannerError("HoldFast returned an invalid fit decision")
        if fits and pos + size > limit:
            raise PlannerError("HoldFast accepted an out-of-bounds placement")
        return fits

    rows = _search._intervals(instance, instance.pools[0].capacity, checked_advance, checked_fit)
    return _checked(instance, rows)


def _checked(instance: Instance, rows: Placement | None) -> Placement:
    if rows is None:
        raise NoFit("HoldFast first fit exhausted capacity")
    if findings := _check_placement(instance, rows):
        raise PlannerError("HoldFast placement refused: " + "; ".join(findings))
    return rows
