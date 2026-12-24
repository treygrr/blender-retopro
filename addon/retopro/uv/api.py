# SPDX-License-Identifier: GPL-3.0-or-later
"""UV state of the retopo for the other packages (ARCHITECTURE section 9.3)."""
from __future__ import annotations

import functools
import hashlib
import json

import bpy
import numpy as np

from ..core import mesh_bridge
from ..core.constants import UV_LAYER_NAME
from ..core.scene import find_low
from . import layout
from .topology import Topology
from .unwrap import automatic_seams, flags

STALE = "Seams changed since the unwrap. Unwrap again to use them"
SEAM_KINDS = ('SEAM', 'LOOP', 'FLOW')


def uv_layer(context) -> str:
    """Name of the UV map to bake with, '' when there is none. Cheap."""
    low = find_low(context)
    if low is None:
        return ''
    layers = low.data.uv_layers
    recorded = low.retopro.uv_layer
    if recorded and layers.get(recorded) is not None:
        return recorded
    # Also when the user made the UVs by hand: that unlocks Next without a further click.
    return next((layer.name for layer in layers if layer.active_render), layers[0].name if len(layers) else '')


def validate(low, layer: str) -> dict:
    """Measure a UV map of `low`, which must be in Object Mode.

    `islands`; `flipped` and `collapsed`: faces that are mirrored or have no area in the map; `overlap_ratio`: share of
    the used texels of a 2048 map that lie in more than one face; `out_of_bounds`: faces outside 0 to 1; `stretch`: 1 is
    none; `ok`: none of these problems."""
    data = low.data.uv_layers.get(layer)
    if data is None:
        raise ValueError(f"'{low.name}' has no UV map named '{layer}'")
    uv = np.empty(len(low.data.loops) * 2, np.float32)
    if len(data.uv) * 2 != uv.size:
        raise ValueError("Leave Edit Mode to check the UV map")
    data.uv.foreach_get('vector', uv)
    if not uv.size or not np.isfinite(uv).all():
        return {'islands': 0, 'flipped': 0, 'collapsed': len(low.data.polygons), 'overlap_ratio': 0.0,
                'out_of_bounds': 0, 'stretch': 0.0, 'ok': False}
    return layout.measure(Topology(low.data, low.matrix_world), uv.reshape(-1, 2).astype(np.float64),
                          find_bad=False).report


def has_user_work(low) -> bool:
    """True when the low-res carries UVs or seams that did not come from Auto Unwrap, or when the artist has edited our
    map. Not for draw."""
    if low is None:
        return False
    me = low.data
    if low.retopro.uv_origin == 'USER' or any(layer.name != UV_LAYER_NAME for layer in me.uv_layers):
        return True
    if (flags(me.edges, 'use_seam') & ~automatic_seams(me)).any():
        return True
    made = _parse(low.retopro.uv_json).get('made_key')
    return bool(made) and low.mode == 'OBJECT' and made != map_key(low, UV_LAYER_NAME)


def uv_data_key(low, layer: str) -> str:
    """Number of corners and a hash of the coordinates of one UV map, without the mesh. Not for draw."""
    me = low.data
    data = me.uv_layers.get(layer)
    if data is None or len(data.uv) != len(me.loops):
        return ''
    uv = np.empty(len(me.loops) * 2, np.float32)
    data.uv.foreach_get('vector', uv)
    return f"{len(me.loops)}:{hashlib.blake2b(uv, digest_size=16).hexdigest()}"


def edited_by_hand(low) -> bool:
    """True when the map RetoProUV may hold work of the artist: Use My UVs has recorded it as theirs, or it is not
    exactly what Auto Unwrap wrote. That includes a mesh with other faces than at the unwrap (a loop cut, a
    dissolved edge): Blender carries hand-made UVs through such edits, and nothing tells them from ours, so the map
    counts as edited. An extra map costs little, lost work a lot. Not for draw."""
    if low is None or low.mode != 'OBJECT' or low.data.uv_layers.get(UV_LAYER_NAME) is None:
        return False
    if low.retopro.uv_origin == 'USER' and low.retopro.uv_layer == UV_LAYER_NAME:
        return True
    # The key of the automatic map stays in the report when Use My UVs records another map (see `store`).
    made = _parse(low.retopro.uv_json).get('uv_key', '')
    return bool(made) and made != uv_data_key(low, UV_LAYER_NAME)


def keep_edited_map(low) -> str:
    """Before Auto Unwrap writes RetoProUV again: copy that map to a new one when the artist has edited it by hand.
    Returns the name of the copy, '' when there was nothing to keep. Raises ValueError when there is no room."""
    if not edited_by_hand(low):
        return ''
    me = low.data
    if len(me.uv_layers) >= 8:
        raise ValueError(f"The UV map {UV_LAYER_NAME} has your own changes, and the retopo already has 8 UV maps, the "
                         "most that Blender allows: there is no room to keep them. Remove a map, then unwrap again")
    uv = np.empty(len(me.loops) * 2, np.float32)
    me.uv_layers[UV_LAYER_NAME].uv.foreach_get('vector', uv)
    name = me.uv_layers.new(name=UV_LAYER_NAME + " edited", do_init=False).name
    me.uv_layers[name].uv.foreach_set('vector', uv)         # looked up again: adding a map moves the others
    return name


def drop_needless_copy(low, name: str) -> None:
    """After an unwrap that failed: remove the copy that `keep_edited_map` made, unless RetoProUV was already changed.
    The active map and the one for rendering stay the same."""
    if not name or uv_data_key(low, name) != uv_data_key(low, UV_LAYER_NAME):
        return
    layers = low.data.uv_layers
    active = layers.active.name
    render = next((layer.name for layer in layers if layer.active_render), '')
    layers.remove(layers[name])
    if active in layers:                                    # looked up again: removing a map moves the others
        layers.active = layers[active]
    if render in layers:
        layers[render].active_render = True


# ------------------------------------------------------------------------------- for this package only

@functools.lru_cache(maxsize=4)
def _parse(text: str) -> dict:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def report(context) -> dict:
    """The stored report of the map that `uv_layer` names, {} when there is none. Cheap; do not change the result."""
    low = find_low(context)
    if low is None:
        return {}
    stored = _parse(low.retopro.uv_json)
    return stored if stored.get('layer') == uv_layer(context) else {}


def map_key(low, layer: str) -> str:
    """Fingerprint of the base mesh with one UV map. Not for draw."""
    return mesh_bridge.fingerprint(bpy.context, low, evaluated=False, uv_layer=layer)


def store(low, layer: str, origin: str, values: dict, **keys: str) -> None:
    """Make `layer` the map to bake with. `keys`: seams_key, made_key and uv_key, for an automatic map.

    Without a new `uv_key` the old one stays: it says what Auto Unwrap wrote into RetoProUV, and `edited_by_hand`
    needs it also after Use My UVs has made another map the current one."""
    old = _parse(low.retopro.uv_json)
    kept = {'uv_key': old['uv_key']} if 'uv_key' in old and low.data.uv_layers.get(UV_LAYER_NAME) is not None else {}
    low.retopro.uv_layer, low.retopro.uv_origin = layer, origin
    low.retopro.uv_json = json.dumps({**values, 'layer': layer, 'checked_key': map_key(low, layer), **kept, **keys})


def refresh_report(context) -> None:
    """Measure the map again when it or the mesh was edited since. For `enter`."""
    low, layer = find_low(context), uv_layer(context)
    if not layer or low.mode != 'OBJECT' or not len(low.data.polygons):
        return
    old, key = report(context), map_key(low, layer)
    if old.get('checked_key') == key:
        return
    kept = {k: old[k] for k in ('seams_key', 'made_key', 'uv_key') if k in old}
    # The origin stays: a map that the user made is found without being recorded.
    low.retopro.uv_json = json.dumps({**validate(low, layer), 'layer': layer, 'checked_key': key, **kept})


def seams_key(context) -> str:
    """Fingerprint of the strokes that an unwrap uses. Not for draw."""
    from ..guides import api as guides_api
    return guides_api.fingerprint(context, SEAM_KINDS)
