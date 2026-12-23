# SPDX-License-Identifier: Apache-2.0
"""Generate a self-contained, offline comparison of two ArenaPlan layouts."""

import json
from dataclasses import asdict, replace
from itertools import combinations
from pathlib import Path
from typing import Any

import arenaplan as ap
from arenaplan.cli import read_json

HERE = Path(__file__).parent


def _shared_ticks(left: ap.Buffer, right: ap.Buffer) -> list[tuple[int, int]]:
    return [(max(a, c), min(b, d)) for a, b in left.intervals for c, d in right.intervals
            if max(a, c) < min(b, d)]


def _layout(instance: ap.Instance, raw: object, edges: list[dict[str, Any]]) -> dict[str, Any]:
    placement = raw.get("placement") if isinstance(raw, dict) else raw
    findings = ap.check_placement(instance, placement)
    # An invalid *layout* can be useful to draw. A missing or ambiguous row cannot.
    if any(f.startswith(("schema:", "identity:")) for f in findings):
        raise ValueError("cannot draw placement: " + "; ".join(findings))
    heights = {p.id: max((end for _, end in p.reserved), default=0) for p in instance.pools}
    positions = {row["id"]: row.copy() for row in placement}
    reserved = {p.id: p.reserved for p in instance.pools}
    for buf in instance.buffers:
        row = positions[buf.id]
        pool = row["pool"]
        if pool not in heights:
            raise ValueError(f"cannot draw unknown pool {pool}")
        row["end"] = row["offset"] + buf.size
        if buf.size:
            heights[pool] = max(heights[pool], row["end"])

    # The nearest lower byte bound comes from reservations or objects that
    # cannot share bytes with this buffer. Display local padding, not savings
    # that could necessarily be achieved by moving this object or its family.
    floor = {name: max((end for start, end in reserved[row["pool"]]
                        if start < row["offset"]), default=0)
             for name, row in positions.items()}
    overlaps = []
    for edge in edges:
        left, right = (positions[name] for name in edge["ids"])
        if left["pool"] != right["pool"]:
            continue
        for low, high in [(left, right), (right, left)]:
            if low["offset"] < high["offset"] and low["offset"] < low["end"]:
                floor[high["id"]] = max(floor[high["id"]], low["end"])
        start, end = max(left["offset"], right["offset"]), min(left["end"], right["end"])
        if start < end:
            overlaps.append({**edge, "pool": left["pool"], "bytes": (start, end)})
    for buf in instance.buffers:
        row = positions[buf.id]
        base = floor[buf.id]
        if buf.size and not buf.alias_of and base <= row["offset"] and not row["offset"] % buf.alignment:
            row.update(floor=base, padding=(-base) % buf.alignment)

    return {"positions": list(positions.values()), "heights": heights,
            "findings": findings, "overlaps": overlaps, "total": sum(heights.values())}


def comparison(instance: ap.Instance, baseline: object, selected: object) -> dict[str, Any]:
    """Check both layouts independently and explain conflicting byte ranges."""
    explicit = set(instance.conflicts)
    edges = []
    for left, right in combinations(instance.buffers, 2):
        if (left.alias_of or left.id) == (right.alias_of or right.id):
            continue
        common = _shared_ticks(left, right)
        forced = tuple(sorted((left.id, right.id))) in explicit
        if common or forced:
            edges.append({"ids": [left.id, right.id], "ticks": common, "explicit": forced})
    return {"instance": asdict(instance), "edges": edges,
            "layouts": [_layout(instance, placement, edges) for placement in (baseline, selected)]}


def demo() -> list[dict[str, Any]]:
    examples = HERE.parent / "examples"
    instance = ap.parse_instance(read_json(examples / "instance.json", {}))
    baseline = read_json(examples / "baseline.json", {})
    selected = ap.plan(instance, baseline, candidates=[ap.TwoStackCandidate(max_objects=3)])
    delayed = replace(instance, buffers=tuple(
        replace(b, intervals=((0, 3),)) if b.id == "decode" else b for b in instance.buffers
    ), assumptions=("Decode now finishes at tick 3.",))
    return [comparison(i, baseline, selected) for i in (instance, delayed)]


def _decimal_strings(value: Any) -> Any:
    # JSON.parse would silently round large offsets, endpoints and totals.
    if type(value) is int:
        return str(value)
    if isinstance(value, dict):
        return {k: _decimal_strings(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_decimal_strings(v) for v in value]
    return value


def render(scenarios: list[dict[str, Any]]) -> str:
    """Keep user data inert even for identifiers containing a closing script tag."""
    data = json.dumps(_decimal_strings(scenarios), separators=(",", ":")).replace("<", "\\u003c")
    return ((HERE / "index.html").read_text(encoding="utf-8")
            .replace("/* VIEWER_CSS */", (HERE / "viewer.css").read_text(encoding="utf-8"))
            .replace("/* VIEWER_JS */", (HERE / "viewer.js").read_text(encoding="utf-8"))
            .replace("<!-- SCENARIOS -->", data))
