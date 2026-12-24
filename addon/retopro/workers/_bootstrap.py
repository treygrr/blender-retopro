# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets a worker script import `retopro.core...` without running the addon's own __init__.py.

A child Blender starts with factory settings and does not register the addon, so there are no operators in it.
"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

if "retopro" not in sys.modules:
    package = types.ModuleType("retopro")
    package.__path__ = [ROOT]
    sys.modules["retopro"] = package
