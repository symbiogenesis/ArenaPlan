# SPDX-License-Identifier: Apache-2.0
"""Regression checks for the equal-budget, two-pool comparison."""

import random
import unittest
from unittest.mock import patch

import arenaplan as ap
from arenaplan import _portfolio
from benchmarks import portfolio


class PortfolioBenchmarkTests(unittest.TestCase):
    def test_reproducible_cases_and_strategy_isolation(self):
        original = _portfolio.propose
        rows = portfolio.measure(2)
        self.assertIs(_portfolio.propose, original)
        self.assertEqual(rows, [(544, 530, 494), (451, 447, 411)])
        self.assertEqual(portfolio.measure(1), rows[:1])
        with self.assertRaises(ValueError):
            portfolio.measure(0)

    def test_invalid_layout_or_wrong_budget_stops_measurement(self):
        rng = random.Random(portfolio.SEED)  # noqa: S311 - deterministic synthetic case
        instance = portfolio.mixed_case(rng, 0)
        original = _portfolio.propose
        result = ap.solve(instance, auto=True, work_budget=portfolio.BUDGET)
        result["placement"][0]["offset"] = 10001
        with patch("benchmarks.portfolio.ap.solve", return_value=result):
            with self.assertRaises(ValueError):
                portfolio.measure(1)
            self.assertIs(_portfolio.propose, original)
            result["evidence"]["search_work"] = portfolio.BUDGET + 1
            with self.assertRaisesRegex(ValueError, "budget"):
                portfolio.measure(1)

    def test_summary_counts_losses_and_weights_each_case_equally(self):
        report = portfolio.render([(100, 75, 100), (200, 200, 250), (400, 500, 200)])
        self.assertIn("700 bytes", report)
        self.assertIn("| Extra orders | 1 | 1 | 1 | 775 | 0.000% | -10.714% |", report)
        self.assertIn("| Extra orders and repair | 1 | 1 | 1 | 550 | 8.333% | 21.429% |", report)
