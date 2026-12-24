# SPDX-License-Identifier: GPL-3.0-or-later
"""The four map types, which of them are wanted, and what stands in the way of a bake. Cheap: panels call this."""
from __future__ import annotations

import os
from typing import NamedTuple

import bpy

from ..core.scene import find_low, settings
from ..source import api as source_api
from ..uv import api as uv_api


class MapType(NamedTuple):
    id: str
    label: str
    toggle: str         # name of the switch in the settings
    suffix: str         # part of the file name


MAP_TYPES = (MapType('NORMAL', "Normal", 'use_normal', "normal"), MapType('HEIGHT', "Height", 'use_height', "height"),
             MapType('AO', "Ambient occlusion", 'use_ao', "ao"), MapType('COLOR', "Colour", 'use_color', "color"))
LABELS = {m.id: m.label for m in MAP_TYPES}
NO_COLOR = "The source has no material and no colour attribute"


def has_color(source) -> bool:
    """True when there is a colour that can be transferred."""
    return source is not None and (any(slot.material is not None for slot in source.material_slots)
                                   or len(source.data.color_attributes) > 0)


def wanted(context) -> list[MapType]:
    """The maps that a bake would make. Colour is left out when the source has none."""
    props = settings(context).bake
    return [m for m in MAP_TYPES if getattr(props, m.toggle)
            and (m.id != 'COLOR' or has_color(source_api.get_source(context)))]


def output_path(folder: str) -> str:
    """The folder of the settings as an absolute path, or '' when that is not possible."""
    if not folder.strip() or (folder.startswith("//") and not bpy.data.filepath):
        return ''
    path = os.path.normpath(bpy.path.abspath(folder))
    return path if os.path.isabs(path) else ''


def blocker(context) -> str:
    """'' when Bake can start, else the reason why not."""
    if source_api.get_source(context) is None:
        return "Pick a high-res mesh"
    if find_low(context) is None:
        return "Generate a retopology first"
    if not uv_api.uv_layer(context):
        return "The retopo mesh needs UVs"
    if not wanted(context):
        return "Choose at least one map"
    folder = settings(context).bake.output_dir
    if not output_path(folder):
        return "Save the file or choose a folder" if folder.startswith("//") else "Choose a folder for the maps"
    return ''


def sentence(kinds) -> str:
    """Map types as text: "Normal, height and ambient occlusion"."""
    names = [LABELS.get(kind, kind) for kind in kinds]
    names = names[:1] + [name[0].lower() + name[1:] for name in names[1:]]
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""
