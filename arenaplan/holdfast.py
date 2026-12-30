# SPDX-License-Identifier: Apache-2.0
"""Optional interval first fit using evaluated or compiled HoldFast decisions."""

from bisect import insort
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

from . import _search
from .core import (
    Instance,
    Placement,
    PlannerError,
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


# HoldFast emits static inline functions. Export only the two typed entry points.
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
        source = Path(__file__).parent / "native/first_fit_u64.hf"
        self.source = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="arenaplan-holdfast-") as tmp:
            output = Path(tmp) / "first_fit.c"
            library = Path(tmp) / "first_fit.so"
            receipt = lower_file(root.resolve(), source, output_c=output)
            body = output.read_bytes()
            self.lowered_c_sha256 = hashlib.sha256(body).hexdigest()
            if (receipt.get("source_sha256") != hashlib.sha256(self.source).hexdigest()
                    or receipt.get("lowered_c_sha256") != self.lowered_c_sha256):
                raise PlannerError("HoldFast lowering receipt mismatch")
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-fPIC", "-shared", "-x", "c", "-", "-o", str(library)],
                input=body + _EXPORTS.encode(), check=True, timeout=60,
            )
            self._lib = ctypes.CDLL(str(library))
        self._lib.ap_advance.argtypes = [ctypes.c_ulong] * 9
        self._lib.ap_advance.restype = ctypes.c_ulong
        self._lib.ap_fits.argtypes = [ctypes.c_ulong] * 4
        self._lib.ap_fits.restype = ctypes.c_int

    def _fits(self, *values: int) -> bool:
        result = self._lib.ap_fits(*values)
        if result not in (0, 1):
            raise PlannerError("HoldFast returned an invalid fit decision")
        return result == 1

    def __call__(self, instance: Instance) -> Placement:
        return _place(instance, self._lib.ap_advance, self._fits)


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


def _place(instance: Instance, advance: Callable[..., int],
           fits_slot: Callable[..., bool]) -> Placement:
    # Revalidate every input before building expressions or converting to machine words.
    instance = _snapshot(instance)
    if not _search._simple_intervals(instance) or not 1 <= len(instance.buffers) <= 64:
        raise UnsupportedError("HoldFast requires 1–64 simple interval buffers in one pool")
    pool, = instance.pools
    placed: list[tuple[int, int, int, int]] = []
    offsets: dict[str, int] = {}
    for b in sorted(instance.buffers, key=lambda b: -b.size):
        start, end = b.intervals[0]
        offset = 0
        for left, right, other_start, other_end in placed:
            offset = advance(offset, b.size, b.alignment, start, end,
                             left, right, other_start, other_end)
            if type(offset) is not int or offset < 0:
                raise PlannerError("HoldFast returned an invalid offset")
        fits = fits_slot(offset, b.size, b.alignment, pool.capacity)
        if type(fits) is not bool:
            raise PlannerError("HoldFast returned an invalid fit decision")
        if not fits:
            raise NoFit(f"HoldFast first fit exhausted capacity at {b.id}")
        if offset + b.size > pool.capacity:
            raise PlannerError("HoldFast accepted an out-of-bounds placement")
        insort(placed, (offset, offset + b.size, start, end))
        offsets[b.id] = offset

    rows = [{"id": b.id, "pool": pool.id, "offset": offsets[b.id]} for b in instance.buffers]
    if findings := _check_placement(instance, rows):
        raise PlannerError("HoldFast placement refused: " + "; ".join(findings))
    return rows
