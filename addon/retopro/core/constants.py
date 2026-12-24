# SPDX-License-Identifier: GPL-3.0-or-later
"""Names and numbers that several modules share. Standard library only: child Blenders import this file."""
from __future__ import annotations

import functools
import os
import re

# Versions of the interfaces in docs/ENGINE_CONTRACT.md, section 14.
PROTOCOL = 1
SCHEMA = 1

# Object, mesh and file names. Code finds things by pointer or custom property, never by these names.
LOW_SUFFIX = "_retopo"
PREPARED_SUFFIX = "_retopro_fixed"
GUIDES_SUFFIX = "_retopro_guides"
PREVIEW_SUFFIX = "_preview"
MANIFEST_SUFFIX = "_bake.json"
UV_LAYER_NAME = "RetoProUV"
CHECKER_NAME = "RetoPro Checker"
MARKER_BRUSH_NAME = "RetoPro Marker"
PREVIEW_MODIFIER_NAME = "RetoPro Preview Subdivision"
MIRROR_MODIFIER_NAME = "RetoPro Mirror"

# Custom properties.
KEY_GUIDE_TYPE = "retopro_guide_type"       # on guide materials: one of KINDS
KEY_NEXT_ID = "retopro_next_id"             # on the guide object: counter for stroke ids
KEY_PREVIEW = "retopro_preview"             # on the preview material
KEY_SOURCE_KEY = "retopro_source_key"       # on the fixed copy: fingerprint of the source it was made from
KEY_COPY_KEY = "retopro_copy_key"           # on the fixed copy: its own fingerprint

# Named attributes.
ATTR_ID = "retopro_id"                      # CURVE domain of a guide drawing, INT
ATTR_STRENGTH = "retopro_strength"          # CURVE, FLOAT
ATTR_INFLUENCE = "retopro_influence"        # CURVE, FLOAT
ATTR_DENSITY = "retopro_density"            # CURVE, FLOAT
ATTR_AUTO_SEAM = "retopro_auto_seam"        # EDGE domain of the low-res, BOOLEAN
ATTR_GENERATED = "retopro_generated"        # POINT domain of a high-res sent to the bake: generated texture coordinates

# Guide types.
KINDS = ('FLOW', 'LOOP', 'DENSITY', 'SEAM')
KIND_CODES = {'FLOW': 0, 'LOOP': 1, 'DENSITY': 2}      # SEAM never leaves the addon; the contract reserves 3 for it
KIND_LABELS = {'FLOW': "Flow", 'LOOP': "Loop", 'DENSITY': "Density", 'SEAM': "Seam"}
KIND_COLORS = {                                        # RGBA, linear as Blender's colour properties expect
    'FLOW': (0.0, 0.55, 1.0, 1.0),
    'LOOP': (1.0, 0.25, 0.05, 1.0),
    'DENSITY': (0.10, 0.85, 0.30, 0.35),
    'SEAM': (1.0, 0.80, 0.0, 1.0),
}
UNFOLLOWED_COLOR = (1.0, 0.0, 0.8)
GUIDE_KEY_FRAME = -100000                              # one key far before any timeline: guides exist at every frame

# Wizard steps, in order.
STEP_IDS = ('SOURCE', 'GUIDES', 'GENERATE', 'UV', 'BAKE', 'DONE')

# The two engines, by the name that each gives its guides core in --version (docs/ENGINE_CONTRACT.md, section 6.1).
# The Surface Type setting of the Generate step has one item for each, with the same label.
CORES = ('organic', 'hard')
CORE_LABELS = {'organic': "Organic", 'hard': "Hard Surface"}
SURFACE_CORES = {'ORGANIC': 'organic', 'HARD_SURFACE': 'hard'}


def safe_file_name(name: str) -> str:
    """`name` with every character outside [A-Za-z0-9._-] replaced, for files on any system."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) or "_"


@functools.lru_cache(maxsize=1)
def addon_version() -> str:
    """Version from the manifest, the only place where it is written down."""
    import tomllib
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "blender_manifest.toml")
    try:
        with open(path, "rb") as fh:
            return str(tomllib.load(fh).get("version", "0.0.0"))
    except (OSError, ValueError):
        return "0.0.0"
