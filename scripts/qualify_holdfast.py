# SPDX-License-Identifier: Apache-2.0
"""Qualification cases for ArenaPlan's evaluated and native HoldFast first fit."""

from collections.abc import Iterator
from functools import cache
from hashlib import sha256
from importlib import import_module
from itertools import product
from pathlib import Path

from arenaplan import Instance, Placement, _decisions, _search, plan
from arenaplan.core import MAX_INTEGER, Buffer, Pool
from arenaplan.holdfast import HoldFastCandidate, NativeHoldFastCandidate, NoFit


def small_instances() -> Iterator[Instance]:
    shapes = tuple(product((1, 2), (1, 2), ((0, 1), (0, 2), (1, 2))))
    for triple in product(shapes, repeat=3):
        buffers = tuple(Buffer(str(i), n, a, (span,), ("p",))
                        for i, (n, a, span) in enumerate(triple))
        for cap in range(1, 7):
            yield Instance("finite replay", (Pool("p", cap),), buffers)


def enumerate_slots(instance: Instance) -> Placement | None:
    """First fit by explicit (tick, byte) occupancy on the tiny instances."""
    pool, = instance.pools
    occupied = set()
    offsets = {}
    for b in sorted(instance.buffers, key=lambda b: -b.size):
        start, end = b.intervals[0]
        for pos in range(0, pool.capacity - b.size + 1, b.alignment):
            cells = set(product(range(start, end), range(pos, pos + b.size)))
            if occupied.isdisjoint(cells):
                occupied.update(cells)
                offsets[b.id] = pos
                break
        else:
            return None
    return [{"id": b.id, "pool": pool.id, "offset": offsets[b.id]} for b in instance.buffers]


def require_result(instance, candidate, expected):
    try:
        result = candidate(instance)
    except NoFit:
        result = None
    if result != expected:
        raise ValueError(f"{instance!r}: expected {expected!r}, got {result!r}")


def finite_replay(evaluated, native):
    feasible = total = 0
    for instance in small_instances():
        expected = enumerate_slots(instance)
        if _search.greedy(instance, {"p": instance.pools[0].capacity}) != expected:
            raise ValueError(f"packaged native first fit differs from slot enumeration on {instance!r}")
        require_result(instance, evaluated, expected)
        require_result(instance, native, expected)
        feasible += expected is not None
        total += 1
    if total != 12**3 * 6 or not 0 < feasible < total:
        raise ValueError("incomplete finite first-fit replay")
    return {"feasible": feasible, "no_fit": total - feasible}


type Observation = tuple[str, tuple[int, ...], int | bool]


def word_checks(evaluated: HoldFastCandidate, native: NativeHoldFastCandidate) -> list[Observation]:
    """Return HoldFast equations for concrete results observed through both entry points."""
    top = MAX_INTEGER
    large = 2 * (top - 1)
    steps = [
        # Touching in time (both orders), touching in space, exact and rounded advances.
        ((0, 1, 1, 1, 2, 0, 3, 0, 1), 0),
        ((0, 1, 1, 0, 1, 0, 3, 1, 2), 0),
        ((0, 2, 1, 0, 2, 2, 4, 1, 2), 0),
        ((4, 2, 2, 0, 2, 2, 4, 1, 2), 4),
        ((0, 2, 2, 0, 2, 1, 4, 1, 2), 4),
        ((0, 2, 3, 0, 2, 1, 4, 1, 2), 6),
        ((0, 1, top - 1, 0, top, 0, top, top - 1, top), large),
        ((large, 5, top - 1, 0, top, 0, top, 0, top), large),
    ]
    slots = [
        ((0, 1, 1, 1), True), ((0, 2, 1, 1), False),
        ((6, 2, 3, 8), True), ((5, 2, 3, 8), False),
        ((top - 1, 1, top - 1, top), True), ((top - 1, 2, top - 1, top), False),
        ((large, 1, top - 1, top), False), ((large, 5, top - 1, top), False),
    ]
    equations = []
    for name, cases, evaluate, run in (
        ("Advance", steps, evaluated._advance, native._lib.hf_Advance),
        ("Fits", slots, evaluated._fits, native._fits),
    ):
        for values, expected in cases:
            actual = run(*values)
            for observed in (actual, evaluate(*values)):
                if type(observed) is not type(expected) or observed != expected:
                    raise ValueError(f"{name}{values}: expected {expected}, got {observed}")
            equations.append((name, values, actual))
    return equations


def _equation(name: str, values: tuple[int, ...], actual: int | bool) -> str:
    def word(n: int) -> str:
        if type(n) is not int or not 0 <= n < 2**64:
            raise ValueError("observation outside u64")
        return f"{n}u64"

    args = ", ".join(map(word, values))
    if name == "Advance" and len(values) == 9:
        result = word(actual)
    elif name == "Fits" and len(values) == 4 and type(actual) is bool:
        result = str(actual).lower()
    else:
        raise ValueError("invalid native observation")
    return f"{name}({args}) == {result}"


def observations(equations: list[Observation]) -> str:
    """Extend the actual HoldFast implementation with a proof of the observed results."""
    if not equations:
        raise ValueError("no native observations")
    claims = [_equation(*case) for case in equations]
    goal = "\n        && ".join(claims)
    assertions = "\n".join(f"    assert {claim};" for claim in claims)
    return (f"\npublic theorem ObservedDecisions()\n    ensures {goal}\n"
            f"proof\n{{\n{assertions}\n}}\n")


def word_translation(root: Path, source: bytes) -> str:
    lowering = import_module("toolchain.sync_lowering")
    parser = lowering.holdfast_parser
    with parser.cached_build(root.resolve()) as compiled:
        parsed = parser.parse_source(compiled, source, surface=True)
    checked = lowering.holdfast_elaborate.elaborate(source, parsed)
    if checked.source_sha256 != sha256(source).hexdigest():
        raise ValueError("HoldFast translation differs from the supplied source")
    return checked.gallina


def reject_flipped_fit(root: Path, source: bytes, equations: list[Observation]) -> None:
    """Only a failed proof of the changed assertion counts as a rejection."""
    if not equations:
        raise ValueError("no native observations")
    name, args, result = equations[-1]
    if name != "Fits" or type(result) is not bool:
        raise ValueError("expected a final native fit decision")
    changed = (name, args, not result)
    corrupt = source + observations([*equations[:-1], changed]).encode()
    assertion = f"assert {_equation(*changed)};".encode()
    start = corrupt.rindex(assertion)
    error_type = import_module("toolchain.ast").HoldFastError
    mismatch = ("assertion could not be established; "
                "terms or dependent indices are not definitionally equal")
    try:
        word_translation(root, corrupt)
    except error_type as error:
        if (error.kind != "type" or error.source_bytes != corrupt
                or error.source_span != (start, start + len(assertion))
                or error.message != mismatch):
            raise ValueError(f"unexpected HoldFast failure for the corrupted fit: {error}") from error
    else:
        raise ValueError("HoldFast accepted the corrupted native fit result")


def check_incumbent(candidate):
    # Greedy fails here even though the other order fits.
    instance = Instance("baseline", (Pool("p", 5),), (
        Buffer("a", 3, 1, ((0, 1),), ("p",)),
        Buffer("b", 2, 4, ((0, 1),), ("p",)),
    ))
    baseline = [{"id": "a", "pool": "p", "offset": 2}, {"id": "b", "pool": "p", "offset": 0}]
    require_result(instance, candidate, None)
    result = plan(instance, baseline, candidates=[candidate])
    if result["placement"] != baseline or not result["evidence"]["rejected"]:
        raise ValueError("lost feasible incumbent after first-fit failure")


def search_checks(compiler) -> int:
    source = (Path(__file__).resolve().parents[1] / "arenaplan/holdfast/search.hf").read_bytes()
    calls = 0
    for n in (0, 1, 3, 8, MAX_INTEGER):
        for fn, args in [
            (_decisions.Grid, (n, n + 1, 3)), (_decisions.Grid, (n, n + 7, MAX_INTEGER + 1)),
            (_decisions.Growth, (7, n, 9)), (_decisions.Released, (n, 3)),
            (_decisions.Gap, (1, n, 4)), (_decisions.Pressure, (n, 3, n)),
            (_decisions.Weighted, (n, n + 1, 3, n)), (_decisions.Large, (n, 1, 160)),
            (_decisions.Sparse, (n, 2, n)), (_decisions.Tight, (n, 2, n)),
            (_decisions.Padding, (n, 7)), (_decisions.GridBound, (n, 7, 4)),
            (_decisions.GuaranteedWidth, (n, 13)), (_decisions.Passes, (800000, n)),
            (_decisions.SkipBlock, (n, 3, 5, n + 1, n + 7)), (_decisions.SubsetCost, (n, 32, 4)),
        ]:
            actual = fn(*args)
            call = f"{fn.__name__}({', '.join(map(str, args))})"
            kind = "bool" if fn in (_decisions.Gap, _decisions.Released, _decisions.Large) else "Nat"
            expected = compiler.evaluate(source, call, kind).value
            if type(actual) is not type(expected) or actual != expected:
                raise ValueError(f"offline binding differs at {call}")
            calls += 1
    return calls


def credit_checks(compiler) -> int:
    source = (Path(__file__).resolve().parents[1] / "arenaplan/holdfast/credit.hf").read_bytes()
    calls = 0
    for n in (0, 1, 2, MAX_INTEGER, 2**128):
        for fn, args, kind in (
            (_decisions.RequiredBefore, (True, n, n + 1), "Nat"),
            (_decisions.RequiredBefore, (False, n + 1, n), "Nat"),
            (_decisions.CreditStep, (True, n, n), "Nat"),
            (_decisions.CreditStep, (True, n + 1, n), "Nat"),
            (_decisions.CreditStep, (False, n, n), "Nat"),
            (_decisions.WithinDeadline, (1, 2 * n, n), "bool"),
            (_decisions.BudgetFindings, (n, n, 1, n), "Nat"),
        ):
            call = f"{fn.__name__}({', '.join(str(x).lower() for x in args)})"
            expected = compiler.evaluate(source, call, kind).value
            actual = fn(*args)
            if type(actual) is not type(expected) or actual != expected:
                raise ValueError(f"offline credit binding differs at {call}")
            calls += 1
    return calls


def mixed_orders(native: NativeHoldFastCandidate) -> int:
    """Stress both bytes of the reused links, stable ties and the first failed insertion."""
    checked = 0
    for count in (7, 15, 31, 255, 256, 257, 511, 512, 513, 769, 1024, 1025):
        for stride in (1, 3, 17):
            buffers = tuple(
                Buffer(str(i), 1 + i * stride % 11, 1 + i % 5,
                       ((i % 7, i % 7 + 1 + i % 3),), ("p",)) for i in range(count)
            )
            cap = 16 * count
            instance = Instance("mixed order", (Pool("p", cap),), buffers)
            expected = _search.greedy(instance, {"p": cap})
            if expected is None or (count <= 31 and expected != enumerate_slots(instance)):
                raise ValueError("mixed order reference changed")
            peak = max(row["offset"] + b.size for row, b in zip(expected, buffers, strict=True))
            for limit in (peak - 1, peak):
                tight = Instance("mixed capacity", (Pool("p", limit),), buffers)
                require_result(tight, native, expected if limit == peak else None)
                checked += 1
    return checked


def graph_limits(native: NativeHoldFastCandidate) -> int:
    """Straddle the edge budget with equal starts, touching endpoints and size ties."""
    checked = 0
    # 632 simultaneous rows contribute 199396 pairs. The last row overlaps
    # only the subset with an end strictly greater than one.
    for longer in (603, 604, 605):
        buffers = tuple(Buffer(str(i), i % 7 + 1, i % 3 + 1, ((0, 2 if i < longer else 1),), ("p",))
                        for i in range(632)) + (Buffer("last", 4, 5, ((1, 2),), ("p",)),)
        for cap in (8192, 128):
            instance = Instance("graph limit", (Pool("p", cap),), buffers)
            expected = _search.greedy(instance, {"p": cap})
            if (expected is not None) != (cap == 8192):
                raise ValueError("unexpected graph-limit reference outcome")
            require_result(instance, native, expected)
            checked += 1
    # Straddle the index-width transition with a single reusable range.
    for n in (16384, 16385):
        buffers = tuple(Buffer(str(i), MAX_INTEGER, 13, ((i, i + 1),), ("p",)) for i in range(n))
        instance = Instance("workspace limit", (Pool("p", MAX_INTEGER),), buffers)
        require_result(instance, native, [{"id": b.id, "pool": "p", "offset": 0} for b in buffers])
        checked += 1
    return checked


def dense_probes(native: NativeHoldFastCandidate) -> int:
    """Release a full pool, then split it into holes around the eight-probe cutoff."""
    full = tuple(Buffer(str(i), 1, 1, ((0, 1),), ("p",)) for i in range(640))
    checked = 0
    for odd, even, expected in ((7, 16, 16), (8, 18, 20)):
        holes = {*range(1, odd * 2, 2), even}
        split = tuple(Buffer(f"s{i}", 1, 1, ((1, 2 if i in holes else 3),), ("p",))
                      for i in range(20))
        buffers = (*full, *split, Buffer("aligned", 1, 2, ((2, 3),), ("p",)))
        instance = Instance("dense probes", (Pool("p", 640),), buffers)
        rows = _search.greedy(instance, {"p": 640})
        if not rows or rows[-1]["offset"] != expected:
            raise ValueError("dense probe reference changed")
        require_result(instance, native, rows)
        checked += 1
    for stride in (1, 3, 17, 53):
        buffers = tuple(Buffer(str(i), 1 + i * stride % 19, 1 + i % 7,
                               ((i % 71, i % 71 + 20 + i % 13),), ("p",)) for i in range(1025))
        for cap in (4096, 32768):
            instance = Instance("dense reuse", (Pool("p", cap),), buffers)
            require_result(instance, native, _search.greedy(instance, {"p": cap}))
            checked += 1
    return checked


def wide_orders(native: NativeHoldFastCandidate) -> int:
    """Force full-list eviction and check the observable order of tied releases."""
    from unittest.mock import patch

    checked = 0

    def compare(buffers: tuple[Buffer, ...], cap: int, tail: list[int] | None):
        nonlocal checked
        instance = Instance("wide sweep", (Pool("p", cap),), buffers)
        rows = _search.greedy(instance, {"p": cap})
        actual = None if rows is None else [r["offset"] for r in rows[-2:]]
        if actual != tail:
            raise ValueError(f"wide sweep reference changed: {actual}")
        with patch.object(_search, "_interval_greedy", side_effect=AssertionError("packaged fallback")):
            require_result(instance, native, rows)
        checked += 1

    n = 16385
    full = tuple(Buffer(str(i), 1, 1, ((0, 1),), ("p",)) for i in range(n + 2))
    # Both old status codes are now ordinary failing row indices.
    for cap in (n, n + 1):
        compare(full, cap, None)
    compare(full, n + 2, [n, n + 1])
    # A two-byte tail evicts the hole at one. Releasing both neighboring
    # rows must never recover that byte.
    split = tuple(Buffer(str(i), 1, 2, ((0, 1 if i in (0, 1, n - 1) else 3),), ("p",))
                  for i in range(n))
    probes = (Buffer("pair", 2, 1, ((1, 3),), ("p",)), Buffer("single", 1, 1, ((1, 3),), ("p",)))
    for spare in (0, 1, 2, 10):
        compare(split + probes, 2 * n - 1 + spare, [32767 if spare < 2 else 2, 5])

    # Acquisition reverses input order. Among 16,385 equal holes only
    # the first 16,384 releases survive. Address order keeps the hole at zero.
    count = 32770
    reverse = tuple(Buffer(str(i), 1, 1, ((i, count + (i % 2)),), ("p",))
                    for i in reversed(range(count)))
    probe = Buffer("aligned", 1, 32768, ((count, count + 1),), ("p",))
    compare((*reverse, probe), count, [0, 0])
    return checked


def subset_checks(native: NativeHoldFastCandidate) -> int:
    """Compare independent forward replay with both last-item recurrences."""
    from random import Random

    from arenaplan import _packing, core

    checked = 0

    def compare(items, reserved=()):
        nonlocal checked
        group = [Buffer(str(i), size, step, ((0, 1),), ("p",), fixed_offset=pin)
                 for i, (size, step, pin) in enumerate(items)]
        pool = Pool("p", MAX_INTEGER, tuple(reserved))
        expected = core._aligned_extent(group, pool, "subset-v1")
        offline = _packing._subset(group, pool)
        actual = native.subset(group, pool)
        if actual != expected or offline != expected:
            raise ValueError(f"subset mismatch {actual}, {offline} vs {expected}: {group}, {pool}")
        checked += 1

    small = tuple(product((1, 2), (1, 2, 3), (None, 2)))
    for items in product(small, repeat=3):
        compare(items)
        compare(items, ((0, 1), (5, 7)))
    rng = Random(32012)  # noqa: S311 - deterministic differential inputs
    for _ in range(768):
        sizes = (1, 7, MAX_INTEGER, MAX_INTEGER - 1, rng.randrange(1, MAX_INTEGER))
        compare([(rng.choice(sizes), rng.choice(sizes), rng.choice((None, None, None, 0, MAX_INTEGER)))
                 for _ in range(rng.randrange(1, 10))], ((3, 7), (11, MAX_INTEGER)))
    for n in (1, 2, 3, 7, 13, 14):
        compare([(MAX_INTEGER - i, MAX_INTEGER - 31 + i, None) for i in range(n)])
        compare([(MAX_INTEGER, 1, MAX_INTEGER)] * n, [(2*i, 2*i+1) for i in range(16)])
    return checked


def finite_checks(native: NativeHoldFastCandidate) -> int:
    """Compare complete proposals, backtracking cutoffs and work with the offline solver."""
    from arenaplan import _finite, check_placement
    from benchmarks import stress

    checked = 0

    def compare(instance, budget):
        nonlocal checked
        pools = {p.id: p for p in instance.pools}
        limits = {p.id: p.capacity for p in instance.pools}
        families = _search._families(instance, pools, limits)
        args = (instance, limits, families, pools, set(instance.conflicts), budget)
        expected = _finite.propose(*args)
        actual = _finite.propose(*args, native=native.finite)
        rows, work = actual
        if actual != expected or work > budget or rows is not None and check_placement(instance, rows):
            raise ValueError(f"finite search disagrees at {instance.name} budget {budget}: {expected}, {actual}")
        checked += work > 0

    for instance in small_instances():
        compare(instance, 16)
    for family, seed, index, trial in (
        ("tiles", 1, 2, 1), ("tiles", 1, 3, 1), ("relay", 1, 2, 0),
        ("tiles", 91, 8, 1), ("relay", 91, 3, 0), ("relay", 91, 5, 0),
    ):
        instance = stress.generate(family, seed, index, trial).instance
        for budget in (1, 2, 32, 49, 50, 97, 98, 120, 240, 1000):
            compare(instance, budget)
    for width in (1, 63, 64, 65, 127, 128, 129, 191, 192, 193, 255, 256):
        for count in (2, min(64, 4096 // width)):
            buffers = tuple(Buffer(str(i), 1, 1, ((i // 2, i // 2 + 1),), ("p",)) for i in range(count))
            compare(Instance("word boundaries", (Pool("p", width),), buffers), 256)
    if checked < 8000:
        raise ValueError("incomplete finite-domain replay")
    return checked


def consumer_checks(root: Path) -> int:
    """Require exact coverage of the shared layouts, including the real plan header."""
    from scripts import cross_check

    report = cross_check.compare(holdfast=root, require_expanded=True, replay=True)
    if report["disagreements"]:
        raise ValueError("HoldFast placement checker disagrees with the corpus")
    checked = 0
    for case, row in zip(cross_check.cases(), report["results"], strict=True):
        if not cross_check._supported(case.instance):
            expected = "unsupported"
        elif case.expected == "accepted":
            checked += 1
            expected = "consumed"
        else:
            expected = "not issued"
        if (row["case"] != case.name or row["holdfast"] != case.expected
                or row["holdfast_c"] != expected):
            raise ValueError(f"{case.name}: unexpected consumer outcome")
    if not checked:
        raise ValueError("no consumer executions")
    return checked


def qualify(root, compiler, evaluated, native, prove):
    from scripts.generate_holdfast import check

    host_digest = check(compiler)
    policies = search_checks(compiler)
    # Memoize only exact calls, including source bytes, for the finite replay.
    memo = HoldFastCandidate(cache(compiler.evaluate))
    if memo.source != evaluated.source:
        raise ValueError("first-fit source changed during qualification")
    replay = finite_replay(memo, native)
    for candidate in (evaluated, native):
        check_incumbent(candidate)
    counts = (64, 512, 513, 640)
    for count in counts:
        # 512 is the last packed scan, 513 enters the sparse graph,
        # and the common tick at 640 exceeds the edge budget.
        many = Instance("full scan", (Pool("p", count),), tuple(
            Buffer(str(i), 1, 1, ((0, 1),), ("p",)) for i in range(count)))
        expected = [{"id": str(i), "pool": "p", "offset": i} for i in range(count)]
        require_result(many, native, expected)
        if _search.greedy(many, {"p": count}) != expected:
            raise ValueError(f"packaged placement changed for {count} simultaneous buffers")
    mixed = mixed_orders(native)
    limits = graph_limits(native)
    probes = dense_probes(native)
    wide = wide_orders(native)
    subsets = subset_checks(native)
    finite = finite_checks(native)
    equations = word_checks(evaluated, native)
    translated = word_translation(root, native.source)
    sweep = word_translation(root, native.sweep_source)
    subset = word_translation(root, native.subset_source)
    domains = word_translation(root, native.finite_source)
    observed = word_translation(root, native.source + observations(equations).encode())
    prove(evaluated.source, translated, observed, sweep, subset, domains)
    reject_flipped_fit(root, native.source, equations)
    return {
        "scope": "simple interval first fit, subset packing bounds and finite-domain search",
        "consumer_layouts_checked": consumer_checks(root),
        "finite_replay": replay,
        "u64_observations": len(equations),
        "corrupt_observation_rejected": True,
        "incumbent_retained": True,
        "simultaneous_buffers_checked": counts,
        "mixed_orders_checked": mixed,
        "graph_limits_checked": limits,
        "dense_probes_checked": probes,
        "wide_orders_checked": wide,
        "subset_bounds_checked": subsets,
        "subset_source_sha256": sha256(native.subset_source).hexdigest(),
        "subset_c_sha256": native.subset_c_sha256,
        "finite_domains_checked": finite,
        "finite_source_sha256": sha256(native.finite_source).hexdigest(),
        "finite_c_sha256": native.finite_c_sha256,
        "descriptor_audits": ["Place", "PlaceSparse", "SweepRows", "SubsetBound", "FiniteSearch"],
        "search_decisions_checked": policies,
        "credit_decisions_checked": credit_checks(compiler),
        "host_sha256": host_digest,
        "source_sha256": sha256(evaluated.source).hexdigest(),
        "native_source_sha256": sha256(native.source).hexdigest(),
        "lowered_c_sha256": native.lowered_c_sha256,
        "sweep_source_sha256": sha256(native.sweep_source).hexdigest(),
        "sweep_c_sha256": native.sweep_c_sha256,
    }
