# SPDX-License-Identifier: GPL-3.0-or-later
"""The root property groups, the links between source, low-res and guides, and the file handlers."""
from __future__ import annotations

import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, PointerProperty, StringProperty)
from mathutils import Vector

from . import runtime, viewport
from .constants import PREVIEW_MODIFIER_NAME
from .mesh_bridge import in_view_layer

# style -> (display_type, show_in_front, show_wire)
_STYLES = {
    'WIRE': ('WIRE', True, False),
    'SOLID': ('TEXTURED', False, True),
    'PLAIN': ('TEXTURED', False, False),
}


# ------------------------------------------------------------------------------------ property groups

class RETOPRO_PG_link(bpy.types.PropertyGroup):
    """Which objects are the current ones of a source."""
    source: PointerProperty(type=bpy.types.Object)
    low: PointerProperty(type=bpy.types.Object)
    guides: PointerProperty(type=bpy.types.Object)


class RETOPRO_PG_object(bpy.types.PropertyGroup):
    """What RetoPro knows about one object: `obj.retopro`."""
    role: EnumProperty(name="Role", items=(
        ('NONE', "None", "Not made by RetoPro"),
        ('LOW', "Retopo", "A generated low-res mesh"),
        ('PREPARED', "Fixed Copy", "A repaired copy of a source"),
        ('GUIDES', "Guides", "The guide strokes of a source")), default='NONE')
    source: PointerProperty(type=bpy.types.Object, name="Source")
    report_json: StringProperty(name="Generate Report")
    is_partial: BoolProperty(name="Partial Result")
    uv_layer: StringProperty(name="UV Map")
    uv_origin: EnumProperty(name="UV Origin", items=(
        ('NONE', "None", ""), ('AUTO', "Auto Unwrap", ""), ('USER', "User", "")), default='NONE')
    uv_json: StringProperty(name="UV Report")
    bake_json: StringProperty(name="Bake Manifest")


_scene_class = None     # RETOPRO_PG_scene, built in register() because it needs the settings of all packages


def _build_scene_class():
    from ..bake.props import SettingsPG as Bake
    from ..generate.props import SettingsPG as Generate
    from ..guides.props import SettingsPG as Guides
    from ..result.props import SettingsPG as Result
    from ..source.props import SettingsPG as Source
    from ..uv.props import SettingsPG as Uv
    from ..wizard.props import SettingsPG as Wizard
    groups = {'wizard': Wizard, 'source': Source, 'guides': Guides, 'generate': Generate, 'uv': Uv, 'bake': Bake,
              'result': Result}
    annotations = {name: PointerProperty(type=group) for name, group in groups.items()}
    annotations['links'] = CollectionProperty(type=RETOPRO_PG_link)
    # Sources whose links were cleared by Start Over: nothing may be adopted for them by role (see find_low).
    annotations['cleared'] = CollectionProperty(type=RETOPRO_PG_link)
    return type('RETOPRO_PG_scene', (bpy.types.PropertyGroup,),
                {'__annotations__': annotations, '__doc__': "All settings of RetoPro: `scene.retopro`.",
                 '__module__': __name__})


def settings(context):
    """The RETOPRO_PG_scene of the current scene."""
    return context.scene.retopro


# ------------------------------------------------------------------------------------------- objects

def alive(context, obj) -> bool:
    """True when `obj` is in the current scene. A pointer to a deleted object is not None, so None alone proves nothing."""
    if obj is None:
        return False
    scene = context.scene
    try:
        layer = context.view_layer
        if layer is not None and layer.id_data == scene and layer.objects.get(obj.name) == obj:
            return True                 # the usual case: a hash lookup instead of a search
        return any(other == obj for other in scene.objects)
    except ReferenceError:
        return False


def object_by_uid(context, uid: int):
    """The object of the current scene with this `session_uid`, or None."""
    return next((o for o in context.scene.objects if o.session_uid == uid), None)


def _find_link(collection, source):
    return next((item for item in collection if item.source == source), None)


def _drop(collection, unwanted) -> None:
    for i in reversed(range(len(collection))):
        if unwanted(collection[i]):
            collection.remove(i)


def set_link(context, source, *, low=None, guides=None) -> None:
    """Make `low` or `guides` the current object of `source`. None leaves that field as it is.

    A source that Start Over has cleared stays cleared for the field that is not linked here: the first new guide
    stroke must not make a leftover copy of the old retopo the current one, which Regenerate would then overwrite."""
    root = settings(context)
    _drop(root.links, lambda item: item.source != source and not alive(context, item.source))
    _drop(root.cleared, lambda item: not alive(context, item.source))
    item = _find_link(root.links, source)
    if item is None:
        item = root.links.add()
        item.source = source
    if low is not None:
        item.low = low
    if guides is not None:
        item.guides = guides
    if item.low is not None and item.guides is not None:        # both are linked, so nothing is looked up by role
        _drop(root.cleared, lambda entry: entry.source == source)


def clear_links(context, source) -> None:
    """Forget the low-res and guides of `source`. Copies that are left in the scene are not adopted later."""
    root = settings(context)
    _drop(root.links, lambda item: item.source == source)
    if source is not None and _find_link(root.cleared, source) is None:
        root.cleared.add().source = source


# What an object of a role must be. Object > Convert keeps the object, its role and our link to it, but every user of
# find_low reads mesh data from it, and every user of find_guides Grease Pencil layers.
_TYPES = {'LOW': 'MESH', 'GUIDES': 'GREASEPENCIL'}


def _find(context, source, field: str, role: str):
    if source is None:
        from ..source import api as source_api
        source = source_api.get_source(context)
        if source is None:
            return None
    kind = _TYPES.get(role)
    root = settings(context)
    item = _find_link(root.links, source)
    linked = getattr(item, field) if item is not None else None
    if linked is not None:
        # A deleted object is not replaced by a copy that is still there: Regenerate would overwrite a backup.
        # A converted one counts as deleted.
        return linked if alive(context, linked) and kind in (None, linked.type) else None
    if _find_link(root.cleared, source) is not None:
        return None
    matches = [o for o in context.scene.objects
               if o.retopro.role == role and o.retopro.source == source and kind in (None, o.type)]
    return matches[0] if len(matches) == 1 else None


def find_low(context, source=None):
    """The current low-res of `source` (by default of the picked source), or None. It is always a mesh object."""
    return _find(context, source, 'low', 'LOW')


def find_guides(context, source=None):
    """The current guide object of `source` (by default of the picked source), or None. Always a Grease Pencil object."""
    return _find(context, source, 'guides', 'GUIDES')


def remove_preview_modifier(low) -> None:
    """Remove the subdivision of the result preview. No error when there is none."""
    modifier = low.modifiers.get(PREVIEW_MODIFIER_NAME) if low is not None else None
    if modifier is not None:
        low.modifiers.remove(modifier)


def link_beside(context, obj, source) -> None:
    """Put `obj` into the first collection of `source` that belongs to this scene, else into the scene collection.

    When that collection is excluded from the view layer (the source is then in a second one), `obj` is linked to the
    scene collection as well: outside the view layer it could be neither shown nor evaluated."""
    root = context.scene.collection
    usable = {root, *root.children_recursive}
    # Blender refuses to add an object to a linked collection, and to a library override of one: a character that is
    # linked and overridden lies in such a collection, while its own data can be used like any other.
    target = next((c for c in source.users_collection
                   if c in usable and c.library is None and c.override_library is None), root)
    if not _holds(target, obj):
        try:
            target.objects.link(obj)
        except RuntimeError:                # a collection that may not be changed for a reason we do not know of
            if target == root:
                raise
            target = root
            if not _holds(root, obj):
                root.objects.link(obj)
    if target != root and not in_view_layer(context, obj) and not _holds(root, obj):
        root.objects.link(obj)


def _holds(collection, obj) -> bool:
    """True when `obj` is directly in `collection`. By identity: two objects of different files can share a name."""
    found = collection.objects.get(obj.name)
    return found == obj or (found is not None and any(other == obj for other in collection.objects))


# --------------------------------------------------------------------------------------------- stage

def set_stage(context, *, source: bool, low: bool, guides: bool, low_style: str = 'WIRE') -> None:
    """Show or hide the three objects of the current source and style the low-res."""
    from ..source import api as source_api
    current = source_api.get_source(context)
    if current is None:
        return
    low_object = find_low(context, current)
    for obj, show in ((current, source), (low_object, low), (find_guides(context, current), guides)):
        if in_view_layer(context, obj):
            obj.hide_set(not show, view_layer=context.view_layer)
    if low:
        style_low(low_object, low_style)


def style_low(low, style: str) -> None:
    """Apply a display style: 'WIRE', 'SOLID', 'PLAIN' or 'HIDDEN'. Skips an object that is not in the view layer."""
    if style != 'HIDDEN' and style not in _STYLES:
        raise ValueError(f"Unknown style '{style}'")
    if not in_view_layer(bpy.context, low):
        return
    low.hide_set(style == 'HIDDEN')
    if style != 'HIDDEN':
        low.display_type, low.show_in_front, low.show_wire = _STYLES[style]
        low.show_all_edges = style != 'PLAIN'       # else Blender leaves out the edges of flat areas


# ------------------------------------------------------------------------------------------ geometry

def world_diagonal(obj) -> float:
    """Diagonal of the evaluated bounding box in world units. Turning the object does not change it."""
    corners = [Vector(c) for c in obj.bound_box]
    size = Vector([max(c[i] for c in corners) - min(c[i] for c in corners) for i in range(3)])
    return (obj.matrix_world.to_3x3() @ size).length


def symmetry_plane(source) -> tuple[float, float, float, float]:
    """The source's local X = 0 plane as (nx, ny, nz, d) in world space, with the normal towards local +X."""
    axes = source.matrix_world.to_3x3().col
    if min(axis.length for axis in axes) == 0.0:
        raise ValueError(f"'{source.name}' has a scale of zero on one axis")
    x, y, z = (axis.normalized() for axis in axes)
    if max(abs(x.dot(y)), abs(x.dot(z))) > 1e-4:
        raise ValueError(f"'{source.name}' is sheared by its parent, so it cannot be mirrored. Apply its transform "
                         "or turn symmetry off")
    return x.x, x.y, x.z, x.dot(source.matrix_world.translation)


MOVED = "The source or the retopo was moved, turned or scaled on its own"


# The three axes and the four diagonals: the extent of the low-res along them tells a turned one from one that was not.
_DIRECTIONS = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1], [1, 1, -1], [1, -1, 1], [-1, 1, 1]], np.float64)


SAMPLES = 64            # vertices of the low-res whose positions a placement records


def _rounded(values) -> list[float]:
    return [float(f"{v:.7g}") for v in np.asarray(values, np.float64).ravel()]


def _in_source_space(source, low) -> tuple[np.ndarray, np.ndarray]:
    """The matrix of the low-res in the source's space, and all its vertices there, (n, 3)."""
    relative = source.matrix_world.inverted_safe() @ low.matrix_world
    me = low.data
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get('co', co)
    m = np.array(relative, np.float64)
    return m, co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]


def placement(source, low) -> dict:
    """Where the low-res lies on the source, all in the source's space: `matrix`, its matrix (16 numbers by rows);
    `box`, the smallest and the largest extent of its vertices along seven directions; `count`, the number of its
    vertices, and `points`, the positions of up to 64 of them, evenly spread over the indices. Moving, turning or
    scaling both objects together changes none of them. Reads all vertices of the low-res: not for draw."""
    m, points = _in_source_space(source, low)
    along = points @ _DIRECTIONS.T
    if len(along):
        box = np.concatenate([along.min(0), along.max(0)])
        chosen = points[np.unique(np.linspace(0, len(points) - 1, min(len(points), SAMPLES)).round().astype(np.int64))]
    else:
        box, chosen = np.zeros(2 * len(_DIRECTIONS)), points
    return {'matrix': _rounded(m), 'box': _rounded(box), 'count': len(points), 'points': _rounded(chosen)}


def has_moved(stored, source, low) -> bool:
    """`moved` for the low-res as it lies now. Reads all its vertices: not for draw."""
    return moved(stored, placement(source, low), _in_source_space(source, low)[1])


def moved(stored, now, vertices=None) -> bool:
    """True when the low-res no longer lies on the source as `stored` (a `placement`) says. False when `stored` is not
    known, as for a result of an older version. `vertices`: all vertices of the low-res as it is now, in the source's
    space, when the caller has the object (see `has_moved`).

    Applying the transform of the low-res changes its matrix but leaves every vertex where it was, and editing the
    low-res by hand moves some vertices but not its matrix: neither is a move, and both together are none either. So
    the recorded vertices decide: a move, a turn or a mirror shifts nearly all of them, whatever the outline is (a
    crate turned by a quarter has the outline it had), and an edit shifts few. When the low-res has other vertices
    than then (a loop cut), each recorded one is compared with the nearest vertex of now. Without `vertices`, or for
    a placement of an older version, the outline is all there is to compare."""
    try:
        a, b = np.array(stored['matrix'], np.float64).reshape(4, 4), np.array(now['matrix'], np.float64).reshape(4, 4)
        box_a, box_b = np.array(stored['box'], np.float64).ravel(), np.array(now['box'], np.float64).ravel()
        if box_a.shape != box_b.shape or len(box_a) < 6:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    half = len(box_a) // 2
    size = max(float(np.linalg.norm((box_a[half:] - box_a[:half])[:3])), 1e-30)
    turn = max(float(np.abs(a[:3, :3]).max()), 1e-30)
    if np.abs(a[:3, :3] - b[:3, :3]).max() <= 1e-4 * turn and np.abs(a[:3, 3] - b[:3, 3]).max() <= 1e-4 * size:
        return False
    try:
        then, here = (np.array(p.get('points') or (), np.float64).reshape(-1, 3) for p in (stored, now))
        same_vertices = len(then) > 0 and then.shape == here.shape and stored.get('count') == now.get('count')
    except (TypeError, ValueError):
        then, same_vertices = np.zeros((0, 3)), False
    if same_vertices:
        return bool(np.median(np.linalg.norm(then - here, axis=1)) > 2e-3 * size)
    if np.abs(box_a - box_b).max() <= 2e-3 * size:
        return False
    if len(then) and vertices is not None and len(vertices):
        # Other vertices and another outline: an edit that added or removed some, with the transform applied as
        # well, or a real move. Most vertices of then still have one of now in their place unless it was a move.
        nearest = [float(np.sqrt(((vertices - point) ** 2).sum(1).min())) for point in then]
        return bool(np.median(nearest) > 2e-3 * size)
    return True


# ------------------------------------------------------------------------------------------ handlers

@persistent
def _on_load_pre(*_args) -> None:
    """Nothing is stopped here: Blender calls this before it knows whether the file can be opened, and after a failed
    File > Open (a moved file, a drive that is not mounted) the scene and its running job are still there. A file
    that does open ends the job in `_on_load_post`."""


@persistent
def _on_load_post(*_args) -> None:
    runtime.reset()                         # kills a job that is still running and removes its directory
    viewport.forget()


def after_undo(context) -> None:
    """Bring the session state in line with the scene that undo or redo has put back.

    Notices, the keys read from the source and the shading of the viewports are not part of Blender's undo: without
    this they would describe the state that was undone, until the next navigation."""
    from ..source import api as source_api
    from . import steps
    source_api.forget_keys()
    runtime.stale = {}
    runtime.stale_scene = 0
    if runtime.active is not None or context.scene is None:
        return                              # a running job must not be disturbed by reading meshes
    try:
        if context.mode == 'OBJECT':
            steps.refresh_stale(context)
        # `enter` of the UV and Done steps changes the shading, and `leave` did not run for a step that undo left.
        if settings(context).wizard.step not in ('UV', 'DONE'):
            viewport.restore_shading(context)
    except Exception as ex:                 # a handler must never break undo
        print(f"RetoPro: could not refresh after undo: {ex!r}")
    runtime.tag_redraw()


def _after_undo_timer() -> None:
    after_undo(bpy.context)


@persistent
def _on_undo(*_args) -> None:
    if bpy.app.background:
        after_undo(bpy.context)
    elif not bpy.app.timers.is_registered(_after_undo_timer):
        # Not inside the handler: reading a large source takes a moment, and several undo steps may follow at once.
        bpy.app.timers.register(_after_undo_timer, first_interval=0.05)


_HANDLERS = ((bpy.app.handlers.load_pre, _on_load_pre), (bpy.app.handlers.load_post, _on_load_post),
             (bpy.app.handlers.undo_post, _on_undo), (bpy.app.handlers.redo_post, _on_undo))


def register() -> None:
    global _scene_class
    _scene_class = _build_scene_class()
    for cls in (RETOPRO_PG_link, RETOPRO_PG_object, _scene_class):
        bpy.utils.register_class(cls)
    bpy.types.Scene.retopro = PointerProperty(type=_scene_class)
    bpy.types.Object.retopro = PointerProperty(type=RETOPRO_PG_object)
    for handlers, function in _HANDLERS:
        handlers.append(function)


def unregister() -> None:
    global _scene_class
    runtime.reset()
    if bpy.app.timers.is_registered(_after_undo_timer):
        bpy.app.timers.unregister(_after_undo_timer)
    for handlers, function in _HANDLERS:
        if function in handlers:
            handlers.remove(function)
    del bpy.types.Object.retopro
    del bpy.types.Scene.retopro
    for cls in (_scene_class, RETOPRO_PG_object, RETOPRO_PG_link):
        bpy.utils.unregister_class(cls)
    _scene_class = None
