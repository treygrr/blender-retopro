# SPDX-License-Identifier: GPL-3.0-or-later
"""What other packages may know about the source (ARCHITECTURE section 9.1)."""
from __future__ import annotations

import functools
import json

from ..core import mesh_bridge
from ..core.constants import KEY_COPY_KEY, KEY_SOURCE_KEY
from ..core.scene import alive, settings

KEY_FIX = "retopro_fix"                     # on the fixed copy: what was done, as JSON (see repair.make_copy)
KEY_SHAPE = "retopro_source_shape"          # on the fixed copy: `shape_text` of the source it was made from
_keys: dict[int, str] = {}                  # session_uid of a source -> its fingerprint at the last refresh
_counts: dict[int, tuple[int, int, int]] = {}       # session_uid -> corners and faces without, triangles with modifiers
_shapes: dict[int, tuple] = {}              # session_uid -> `_cheap_shape` at the last refresh
_health: tuple[str, dict | None] = ('', None)       # the parsed health_json, by its text


def get_source(context):
    """The picked high-res object while it is in the scene, else None. The only way to read it."""
    obj = settings(context).source.object
    # Object > Convert keeps the object and this pointer, but everything here reads mesh data from the source.
    return obj if alive(context, obj) and obj.type == 'MESH' else None


def missing_reason(context) -> str:
    """'' while there is a usable source, else why there is none, as the Source screen says it."""
    obj = settings(context).source.object
    if obj is None:
        return "Pick a high-res mesh"
    if get_source(context) is not None:
        return ""
    if alive(context, obj):
        return "The source is no longer a mesh. Pick a high-res mesh"
    try:
        elsewhere = len(obj.users_scene) > 0            # in another scene of this file, for example after New Scene
    except ReferenceError:
        elsewhere = False
    return ("The source is not in this scene. Pick a high-res mesh" if elsewhere
            else "The source was deleted. Pick a high-res mesh")


def fixed_copy(context):
    """The fixed copy of the current source, whether it is in use or not, or None."""
    source, copy = get_source(context), settings(context).source.prepared
    return copy if source is not None and alive(context, copy) and copy.retopro.source == source else None


def get_engine_input(context):
    """The object that is remeshed: the fixed copy when it is up to date, else the source."""
    return settings(context).source.prepared if prepared_state(context) == 'OK' else get_source(context)


def prepared_state(context, *, refresh: bool = False) -> str:
    """'' without a usable fixed copy, 'OK', or 'STALE' when the source has changed since the copy was made."""
    key = source_key(context, refresh=refresh)          # also without a copy: a refresh is a refresh
    copy = fixed_copy(context)
    if copy is None or not settings(context).source.use_prepared:
        return ''
    # Edited since the key was read, or (when no key is known: after undo, or in a file that was just opened) no
    # longer the mesh that the copy was made from: the copy is of another mesh.
    if changed_since_refresh(context) or differs_from(context, copy.get(KEY_SHAPE, '')):
        return 'STALE'
    # An empty key means "not known yet", for example after loading a file. Trust the copy until the next refresh.
    return 'STALE' if key and copy.get(KEY_SOURCE_KEY, '') != key else 'OK'


def source_key(context, *, refresh: bool = False) -> str:
    """Fingerprint of the source at the last refresh, '' before. Refresh only in operators, enter and stale."""
    source = get_source(context)
    if source is None:
        return ''
    if refresh:
        # Forget the old key first: when the mesh cannot be read, the answer is "not known", not the old one.
        _keys.pop(source.session_uid, None)
        _shapes.pop(source.session_uid, None)
        # One read for both: the key and the count are those of the shape that the engine gets (Multires at its
        # highest level), so the count on this screen is the one that Check Mesh reports.
        _keys[source.session_uid], triangles = mesh_bridge.evaluated_shape(context, source)
        _shapes[source.session_uid] = _cheap_shape(source)
        _counts[source.session_uid] = (len(source.data.loops), len(source.data.polygons), triangles)
    return _keys.get(source.session_uid, '')


def _cheap_shape(source) -> tuple:
    """What draw may look at to see that the source is no longer the mesh of the last refresh: the sizes of the base
    mesh and the modifier stack. A change that keeps all of them (moving vertices) shows at the next refresh."""
    me = source.data
    return (len(me.vertices), len(me.loops), len(me.polygons),
            tuple((m.type, m.show_viewport) for m in source.modifiers))


def shape_text(source) -> str:
    """`_cheap_shape` as text, to be stored with what was read from the source."""
    return json.dumps(_cheap_shape(source))


def differs_from(context, stored: str) -> bool:
    """True when the source is visibly not the mesh that `stored` (a `shape_text`) describes. Unlike
    `changed_since_refresh` it needs nothing from this session, so it also works after undo and in a file that was
    just opened, when no key has been read yet. Cheap enough for draw. False when nothing was stored."""
    source = get_source(context)
    return bool(stored) and isinstance(stored, str) and source is not None and stored != shape_text(source)


def changed_since_refresh(context) -> bool:
    """True when the source visibly differs from what the last refresh of the key has read. Cheap enough for draw."""
    source = get_source(context)
    known = _shapes.get(source.session_uid) if source is not None else None
    return known is not None and known != _cheap_shape(source)


def forget_keys() -> None:
    """Drop everything that was read from sources: after undo or redo it may describe a state that is gone."""
    _keys.clear()
    _shapes.clear()
    _counts.clear()


def triangle_count(context) -> int | None:
    """Triangles of the source, cheap enough for draw. Modifiers count since the last refresh of the source key; None
    while only a refresh can tell whether they make any faces."""
    source = get_source(context)
    if source is None:
        return 0
    corners, faces = len(source.data.loops), len(source.data.polygons)
    if not faces and not len(source.modifiers):
        return 0                                        # emptied since the last check
    report = health(context)
    if report is not None:
        return report.get('triangles', 0)
    known = _counts.get(source.session_uid)
    if known is not None and known[:2] == (corners, faces):
        return known[2]
    return corners - 2 * faces if faces else None       # a face with n corners is n - 2 triangles


def input_key(context, *, refresh: bool = False) -> str:
    """Like `source_key`, but it also changes when the engine gets another fixed copy, or none any more."""
    key = source_key(context, refresh=refresh)
    if key and prepared_state(context) == 'OK':
        key = f"{key}+{settings(context).source.prepared.get(KEY_COPY_KEY, '')}"
    return key


def health(context) -> dict | None:
    """The last health report, or None when the mesh was never checked or has changed since."""
    global _health
    props = settings(context).source
    text = props.health_json
    key = source_key(context)
    if (not text or get_source(context) is None or (key and key != props.health_key)
            or changed_since_refresh(context) or differs_from(context, props.health_shape)):
        return None
    if _health[0] != text:
        try:
            report = json.loads(text)
        except ValueError:
            report = None
        _health = (text, report if isinstance(report, dict) else None)
    return _health[1]


def fix_info(context) -> dict:
    """What Fix did to the current fixed copy: see `repair.make_copy`. {} when there is none."""
    copy = fixed_copy(context)
    return dict(_parse_fix(copy.get(KEY_FIX, ''))) if copy is not None else {}


@functools.lru_cache(maxsize=8)
def _parse_fix(text: str) -> dict:
    try:
        info = json.loads(text) if text else {}
    except ValueError:
        info = {}
    return info if isinstance(info, dict) else {}
