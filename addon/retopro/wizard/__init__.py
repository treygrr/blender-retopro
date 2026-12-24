# SPDX-License-Identifier: GPL-3.0-or-later
"""The panel in the sidebar and the navigation between the steps."""
import bpy

from . import ops, panel, props

CLASSES = (*props.CLASSES, *ops.CLASSES, *panel.CLASSES)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
