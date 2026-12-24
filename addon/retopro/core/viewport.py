# SPDX-License-Identifier: GPL-3.0-or-later
"""Temporary changes to the shading of the 3D viewports. The UV checker and the result preview use it."""
from __future__ import annotations

import json

import bpy

# Screen property with the old values, as JSON: {index of the area in the screen: {attribute: old value}}. The changed
# shading is saved with the file (its screens are part of it), so what the artist had must be saved with it too: or
# opening a file that was saved in the UVs or the Done step would leave every viewport in Material Preview for good.
KEY = "retopro_shading"
_saved: dict[tuple[int, str], object] = {}      # (address of the View3D, attribute) -> old value; plain values only


def _spaces():
    """(screen, index of the area, View3D) of every 3D viewport."""
    # All screens, not only the visible one: otherwise a switch to another workspace would show the old
    # shading, and restoring from there would leave the first workspace changed.
    for screen in bpy.data.screens:
        for index, area in enumerate(screen.areas):
            if area.type == 'VIEW_3D':
                yield screen, index, area.spaces.active


def _plain(value):
    return tuple(value) if hasattr(value, '__len__') and not isinstance(value, str) else value


def _stored(screen) -> dict:
    """What the file remembers for the viewports of `screen`."""
    try:
        value = json.loads(screen.get(KEY) or '{}')
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def _from_file(value):
    return tuple(value) if isinstance(value, list) else value


def set_shading(context, **values) -> None:
    """Set attributes of View3DShading on all 3D viewports. The first call for an attribute remembers its old value,
    in this session and in the screen, so that `restore_shading` also works after the file was saved and opened."""
    for screen in bpy.data.screens:
        stored = _stored(screen)
        before = json.dumps(stored, sort_keys=True)
        for owner, index, space in _spaces():
            if owner != screen:
                continue
            address = space.as_pointer()
            entry = stored.get(str(index))
            entry = entry if isinstance(entry, dict) else {}
            for name, value in values.items():
                old = _plain(getattr(space.shading, name))
                setattr(space.shading, name, value)
                if (address, name) not in _saved:
                    # In a file that was just opened the present value may be ours already; the file knows the old one.
                    _saved[(address, name)] = _from_file(entry[name]) if name in entry else old
                entry[name] = _saved[(address, name)]
            stored[str(index)] = entry
        if json.dumps(stored, sort_keys=True) != before:
            screen[KEY] = json.dumps(stored, sort_keys=True)


def restore_shading(context) -> None:
    """Undo every `set_shading`, also one of before the file was saved. Does nothing when there was none."""
    for screen in bpy.data.screens:
        stored = _stored(screen)
        for owner, index, space in _spaces():
            if owner != screen:
                continue
            address = space.as_pointer()
            entry = stored.get(str(index))
            old = {name: _from_file(value) for name, value in entry.items()} if isinstance(entry, dict) else {}
            old.update({key[1]: value for key, value in _saved.items() if key[0] == address})     # this session knows best
            # `type` first, because the values that are allowed for the other attributes can depend on it.
            for name in sorted(old, key=lambda name: name != 'type'):
                try:
                    setattr(space.shading, name, old[name])
                except (AttributeError, TypeError, ValueError):
                    pass                            # the value is no longer allowed, so keep the present one
        if KEY in screen:
            del screen[KEY]
    _saved.clear()


def forget() -> None:
    """After loading a file the remembered values belong to viewports that no longer exist. What the loaded file
    remembers in its screens stays."""
    _saved.clear()
