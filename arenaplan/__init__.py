# SPDX-License-Identifier: Apache-2.0
"""Checked static memory planning for bounded workloads."""

import sys

# Check before importing modules that use Python 3.15 syntax. A checkout
# can be run directly without an installer checking Requires-Python.
if sys.version_info < (3, 15):
    raise ImportError(
        f"ArenaPlan requires Python 3.15 or newer, found {sys.version_info[0]}.{sys.version_info[1]}"
    )

# Load the built-in search engine with the public planner. The first
# solve then needs no file I/O for interval placement or greedy search.
from . import _search as _search
from .core import (
    Buffer,
    Candidate,
    Instance,
    Placement,
    PlannerError,
    Pool,
    UnsupportedError,
    certify_placement,
    check_placement,
    instance_digest,
    parse_instance,
    plan,
    pool_heights,
    solve,
    verify_evidence,
)
from .reuse import reuse_cost
from .structure import TwoStackCandidate

__all__ = [
    "Buffer", "Candidate", "Instance", "Placement", "PlannerError", "Pool",
    "TwoStackCandidate", "UnsupportedError", "certify_placement", "check_placement",
    "instance_digest", "parse_instance", "plan", "pool_heights", "reuse_cost", "solve", "verify_evidence",
]
