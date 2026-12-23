# SPDX-License-Identifier: Apache-2.0
"""Finite SAT encoding with binary, unsigned, little-endian arithmetic.

Gate inputs always precede their output. The gate list in the query binding
lets a legal placement supply a complete witness without a SAT solver.
"""

from dataclasses import dataclass
from itertools import zip_longest
from typing import Any

from . import core
from .certificates import Encoding, EncodingLimit, Limits

type _Word = tuple[int, ...]
_TRUE = 1  # Variable one is fixed by the first unit clause.
_FALSE = -1


def _constant(n: int) -> _Word:
    return tuple(_TRUE if n >> i & 1 else _FALSE for i in range(n.bit_length()))


class _Circuit:
    def __init__(self, limits: Limits):
        self.limits = limits
        self.work = 0
        self.gates: list[tuple[int, ...]] = [()]
        self.clauses: list[tuple[int, ...]] = [(_TRUE,)]
        self.charge(2)

    def charge(self, n: int = 1) -> None:
        self.work += n
        if self.work > self.limits.max_work:
            raise EncodingLimit("encoding exceeds max_work; no partial CNF is returned")

    def variable(self, *inputs: int) -> int:
        self.charge()
        if len(self.gates) >= self.limits.max_variables:
            raise EncodingLimit("encoding exceeds max_variables")
        self.gates.append(inputs)
        return len(self.gates)

    def clause(self, *literals: int) -> None:
        self.charge(1 + len(literals))
        if _TRUE in literals:
            return
        if len(self.clauses) >= self.limits.max_clauses:
            raise EncodingLimit("encoding exceeds max_clauses")
        self.clauses.append(tuple(v for v in literals if v != _FALSE))

    def majority(self, a: int, b: int, c: int) -> int:
        """Two true inputs force v, and two false inputs force its negation."""
        if a == b or a == c or b == -c:
            return a
        if b == c or a == -c:
            return b
        if a == -b:
            return c
        v = self.variable(a, b, c)
        for x, y in ((a, b), (b, c), (a, c)):
            self.clause(-x, -y, v)
            self.clause(x, y, -v)
        return v

    def xor(self, a: int, b: int) -> int:
        if abs(a) == _TRUE:
            return -b if a == _TRUE else b
        if abs(b) == _TRUE:
            return -a if b == _TRUE else a
        v = self.variable(a, b)
        self.clause(a, b, -v)
        self.clause(-a, -b, -v)
        self.clause(a, -b, v)
        self.clause(-a, b, v)
        return v

    def le(self, a: _Word, b: _Word) -> int:
        # A differing higher bit supersedes the lower-bit comparison.
        self.charge(max(len(a), len(b)))
        result = _TRUE
        for x, y in zip_longest(a, b, fillvalue=_FALSE):
            result = self.majority(-x, y, result)
        return result

    def add(self, a: _Word, b: _Word) -> _Word:
        if not a or not b:
            return a or b
        self.charge(max(len(a), len(b)))
        out = []
        carry = _FALSE
        for x, y in zip_longest(a, b, fillvalue=_FALSE):
            out.append(self.xor(self.xor(x, y), carry))
            carry = self.majority(x, y, carry)
        if carry != _FALSE:
            out.append(carry)  # No wraparound, including at the 63-bit boundary.
        return tuple(out)

    def scale(self, a: _Word, factor: int) -> _Word:
        out: _Word = ()
        for i in range(factor.bit_length()):
            if factor >> i & 1:
                out = self.add(out, (_FALSE,) * i + a)
        return out

    def pools(self, buffer: core.Buffer) -> dict[str, int]:
        if len(buffer.allowed_pools) > self.limits.max_domain_values:
            raise EncodingLimit(f"{buffer.id}: pool domain exceeds max_domain_values")
        variables = {p: self.variable() for p in buffer.allowed_pools}
        self.clause(*variables.values())
        # At most one, using prefix disjunctions instead of all pairs.
        seen = _FALSE
        for i, selected in enumerate(variables.values()):
            self.clause(-seen, -selected)
            if i + 1 < len(variables):
                seen = self.majority(seen, selected, _TRUE)
        if buffer.fixed_pool is not None:
            self.clause(variables[buffer.fixed_pool])
        return variables


@dataclass(frozen=True)
class _BinaryEncoding(Encoding):
    version = "portable-placement-bit-vector-v2"
    quotients: tuple[_Word, ...]
    height_bits: tuple[_Word, ...]
    gates: tuple[tuple[int, ...], ...]

    def _selection(self, instance: core.Instance, rows: dict[str, dict[str, Any]],
                   heights: dict[str, int]) -> set[int]:
        selected = {_TRUE}

        def supply(bits: _Word, value: int) -> None:
            selected.update(v for i, v in enumerate(bits) if value >> i & 1)

        for i, buffer in enumerate(instance.buffers):
            row = rows[buffer.id]
            selected.add(self.groups[i][buffer.allowed_pools.index(row["pool"])])
            supply(self.quotients[i], row["offset"] // buffer.alignment)
        for pool, bits in zip(instance.pools, self.height_bits, strict=True):
            supply(bits, heights[pool.id])
        for variable, inputs in enumerate(self.gates, 1):
            if inputs:
                # Exactly one true input for XOR, at least two for majority.
                count = sum((abs(v) in selected) == (v > 0) for v in inputs)
                output = count == 1 if len(inputs) == 2 else count >= 2
                if output:
                    selected.add(variable)
        return selected

    def _position(self, buffer: core.Buffer, i: int, index: int,
                  values: dict[int, bool]) -> tuple[str, int]:
        offset = buffer.fixed_offset
        if offset is None:
            quotient = sum(1 << j for j, bit in enumerate(self.quotients[i]) if values[bit])
            offset = quotient * buffer.alignment
        return buffer.allowed_pools[index], offset


def encode(instance: core.Instance, caps: dict[str, int], bound: int | None, limits: Limits) -> Encoding:
    """Build a circuit on a validated instance, with no address enumeration."""
    cnf = _Circuit(limits)
    pools = {p.id: p for p in instance.pools}
    floors = {p.id: p.reserved[-1][1] if p.reserved else 0 for p in instance.pools}
    minimum = sum(floors.values())
    if bound is not None and bound < minimum:
        cnf.clause()
    # A pool can consume only the residual budget after all other reservations.
    ceilings = {p: cap if bound is None else max(0, min(cap, bound - minimum + floors[p]))
                for p, cap in caps.items()}
    constrain_sum = bound is not None and sum(ceilings.values()) > bound
    heights: dict[str, _Word] = {}
    total: _Word = ()
    for pool, cap in ceilings.items():
        cnf.charge()
        width = cap.bit_length() if constrain_sum else 0
        bits = tuple(cnf.variable() for _ in range(width))
        heights[pool] = bits
        if constrain_sum:
            cnf.clause(cnf.le(bits, _constant(cap)))
            cnf.clause(cnf.le(_constant(floors[pool]), bits))
            total = cnf.add(total, bits)
        elif floors[pool] > cap:
            cnf.clause()
    if bound is not None and constrain_sum and bound >= 0:
        cnf.clause(cnf.le(total, _constant(bound)))

    selectors = [cnf.pools(b) for b in instance.buffers]
    quotients: list[_Word] = []
    starts: list[_Word] = []
    ends: list[_Word] = []
    for b, choices in zip(instance.buffers, selectors, strict=True):
        # Zero-size objects retain their physical addresses under tighter limits.
        caps_for_buffer = {p: ceilings[p] if b.size else pools[p].capacity for p in choices}
        if b.fixed_offset is None:
            maximum = max(0, max(caps_for_buffer.values()) - b.size)
            width = (maximum // b.alignment).bit_length()
            quotient = tuple(cnf.variable() for _ in range(width))
            start = cnf.scale(quotient, b.alignment)
        else:
            quotient = ()
            start = _constant(b.fixed_offset)
            if b.fixed_offset % b.alignment:
                cnf.clause()
        end = cnf.add(start, _constant(b.size))
        quotients.append(quotient)
        starts.append(start)
        ends.append(end)
        for p, chosen in choices.items():
            limit = heights[p] if b.size and constrain_sum else _constant(caps_for_buffer[p])
            cnf.clause(-chosen, cnf.le(end, limit))
            if b.size:
                for left, right in pools[p].reserved:
                    cnf.clause(-chosen, cnf.le(end, _constant(left)), cnf.le(_constant(right), start))

    by_id = {b.id: i for i, b in enumerate(instance.buffers)}
    conflicts = set(instance.conflicts)
    for i, b in enumerate(instance.buffers):
        if b.alias_of is not None:
            root = by_id[b.alias_of]
            for p, chosen in selectors[i].items():
                cnf.clause(-chosen, selectors[root].get(p, _FALSE))
            displaced = cnf.add(starts[root], _constant(b.alias_offset))
            for x, y in zip_longest(starts[i], displaced, fillvalue=_FALSE):
                cnf.clause(-x, y)
                cnf.clause(x, -y)
        if not b.size:
            continue
        for j in range(i):
            other = instance.buffers[j]
            cnf.charge(1 + len(b.intervals) * len(other.intervals))
            if (not other.size or (b.alias_of or b.id) == (other.alias_of or other.id)
                    or not core._coexist(b, other, conflicts)):
                continue
            cnf.charge(len(selectors[i]))
            shared = [p for p in selectors[i] if p in selectors[j]]
            if shared:
                below = cnf.le(ends[i], starts[j])
                above = cnf.le(ends[j], starts[i])
                for p in shared:
                    cnf.clause(-selectors[i][p], -selectors[j][p], below, above)

    return _BinaryEncoding(
        core.instance_digest(instance), bound, tuple(caps.items()), (),
        tuple(tuple(group.values()) for group in selectors), (), tuple(cnf.clauses),
        len(cnf.gates), cnf.work, tuple(quotients), tuple(heights.values()), tuple(cnf.gates))
