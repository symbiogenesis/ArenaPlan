# SPDX-License-Identifier: Apache-2.0
"""Compile the checked-in HoldFast lowering once per platform build."""

import sys

from setuptools import Extension, setup

setup(ext_modules=[
    Extension(
        "arenaplan._holdfast",
        sources=["arenaplan/native/module.c", "arenaplan/native/first_fit.c", "arenaplan/native/sweep.c"],
        depends=["arenaplan/native/holdfast.h", "arenaplan/native/holdfast_runtime.h"],
        extra_compile_args=["/std:c11", "/O2"] if sys.platform == "win32" else ["-std=c11", "-O3"],
    )
])
