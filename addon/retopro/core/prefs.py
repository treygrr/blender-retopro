# SPDX-License-Identifier: GPL-3.0-or-later
"""Addon preferences: no settings, only the state of the two engines and the documents that come with them."""
from __future__ import annotations

import os

import bpy

from . import engine_client, runtime
from .constants import CORE_LABELS, CORES

# The COLAMD licence requires that end users can reach the notices.
DOCUMENTS = (("Third-Party Notices", "THIRD_PARTY_NOTICES.txt"), ("User Guide", "USER_GUIDE.txt"))
_ICONS = {'OK': 'CHECKMARK', 'UNKNOWN': 'QUESTION'}

_found: dict[str, str] = {}     # file name -> path, filled once by register() because draw must not touch the disk


class RETOPRO_OT_engine_check(bpy.types.Operator):
    bl_idname = "retopro.engine_check"
    bl_label = "Check Engine"
    bl_description = "Start both RetoPro engines once to see whether they work on this system"
    bl_options = {'INTERNAL'}

    def execute(self, _context) -> set[str]:
        engine_client.probe_engine(force=True)
        states = [(core, *engine_client.engine_status(core)) for core in CORES]
        good = all(code == 'OK' for _core, code, _text in states)
        self.report({'INFO' if good else 'WARNING'},
                    ". ".join(f"Engine, {CORE_LABELS[core]}: {text}" for core, _code, text in states))
        runtime.tag_redraw()
        return {'FINISHED'}


class RETOPRO_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = engine_client.PACKAGE

    def draw(self, _context) -> None:
        layout = self.layout
        row = layout.row()
        row.label(text=f"System: {engine_client.platform_dir()}")
        row.operator("retopro.engine_check", text="Check", icon='FILE_REFRESH')
        for core in CORES:                              # one line per engine, in the words of the Surface Type switch
            code, text = engine_client.engine_status(core)
            row = layout.row()
            row.alert = code not in _ICONS
            row.label(text=f"Engine, {CORE_LABELS[core]}: {text}", icon=_ICONS.get(code, 'ERROR'))
        for label, name in DOCUMENTS:
            row = layout.row()
            row.label(text=label)
            button = row.row()
            button.enabled = name in _found
            button.operator("wm.path_open", text="Open" if name in _found else "Not in this build",
                            icon='TEXT').filepath = _found.get(name, "")


CLASSES = (RETOPRO_OT_engine_check, RETOPRO_AP_preferences)


def register() -> None:
    _found.clear()
    for _label, name in DOCUMENTS:
        path = os.path.join(engine_client.ROOT, name)
        if os.path.isfile(path):
            _found[name] = path
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
