# SPDX-License-Identifier: GPL-3.0-or-later
"""Step 2: guide strokes. The only package that touches the Grease Pencil API."""
import bpy

from . import api, ops, props

CLASSES = (*props.CLASSES, *ops.CLASSES)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    api.cancel_count()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
