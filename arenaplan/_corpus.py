# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Synthetic interval traces and their separate-reservation baselines."""

from typing import Any

from arenaplan import core as planner


def separate_baseline(instance: planner.Instance) -> planner.Placement:
    offset = 0
    result: planner.Placement = []
    for buffer in instance.buffers:
        result.append({"id": buffer.id, "pool": instance.pools[0].id, "offset": offset})
        offset += buffer.size
    return result


def comparison_corpus() -> list[planner.Instance]:
    """Declared synthetic traces; no production-workload or universal scaling claim."""
    definitions = [
        ("adjacent", [(3, 0, 1), (2, 1, 2), (4, 2, 3)]),
        ("equal-overlap", [(2, 0, 2), (2, 1, 3), (2, 2, 4)]),
        ("mixed-crossing", [(3, 0, 3), (2, 2, 4), (1, 1, 2), (2, 3, 5)]),
        ("nested", [(1, 0, 7), (3, 1, 3), (2, 4, 6)]),
    ]
    definitions.extend((f"moving-window-{count}", [(1 + (i * 7) % 17, i, i + 7) for i in range(count)])
                       for count in (32, 128, 512))
    definitions.extend((f"mixed-durations-{count}",
                        [(1 + (i * 29) % 31, (i * 37) % 113, (i * 37) % 113 + 1 + (i * 19) % 47)
                         for i in range(count)]) for count in (32, 128))
    return [planner.parse_instance({"name": name, "pools": [{"id": "arena", "capacity": sum(r[0] for r in rows)}],
                                    "buffers": [{"id": f"buffer-{index}", "size": size,
                                                 "allowed_pools": ["arena"], "intervals": [[start, end]]}
                                                for index, (size, start, end) in enumerate(rows)],
                                    "assumptions": ["Synthetic single-pool trace; declared intervals are the complete reuse horizon."]})
            for name, rows in definitions]


def service_demo() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Four asynchronous workers, each with exclusive scratch phases, in bytes."""
    unit = 1024 * 1024
    buffers: list[dict[str, Any]] = []
    baseline: list[dict[str, Any]] = []
    candidate: list[dict[str, Any]] = []
    for worker in range(4):
        for phase, size, start in (("a", 4, 0), ("b", 3, 1)):
            name = f"worker-{worker}-{phase}"
            buffers.append({"id": name, "size": size * unit, "alignment": unit,
                            "intervals": [[start, start + 1]], "allowed_pools": ["scratch"]})
            baseline.append({"id": name, "pool": "scratch",
                             "offset": (worker * 7 + (4 if phase == "b" else 0)) * unit})
            candidate.append({"id": name, "pool": "scratch", "offset": worker * 4 * unit})
    conflicts = [[left["id"], right["id"]]
                 for i, left in enumerate(buffers) for right in buffers[i + 1:]
                 if left["id"].split("-")[1] != right["id"].split("-")[1]]
    instance = {
        "name": "bounded-service-four-workers",
        "pools": [{"id": "scratch", "capacity": 28 * unit}],
        "buffers": buffers, "conflicts": conflicts,
        "assumptions": ["Each worker finishes all phase-A users before phase B.",
                        "Workers progress independently; cross-worker conflicts are explicit.",
                        "Synthetic scratch only; metadata and target timing are unmeasured."],
    }
    return instance, baseline, candidate
