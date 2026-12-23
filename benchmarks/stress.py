# SPDX-License-Identifier: Apache-2.0
"""Search for difficult feasible inputs and measure a separate, unprobed family."""

import argparse
import json
import random
import time
import tracemalloc
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from statistics import median

import arenaplan as ap
from arenaplan.cli import unique_object

SCHEMA = "arenaplan-stress-v1"
FAMILIES = ("tiles", "relay")
PROBE_STEPS = 48


@dataclass
class Case:
    instance: ap.Instance
    witness: ap.Placement
    family: str
    index: int
    trial: int


def _tiles(rng, space):
    """Redraw the spatial partition at each synchronized release."""
    for start in (0, 4, 8):
        for lo, hi in space:
            cut = lo + 4 * rng.randint(2, (hi - lo) // 4 - 2)
            for a, b in ((lo, cut), (cut, hi)):
                yield a, b - a - rng.randrange(4), [[start, start + 4]]


def _relay(rng, space):
    """Keep spatial lanes fixed, returning to the same allocation after a gap."""
    for lane, (lo, hi) in enumerate(space):
        cut = lo + 4 * rng.randint(2, (hi - lo) // 4 - 2)
        t = rng.randrange(4) + lane
        for a, b in ((lo, cut), (cut, hi)):
            yield a, b - a - rng.randrange(5), [[t, t + 3], [t + 7, t + 10]]
            yield a, b - a - rng.randrange(5), [[t + 3, t + 7]]


def generate(family: str, seed: int, index: int, trial: int = 0) -> Case:
    """Construct a valid layout before deriving alignments, views, pins and edges."""
    if family not in FAMILIES or (family == "relay" and trial):
        raise ValueError("unknown family or attempted probe of relay")
    rng = random.Random(f"{SCHEMA}/{family}/{seed}/{index}/{trial}")  # noqa: S311 - repeatable fixtures
    names = list("AB" if family == "tiles" else "ABC")
    pools, tiles = [], []
    for pool in names:
        left = rng.choice([24, 36, 48])
        right = left + rng.choice([4, 8, 12])
        end = right + rng.choice([24, 32, 40, 48])
        capacity = end + rng.choice([0, 4, 8, 12])
        pools.append({"id": pool, "capacity": capacity, "reserved": [[left, right]]})
        partition = _tiles if family == "tiles" else _relay
        for base, size, lifetime in partition(rng, [(0, left), (right, end)]):
            tiles.append((pool, base, size, lifetime))

    # Random identifiers and input order do not encode the construction order.
    rng.shuffle(tiles)
    buffers, witness = [], []

    def alignment(x):
        return rng.choice([a for a in (1, 2, 3, 4, 6, 8, 12, 16) if x % a == 0])

    for i, (pool, base, size, lifetime) in enumerate(tiles):
        name = f"b{i}"
        allowed = names if i == 1 or (i > 2 and rng.random() < 0.55) else [pool]
        row = {"id": name, "allowed_pools": allowed, "size": size, "alignment": alignment(base),
               "intervals": lifetime}
        if i == 0:
            row.update(fixed_pool=pool, fixed_offset=base)
        if i == 1:
            row["alignment"] = 4
        if i == 2:
            row["alignment"] = 1
        buffers.append(row)
        witness.append({"id": name, "pool": pool, "offset": base})
        if i % 6 == 2:
            displacement = rng.randint(1, size - 1)
            stop = lifetime[-1][1]
            lifetime[-1][1] -= 1  # Only a view protects the last tick.
            buffers.append({"id": f"v{i}", "alias_of": name, "alias_offset": displacement,
                            "allowed_pools": allowed, "alignment": alignment(base + displacement),
                            "size": rng.randint(1, size - displacement), "intervals": [[stop - 2, stop]]})
            witness.append({"id": f"v{i}", "pool": pool, "offset": base + displacement})

    # Add genuine extra separations, including pairs with disjoint lifetimes.
    possible = []
    for i, j in combinations(range(len(tiles)), 2):
        p, a, s, ti = tiles[i]
        q, b, t, tj = tiles[j]
        if p == q and (a + s <= b or b + t <= a) and all(
                x >= v or u >= y for x, y in ti for u, v in tj):
            possible.append([f"b{i}", f"b{j}"])
    rng.shuffle(possible)
    rng.shuffle(buffers)
    instance = ap.parse_instance({"name": f"{family}-{seed}-{index}-{trial}", "pools": pools,
                                  "buffers": buffers, "conflicts": possible[:rng.randint(3, 8)]})
    ap.pool_heights(instance, witness)  # Hard failure on any invalid construction.
    return Case(instance, witness, family, index, trial)


def _run(instance: ap.Instance, budget: int, *, certify=True):
    return ap.solve(instance, auto=True, certify=certify, work_budget=budget, replay_budget=0)


def _check(case: Case, result: dict, budget: int) -> tuple[str, int | None]:
    inst = case.instance
    evidence = result["evidence"]
    if (evidence["instance_digest"] != ap.instance_digest(inst)
            or evidence["search_budget"] != budget or type(evidence["search_work"]) is not int
            or not 0 <= evidence["search_work"] <= budget or evidence["objective"]["mode"] != "global"):
        raise ValueError("wrong instance, work or search objective")
    if result["placement"] is None:
        if evidence["status"] != "unknown" or evidence["pool_heights"] is not None:
            raise ValueError("a checked construction rules out infeasibility")
        return "unknown", None
    checked = ap.verify_evidence(inst, result, work_budget=0)
    if checked["status"] not in ("checked feasible", "checked optimal"):
        raise ValueError("layout or zero-tuple replay failed")
    return checked["status"], sum(checked["pool_heights"].values())


def select(seed: int, index: int, probes: int) -> Case:
    """Use a finite probe on the tiles family only. Prefer misses, then excess bytes."""
    if probes < 1:
        raise ValueError("at least one probe is required")

    def difficulty(case):
        result = _run(case.instance, PROBE_STEPS, certify=False)
        _, used = _check(case, result, PROBE_STEPS)
        witness = sum(ap.pool_heights(case.instance, case.witness).values())
        return used is None, Fraction(used or 0, witness), result["evidence"]["search_work"]

    return max((generate("tiles", seed, index, i) for i in range(probes)), key=difficulty)


def _floor(inst: ap.Instance) -> int:
    """Every live positive root needs separate bytes, independent of its pool."""
    events = {}
    for b in inst.buffers:
        if b.alias_of is None:
            for start, end in b.intervals:
                events[start] = events.get(start, 0) + b.size
                events[end] = events.get(end, 0) - b.size
    live = peak = 0
    for t in sorted(events):
        live += events[t]
        peak = max(peak, live)
    return peak + sum(b - a for pool in inst.pools for a, b in pool.reserved)


def _measure(case: Case, budget: int, memory: bool) -> dict:
    start = time.perf_counter_ns()
    result = _run(case.instance, budget)
    elapsed = time.perf_counter_ns() - start
    _check(case, result, budget)
    peak = None
    if memory:
        if tracemalloc.is_tracing():
            raise ValueError("memory measurement requires a separate process without tracing")
        tracemalloc.start()
        try:
            repeat = _run(case.instance, budget)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        if repeat != result:
            raise ValueError("the memory measurement did not reproduce the timed solve")
    return {"family": case.family, "index": case.index, "trial": case.trial,
            "elapsed_ns": elapsed, "peak_python_bytes": peak, "result": result}


def measure(seed=1, count=4, probes=3, budget=500, *, memory=False, frozen=None) -> dict:
    if frozen is not None:
        render(frozen)
        seed, count, probes = (frozen[k] for k in ("seed", "count", "probes"))
    if count < 1 or probes < 1 or budget < 0:
        raise ValueError("count and probes must be positive, budget nonnegative")
    rows = []
    for family in FAMILIES:
        for index in range(count):
            if frozen is not None:
                case = generate(family, seed, index, frozen["cases"][len(rows)]["trial"])
            elif family == "tiles":
                case = select(seed, index, probes)
            else:
                case = generate(family, seed, index)
            rows.append(_measure(case, budget, memory))
    return {"schema": SCHEMA, "seed": seed, "count": count, "probes": probes, "budget": budget,
            "memory": memory, "cases": rows}


def render(report: dict) -> str:
    """Regenerate witnesses and replay placements without repeating the probe or search."""
    if (report["schema"] != SCHEMA or type(report["memory"]) is not bool
            or any(type(report[k]) is not int for k in ("seed", "count", "probes", "budget"))
            or report["count"] < 1 or report["probes"] < 1 or report["budget"] < 0
            or len(report["cases"]) != len(FAMILIES) * report["count"]):
        raise ValueError("invalid stress report")
    lines = [f'Seed {report["seed"]}, {report["probes"]} probes per tiles case, '
             f'{report["budget"]} steps per measured solve. Zero Cartesian replay tuples.',
             "Byte totals include fits only. Timing and work include misses.", "",
             "| Family | Fits | Optimal | Smaller / equal / larger | Bytes | Witness | Gap | Work | "
             "Median ms | p95 ms | Peak Python bytes |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    count = report["count"]
    for group, family in enumerate(FAMILIES):
        times, peaks = [], []
        smaller = equal = larger = total = reference = gap = work = optimal = 0
        for index, row in enumerate(report["cases"][group * count:(group + 1) * count]):
            trial, elapsed, peak = row["trial"], row["elapsed_ns"], row["peak_python_bytes"]
            if (row["family"] != family or type(row["index"]) is not int or row["index"] != index
                    or type(trial) is not int or not 0 <= trial < report["probes"]
                    or type(elapsed) is not int or elapsed < 0 or (peak is not None) != report["memory"]
                    or peak is not None and (type(peak) is not int or peak < 0)):
                raise ValueError("invalid case, timing or allocation record")
            case = generate(family, report["seed"], index, trial)
            result = row["result"]
            status, used = _check(case, result, report["budget"])
            times.append(elapsed)
            if peak is not None:
                peaks.append(peak)
            work += result["evidence"]["search_work"]
            if used is None:
                continue
            witness = sum(ap.pool_heights(case.instance, case.witness).values())
            optimal += status == "checked optimal"
            smaller += used < witness
            equal += used == witness
            larger += used > witness
            reference += witness
            total += used
            if status != "checked optimal":
                gap += used - _floor(case.instance)
        p95 = sorted(times)[(95 * count - 1) // 100]
        peak_text = f"{max(peaks):,}" if peaks else "—"
        lines.append(f"| {family} | {smaller + equal + larger}/{count} | {optimal} | "
                     f"{smaller} / {equal} / {larger} | {total:,} | {reference:,} | {gap:,} | "
                     f"{work:,} | {median(times) / 1e6:.2f} | {p95 / 1e6:.2f} | {peak_text} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=4, help="measured cases per family")
    parser.add_argument("--probes", type=int, default=3, help="candidate constructions per tiles case")
    parser.add_argument("--work-budget", type=int, default=500)
    parser.add_argument("--memory", action="store_true", help="trace Python allocations in a separate run")
    parser.add_argument("--save", type=Path, help="write a new JSON report")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--replay", type=Path, help="recheck a saved report without solving")
    group.add_argument("--frozen", type=Path, help="measure the exact cases from a prior report without selection")
    args = parser.parse_args()
    report = None
    if source := args.replay or args.frozen:
        report = json.loads(source.read_bytes(), object_pairs_hook=unique_object)
    if not args.replay:
        report = measure(args.seed, args.count, args.probes, args.work_budget, memory=args.memory, frozen=report)
    print(render(report))
    if args.save:
        with args.save.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=1)
            stream.write("\n")


if __name__ == "__main__":
    main()
