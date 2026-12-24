# SPDX-License-Identifier: GPL-3.0-or-later
"""Step 1: pick the high-res mesh, check it and make a fixed copy."""
import bpy

from . import ops, props

CLASSES = (*props.CLASSES, *ops.CLASSES)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
