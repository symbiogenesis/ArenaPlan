# SPDX-License-Identifier: Apache-2.0
"""Offline viewer inputs, layout annotations and inert browser payload."""

import json
import tempfile
import unittest
from pathlib import Path

import arenaplan as ap
from viewer import comparison, demo, render
from viewer.__main__ import main


def embedded(html: str) -> list:
    data = html.split('<script type="application/json" id="data">')[1].split("</script>")[0]
    return json.loads(data)


class TestViewer(unittest.TestCase):
    def test_demo_rechecks_the_same_placements_after_delay(self):
        before, late = demo()
        baseline, selected = before["layouts"]
        self.assertEqual((baseline["total"], selected["total"]), (9, 7))
        self.assertFalse(baseline["findings"] or selected["findings"])
        self.assertFalse(late["layouts"][0]["findings"])
        failed = late["layouts"][1]
        self.assertEqual(failed["positions"], selected["positions"])
        self.assertEqual(failed["findings"], ["overlap: decode/encode"])
        self.assertEqual(failed["overlaps"], [
            {"ids": ["decode", "encode"], "ticks": [(2, 3)], "explicit": False,
             "pool": "scratch", "bytes": (0, 2)}
        ])

    def test_reservations_padding_aliases_and_explicit_conflict(self):
        instance = ap.parse_instance({
            "name": "views", "pools": [{"id": "a", "capacity": 16, "reserved": [[0, 2]]},
                                       {"id": "b", "capacity": 4}],
            "buffers": [
                {"id": "root", "size": 4, "allowed_pools": ["a"], "alignment": 4,
                 "intervals": [[1, 2], [4, 5]]},
                {"id": "view", "size": 1, "allowed_pools": ["a"], "intervals": [[1, 5]],
                 "alias_of": "root", "alias_offset": 1},
                {"id": "other", "size": 1, "allowed_pools": ["a", "b"]},
            ],
            "conflicts": [["view", "other"]]
        })
        rows = [{"id": "root", "pool": "a", "offset": 4}, {"id": "view", "pool": "a", "offset": 5}]
        model = comparison(instance, [*rows, {"id": "other", "pool": "b", "offset": 0}],
                           [*rows, {"id": "other", "pool": "a", "offset": 5}])
        baseline, selected = model["layouts"]
        self.assertEqual(baseline["heights"], {"a": 8, "b": 1})
        self.assertEqual(baseline["positions"][0]["padding"], 2)
        self.assertNotIn("padding", baseline["positions"][1])
        self.assertEqual(model["edges"], [{"ids": ["view", "other"], "ticks": [], "explicit": True}])
        self.assertEqual(selected["overlaps"][0]["bytes"], (5, 6))

    def test_cli_accepts_result_and_keeps_integers_and_user_text_inert(self):
        identifier = '</script><script>alert("a")</script>'
        limit = (1 << 63) - 1
        instance = {"name": "large", "pools": [{"id": "__proto__", "capacity": limit}], "buffers": [
            {"id": identifier, "size": 0, "allowed_pools": ["__proto__"]}]}
        rows = [{"id": identifier, "pool": "__proto__", "offset": limit}]
        with tempfile.TemporaryDirectory() as tmp:
            args = []
            for key, data in [("instance", instance), ("baseline", rows),
                              ("selected", {"placement": rows, "evidence": {"pool_heights": {"a": 1}}})]:
                path = Path(tmp, key + ".json")
                path.write_text(json.dumps(data), encoding="utf-8")
                args.extend(["--" + key, str(path)])
            out = Path(tmp, "layout.html")
            main([*args, "--output", str(out)])
            html = out.read_text(encoding="utf-8")
        self.assertNotIn(identifier, html)
        self.assertNotIn("<script src=", html)
        selected = embedded(html)[0]["layouts"][1]
        self.assertEqual(selected["positions"][0]["id"], identifier)
        self.assertEqual(selected["positions"][0]["offset"], str(limit))
        self.assertEqual(selected["heights"], {"__proto__": "0"})

    def test_no_buffers_or_missing_placement(self):
        instance = ap.parse_instance({"name": "empty", "pools": [{"id": "p", "capacity": 0}], "buffers": []})
        self.assertEqual(embedded(render([comparison(instance, [], [])]))[0]["layouts"][0]["total"], "0")
        with self.assertRaisesRegex(ValueError, "cannot draw"):
            comparison(instance, [], {"placement": None})
