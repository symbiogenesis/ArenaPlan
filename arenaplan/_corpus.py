# SPDX-License-Identifier: Apache-2.0
# Adapted from FreeHold for ArenaPlan. See NOTICE for provenance.
"""Synthetic interval traces and their separate-reservation baselines."""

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
