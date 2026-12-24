# SPDX-License-Identifier: GPL-3.0-or-later
"""Presets and the generate report for the other packages (ARCHITECTURE section 9.2)."""
from __future__ import annotations

import json
import math

from ..core.constants import ATTR_AUTO_SEAM, CHECKER_NAME, KEY_PREVIEW, SURFACE_CORES
from ..core.scene import find_low, settings

GUIDE_KINDS = ('FLOW', 'LOOP', 'DENSITY')           # what the engine uses; Seam strokes are for the UVs

# preset -> (surface_type, adaptivity, anisotropy, sharp_angle in degrees). CUSTOM is only the property defaults: it
# changes nothing. Angles near 30 harm the result even on a cube, so no preset goes below 60 [STUDY].
_PRESETS = {
    'ORGANIC': ('ORGANIC', 0.7, 0.2, 90.0),
    'HARD_SURFACE': ('HARD_SURFACE', 0.2, 0.0, 60.0),
}
_SEVERITY = {'followed': 1, 'partly': 2, 'not_followed': 3}      # 'ignored' counts only when all records are ignored

_syncing = False                                    # a preset writes the settings, or a setting resets the preset
_report: tuple[str, dict | None] = ('', None)       # the parsed report_json, by its text


# ------------------------------------------------------------------------------------------ presets

def apply_preset(context, preset: str) -> None:
    """Set surface_type, adaptivity, anisotropy and sharp_angle. Called when `source.preset` changes."""
    global _syncing
    values = _PRESETS.get(preset)
    if _syncing or values is None:
        return
    props = settings(context).generate
    _syncing = True
    try:
        props.surface_type, props.adaptivity, props.anisotropy = values[0], values[1], values[2]
        props.sharp_angle = math.radians(values[3])
    finally:
        _syncing = False


def preset_edited(scene) -> None:
    """The user changed one of the four settings by hand, so `source.preset` is no longer true."""
    global _syncing
    source = scene.retopro.source
    if _syncing or source.preset == 'CUSTOM':
        return
    _syncing = True
    try:
        source.preset = 'CUSTOM'
    finally:
        _syncing = False


def core_of(props) -> str:
    """Name of the engine core that the Surface Type setting stands for: 'organic' or 'hard'."""
    return SURFACE_CORES[props.surface_type]


def surface_changed(context) -> bool:
    """True when the current result was made by the other RetoPro engine than Surface Type stands for now.

    Cheap: it reads only the stored report. A result of QuadriFlow or of a version from before there were two engines
    names no core, and while QuadriFlow is chosen a new run would not use the switch either: both give False."""
    props = settings(context).generate
    made_by = section(report(context), 'addon').get('core')
    return bool(made_by) and props.engine == 'NATIVE' and made_by != core_of(props)


# ------------------------------------------------------------------------------------------- report

def report(context) -> dict | None:
    """The report of the current low-res, or None. Cheap: parsed once per text."""
    global _report
    low = find_low(context)
    text = low.retopro.report_json if low is not None else ''
    if _report[0] != text:
        try:
            parsed = json.loads(text) if text else None
        except ValueError:
            parsed = None
        _report = (text, parsed if isinstance(parsed, dict) else None)
    return _report[1]


def section(data: dict | None, name: str) -> dict:
    """One object of a report, {} when it is missing or null."""
    value = data.get(name) if data else None
    return value if isinstance(value, dict) else {}


def worst_strokes(data: dict | None) -> dict[int, dict]:
    """The deciding entry of every stroke id: a stroke has several records when it was mirrored or cut."""
    worst: dict[int, dict] = {}
    for entry in (data.get('strokes') if data else None) or ():
        stroke_id, best = entry.get('id'), worst.get(entry.get('id'))
        if stroke_id is not None and (
                best is None or _SEVERITY.get(entry.get('status'), 0) > _SEVERITY.get(best.get('status'), 0)):
            worst[stroke_id] = entry
    return worst


def members_of(data: dict | None) -> dict[int, tuple[int, ...]]:
    """Report id -> ids of the drawn strokes that were joined into it."""
    members = section(section(data, 'addon'), 'members')            # JSON turned the ids into strings
    return {i: tuple(members.get(str(i)) or (i,)) for i in worst_strokes(data)}


def dropped_strokes(data: dict | None) -> dict[int, tuple[str, str]]:
    """Id -> (kind, reason) of the drawn strokes that the addon could not send to the engine: they lay off the surface
    or were too short on it (`guides.api.dropped`). The engine's part of the report cannot know them."""
    found = {}
    for key, entry in section(section(data, 'addon'), 'dropped').items():
        try:
            found[int(key)] = (str(entry[0]), str(entry[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return found


def unfollowed(context) -> list[dict]:
    """{id, kind, status, reason} for every stroke that still exists and was not fully followed."""
    from ..guides import api as guides_api
    data = report(context)
    missed = {i: entry for i, entry in worst_strokes(data).items() if entry.get('status') != 'followed'}
    lost = dropped_strokes(data)
    if not missed and not lost:
        return []
    members, existing = members_of(data), guides_api.stroke_ids(context)
    found = [{'id': member, 'kind': str(entry.get('type') or '').upper(), 'status': entry.get('status') or 'ignored',
              'reason': entry.get('reason') or ''}
             for i, entry in missed.items() for member in members[i] if member in existing]
    named = {entry['id'] for entry in found}
    found += [{'id': i, 'kind': kind, 'status': 'not_followed', 'reason': reason}
              for i, (kind, reason) in lost.items() if i in existing and i not in named]
    return found


# Attributes that say nothing about manual work: Blender's own, and the one in which Auto Unwrap keeps its seams.
_BUILT_IN = ('position', 'uv_seam', 'material_index', ATTR_AUTO_SEAM)


def own_layers(low, imported) -> bool:
    """True when the low-res carries materials or attributes of the artist: paint, creases, bevel weights, sharp
    marks, custom attributes. `imported` are the attribute names right after the import (None: not recorded).

    UV maps and seams are the business of `uv.api.has_user_work`, and names with a dot are Blender's own
    (selection, hiding). Reads only names, so it is cheap."""
    me = low.data
    for material in me.materials:
        if material is not None and material.name != CHECKER_NAME and not material.get(KEY_PREVIEW):
            return True
    known = {*_BUILT_IN, *(imported or ()), *(layer.name for layer in me.uv_layers)}
    return any(not a.name.startswith('.') and a.name not in known for a in me.attributes)
