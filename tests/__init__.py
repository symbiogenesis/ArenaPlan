# SPDX-License-Identifier: Apache-2.0
"""Shared assertion for the imported planner test cases."""


def ensure(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)
