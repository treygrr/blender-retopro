# SPDX-License-Identifier: GPL-3.0-or-later
"""The manifest of the finished maps for the other packages (ARCHITECTURE section 9.5)."""
from __future__ import annotations

import json
import os

import bpy
import numpy as np

from ..core.scene import find_low

_manifest: tuple[str, dict | None] = ('', None)     # the parsed bake_json, by its text


def parse(text: str) -> dict | None:
    """A manifest from its text, or None when it is damaged or has no finished map."""
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        return None
    maps = parsed.get('maps') if isinstance(parsed, dict) else None
    good = isinstance(maps, dict) and maps and all(isinstance(m, dict) and isinstance(m.get('file'), str)
                                                   for m in maps.values())
    return parsed if good else None


def generated_placement(low) -> dict | None:
    """Where Generate put this low-res relative to its source (`core.scene.placement`), or None when its report does
    not say. Read from the object, because this package may not ask the Generate package at import time."""
    try:
        addon = json.loads(low.retopro.report_json).get('addon') if low.retopro.report_json else None
    except (ValueError, AttributeError):
        return None
    return addon.get('placement') if isinstance(addon, dict) else None


def world_scale(low) -> tuple[float, bool]:
    """The mean scale of an object in the world, and whether it is the same in all directions."""
    m = np.array(low.matrix_world.to_3x3(), np.float64)
    scale = float(np.linalg.norm(m, axis=0).mean())
    return scale, bool(np.abs(m.T @ m - scale ** 2 * np.eye(3)).max() <= 1e-3 * scale ** 2)


def absolute(path: str) -> str:
    """The absolute form of a path that may start with //."""
    return os.path.normpath(bpy.path.abspath(path))


def last_bake(context) -> dict | None:
    """The bake manifest of the current low-res, or None without a finished map. Never touches the disk."""
    global _manifest
    low = find_low(context)
    text = low.retopro.bake_json if low is not None else ''
    if _manifest[0] != text:
        _manifest = (text, parse(text))
    return _manifest[1]


def map_info(context, map_type: str) -> dict | None:
    """The manifest entry of one map, with `file` as an absolute path, or None. Never touches the disk."""
    manifest = last_bake(context)
    entry = manifest['maps'].get(map_type) if manifest else None
    if entry is None:
        return None
    return {**entry, 'file': absolute(entry['file'])}


def missing_files(context) -> list[str]:
    """Types of the finished maps whose file is gone. Checks the disk: only for operators and enter hooks."""
    manifest = last_bake(context)
    if manifest is None:
        return []
    return [kind for kind in manifest['maps'] if not os.path.isfile(map_info(context, kind)['file'])]
