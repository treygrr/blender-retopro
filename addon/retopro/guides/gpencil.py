# SPDX-License-Identifier: GPL-3.0-or-later
"""All access to Blender's Grease Pencil: the guide object, values per stroke, the marker brush and draw mode.

Facts about this API that were found by running it are in docs/research/strokes-api.md.
"""
from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass

import bpy
import numpy as np
from mathutils import Vector

from ..core import runtime
from ..core.constants import (ATTR_DENSITY, ATTR_ID, ATTR_INFLUENCE, ATTR_STRENGTH, GUIDE_KEY_FRAME, GUIDES_SUFFIX,
                              KEY_GUIDE_TYPE, KEY_NEXT_ID, KIND_COLORS, KIND_LABELS, KINDS, MARKER_BRUSH_NAME,
                              MIRROR_MODIFIER_NAME, UNFOLLOWED_COLOR)
from ..core.job import JobError
from ..core.mesh_bridge import in_view_layer
from ..core.scene import find_guides, link_beside, set_link, settings, world_diagonal

DRAW_MODE = 'PAINT_GREASE_PENCIL'
LINE_WIDTH = 0.012                      # width of a line as a share of the diagonal
SURFACE_OFFSET = 0.001                  # keeps the lines just above the surface
MIN_BRUSH = 0.001                       # Blender's lower limit for Brush.unprojected_size

_KEY_ADHERENCE = "retopro_adherence"     # on the materials of tinted strokes
_STOCK_BRUSHES = "brushes/essentials_brushes-gp_draw.blend/Brush/"
_DRAW_TOOL, _ERASE_TOOL = "builtin.brush", "builtin_brush.Erase"

# Tool settings while drawing, by their path below context.tool_settings.
_DRAW_SETTINGS = {
    'gpencil_stroke_placement_view3d': 'SURFACE',
    'use_gpencil_project_only_selected': True,          # else strokes land on whatever is in front
    'gpencil_stroke_snap_mode': 'NONE',
    'use_gpencil_automerge_strokes': False,             # joins by distance on the screen; `extract` does it better
    'use_gpencil_draw_onback': False,
    'use_keyframe_insert_auto': False,                  # else a new key appears after a frame change
    'gpencil_paint.color_mode': 'MATERIAL',
    'gpencil_sculpt.lock_axis': 'VIEW',
    'gpencil_sculpt.guide.use_guide': False,
}
_OFFSET = 'gpencil_surface_offset'


# ----------------------------------------------------------------------------------- the guide object

def _ensure_material(kind: str, adherence: str = ''):
    """The material of a kind. `adherence` 'partly' or 'not_followed' gives its variant for tinted strokes, which counts
    as the same kind. Point colours would be simpler, but the viewport's Solid mode does not show them by default."""
    found = next((m for m in bpy.data.materials if m.get(KEY_GUIDE_TYPE) == kind and m.library is None
                  and m.get(_KEY_ADHERENCE, '') == adherence), None)
    if found is None:
        label = {'': "", 'partly': " Partly Followed", 'not_followed': " Not Followed"}[adherence]
        found = bpy.data.materials.new(f"RetoPro {KIND_LABELS[kind]}{label}")
        found[KEY_GUIDE_TYPE] = kind
        if adherence:
            found[_KEY_ADHERENCE] = adherence
    if found.grease_pencil is None:
        bpy.data.materials.create_gpencil_data(found)
        share = {'': 0.0, 'partly': 0.5, 'not_followed': 1.0}[adherence]
        *color, alpha = KIND_COLORS[kind]
        found.grease_pencil.color = (*((1.0 - share) * c + share * u for c, u in zip(color, UNFOLLOWED_COLOR)), alpha)
    return found


def ensure_object(context, source):
    """The guide object of `source`, complete with layers and materials."""
    ob = find_guides(context, source)
    if ob is None:
        data = bpy.data.grease_pencils.new(source.name + GUIDES_SUFFIX)
        ob = bpy.data.objects.new(data.name, data)
        try:
            link_beside(context, ob, source)
        except Exception:                               # never leave an object that is in no scene
            bpy.data.objects.remove(ob)
            bpy.data.grease_pencils.remove(data)
            raise
        ob.parent = source                              # identity local transform: the strokes follow the source
        ob.hide_render = True
        ob.retopro.role = 'GUIDES'
        ob.retopro.source = source
        set_link(context, source, guides=ob)
    data = ob.data
    for kind in KINDS:
        material = _ensure_material(kind)
        if material not in data.materials[:]:
            data.materials.append(material)
        layer = data.layers.get(KIND_LABELS[kind]) or data.layers.new(KIND_LABELS[kind], set_active=False)
        layer.use_lights = False
        if not len(layer.frames):
            layer.frames.new(GUIDE_KEY_FRAME)
    if ob.modifiers.get(MIRROR_MODIFIER_NAME) is None:
        mirror = ob.modifiers.new(MIRROR_MODIFIER_NAME, 'GREASE_PENCIL_MIRROR')      # for display only
        mirror.object = source
        mirror.use_axis_x = True
    sync_display(context, ob)
    return ob


def sync_display(context, ob) -> None:
    """Bring the mirror display and the visibility of the layers in line with the settings."""
    props = settings(context).guides
    mirror = ob.modifiers.get(MIRROR_MODIFIER_NAME)
    if mirror is not None and mirror.show_viewport != props.mirror_x:
        mirror.show_viewport = props.mirror_x
    for kind in KINDS:
        layer = ob.data.layers.get(KIND_LABELS[kind])
        hide = not getattr(props, f"show_{kind.lower()}")
        if layer is not None and layer.hide != hide:
            layer.hide = hide


def _drawings(ob):
    """(layer, drawing) of every layer at the current frame."""
    for layer in ob.data.layers:
        frame = layer.current_frame() or (layer.frames[0] if len(layer.frames) else None)
        if frame is not None:
            yield layer, frame.drawing


# ----------------------------------------------------------------------------------- values per stroke

def _read(drawing, name: str, dtype, default=0) -> np.ndarray:
    """An attribute with one value per stroke. Blender leaves attributes out while nobody has set them."""
    count = len(drawing.strokes)
    layer = drawing.attributes.get(name)
    values = np.full(count, default, dtype)
    if count and layer is not None and layer.domain == 'CURVE' and len(layer.data) == count:
        layer.data.foreach_get('value', values)
    return values


def _write(drawing, name: str, data_type: str, values: np.ndarray) -> None:
    layer = drawing.attributes.get(name)
    if layer is not None and (layer.domain != 'CURVE' or layer.data_type != data_type):
        drawing.attributes.remove(layer)
        layer = None
    if layer is None:
        layer = drawing.attributes.new(name, data_type, 'CURVE')
    layer.data.foreach_set('value', values)


def _kinds(ob, drawing) -> list[str | None]:
    """The kind of every stroke. The material decides, because it is what the artist sees."""
    known = [m.get(KEY_GUIDE_TYPE) if m is not None else None for m in ob.data.materials]
    return [known[i] if 0 <= i < len(known) and known[i] in KINDS else None
            for i in _read(drawing, 'material_index', np.int32).tolist()]


def count_strokes(ob) -> dict[str, int]:
    """Number of strokes per kind. Cheap enough for draw."""
    result = dict.fromkeys(KINDS, 0)
    known = [m.get(KEY_GUIDE_TYPE) if m is not None else None for m in ob.data.materials]
    for _layer, drawing in _drawings(ob):
        index = _read(drawing, 'material_index', np.int32)
        for i, number in enumerate(np.bincount(index[index >= 0], minlength=1).tolist()):
            if number and i < len(known) and known[i] in result:
                result[known[i]] += number
    return result


def ids(ob) -> set[int]:
    """Ids of all stamped strokes."""
    found: set[int] = set()
    for _layer, drawing in _drawings(ob):
        found.update(_read(drawing, ATTR_ID, np.int32).tolist())
    found.discard(0)                                    # 0 = not stamped yet
    return found


def _free_id(ob) -> int:
    return max(int(ob.get(KEY_NEXT_ID, 1)), max(ids(ob), default=0) + 1, 1)


def stamp(ob, strength: float, influence: float, density: float) -> None:
    """Give every new stroke an id and these values. A repeated id, of a cut or copied stroke, keeps its values and
    becomes a new id. Writes nothing when there is nothing to do."""
    free, seen = None, set()
    for _layer, drawing in _drawings(ob):
        numbers = _read(drawing, ATTR_ID, np.int32)
        new = numbers == 0
        renumber = []
        for i, number in enumerate(numbers.tolist()):
            if number == 0 or number in seen:
                renumber.append(i)
            seen.add(number)
        if not renumber:
            continue
        if free is None:
            free = _free_id(ob)
        numbers[renumber] = np.arange(free, free + len(renumber))
        seen.update(numbers[renumber].tolist())
        free += len(renumber)
        _write(drawing, ATTR_ID, 'INT', numbers)
        if new.any():
            pulls = np.array([kind in ('FLOW', 'LOOP') for kind in _kinds(ob, drawing)])
            for name, value in ((ATTR_STRENGTH, np.where(pulls, strength, 1.0)), (ATTR_INFLUENCE, influence),
                                (ATTR_DENSITY, density)):
                values = _read(drawing, name, np.float32)
                values[new] = value[new] if isinstance(value, np.ndarray) else value
                _write(drawing, name, 'FLOAT', values)
    if free is not None:
        ob[KEY_NEXT_ID] = free


def stamp_with_settings(context, ob) -> None:
    """Stamp with the values that were in force while the new strokes were drawn."""
    props = settings(context).guides
    stamp(ob, props.shadow_strength, props.shadow_influence, props.shadow_density)


def scale_of(matrix) -> float:
    """The one factor by which Blender scales the thickness of strokes."""
    return (matrix.to_3x3() @ Vector((1.0, 1.0, 1.0)).normalized()).length


@dataclass
class Drawn:
    """One stroke as it is stored, with its points in world space."""
    id: int
    kind: str
    cyclic: bool
    strength: float
    influence: float
    density: float
    radius: float                       # mean, world units
    points: np.ndarray                  # (n, 3) float64


def read_strokes(ob, kinds, *, world: bool = True) -> list[Drawn]:
    """All strokes of these kinds, in the order in which they are stored. `world=False` leaves them in local space."""
    result = []
    for layer, drawing in _drawings(ob):
        count = len(drawing.strokes)
        if not count:
            continue
        offsets = np.zeros(count + 1, np.int32)
        drawing.curve_offsets.foreach_get('value', offsets)
        points = np.zeros(3 * int(offsets[-1]), np.float32)
        drawing.attributes['position'].data.foreach_get('vector', points)
        points = points.reshape(-1, 3).astype(np.float64)
        radii = np.full(len(points), 0.01, np.float32)
        layer_radii = drawing.attributes.get('radius')
        if layer_radii is not None:
            layer_radii.data.foreach_get('value', radii)
        size = 1.0
        if world:
            matrix = ob.matrix_world @ layer.matrix_local
            m = np.array(matrix)
            points = points @ m[:3, :3].T + m[:3, 3]
            size = scale_of(matrix)
        numbers, cyclic = _read(drawing, ATTR_ID, np.int32), _read(drawing, 'cyclic', bool, False)
        strength, influence, density = (_read(drawing, name, np.float32) for name in (
            ATTR_STRENGTH, ATTR_INFLUENCE, ATTR_DENSITY))
        for i, kind in enumerate(_kinds(ob, drawing)):
            first, last = int(offsets[i]), int(offsets[i + 1])
            if kind in kinds and last > first:
                result.append(Drawn(int(numbers[i]), kind, bool(cyclic[i]), float(strength[i]), float(influence[i]),
                                    float(density[i]), size * float(radii[first:last].mean(dtype=np.float64)),
                                    points[first:last]))
    return result


def add(ob, kind: str, points_world: np.ndarray, *, closed: bool, radius_world: float, strength: float,
        influence: float, density: float) -> int:
    """Append one stroke like one that the marker has drawn, and return its id."""
    layer = ob.data.layers[KIND_LABELS[kind]]
    drawing = next(d for other, d in _drawings(ob) if other == layer)
    matrix = ob.matrix_world @ layer.matrix_local
    m = np.array(matrix.inverted())
    points = np.asarray(points_world, np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    number = _free_id(ob)
    index = len(drawing.strokes)
    drawing.add_strokes([len(points)])
    stroke = drawing.strokes[index]
    stroke.cyclic = closed
    stroke.material_index = ob.data.materials.find(_ensure_material(kind).name)
    radius = radius_world / scale_of(matrix)
    for point, position in zip(stroke.points, points.tolist()):
        point.position, point.radius, point.opacity = position, radius, 1.0
    for name, data_type, dtype, value in ((ATTR_ID, 'INT', np.int32, number),
                                          (ATTR_STRENGTH, 'FLOAT', np.float32, strength),
                                          (ATTR_INFLUENCE, 'FLOAT', np.float32, influence),
                                          (ATTR_DENSITY, 'FLOAT', np.float32, density)):
        values = _read(drawing, name, dtype)
        values[index] = value
        _write(drawing, name, data_type, values)
    ob[KEY_NEXT_ID] = number + 1
    drawing.tag_positions_changed()
    return number


def remove_strokes(ob, kind: str) -> int:
    """Delete all strokes of a kind, or 'ALL'. Returns how many there were."""
    removed = 0
    for _layer, drawing in _drawings(ob):
        indices = [i for i, k in enumerate(_kinds(ob, drawing)) if kind in ('ALL', k)]
        if indices:
            drawing.remove_strokes(indices=indices)
            removed += len(indices)
    return removed


def tint(ob, strong: set[int], weak: set[int]) -> None:
    """Colour these strokes magenta, the weak ones half, and give all others their usual colour back."""
    for _layer, drawing in _drawings(ob):
        kinds, index = _kinds(ob, drawing), _read(drawing, 'material_index', np.int32)
        numbers = _read(drawing, ATTR_ID, np.int32).tolist()
        wanted = index.copy()
        for i, (number, kind) in enumerate(zip(numbers, kinds)):
            if kind is None:
                continue
            material = _ensure_material(kind, 'not_followed' if number in strong else 'partly' if number in weak else '')
            if material not in ob.data.materials[:]:
                ob.data.materials.append(material)
            wanted[i] = ob.data.materials[:].index(material)
        if (wanted != index).any():
            _write(drawing, 'material_index', 'INT', wanted)
            drawing.tag_positions_changed()
    ob.data.update_tag()


# ----------------------------------------------------------------------------------- brush and marker

def local_diagonal(source) -> float:
    """Diagonal of the bounding box in the source's own units, which are also those of the guide object."""
    corners = np.array([tuple(corner) for corner in source.bound_box])
    return float(np.linalg.norm(corners.max(0) - corners.min(0)))


def _marker():
    brush = bpy.data.brushes.get(MARKER_BRUSH_NAME)
    return brush if brush is not None and brush.library is None and brush.gpencil_settings is not None else None


def _stock_brush(name: str) -> bool:
    try:
        return 'FINISHED' in bpy.ops.brush.asset_activate(
            asset_library_type='ESSENTIALS', relative_asset_identifier=_STOCK_BRUSHES + name)
    except RuntimeError:                                # renamed in another Blender version
        return False


def _ensure_marker(context):
    """Our brush. Needs draw mode, because a stock brush can only be reached by activating it."""
    brush = _marker()
    if brush is None:
        # A brush from brushes.new() has empty settings and draws invisible strokes, so a stock one is copied.
        if not _stock_brush("Marker Bold"):
            _stock_brush("Pencil")
        stock = context.tool_settings.gpencil_paint.brush
        if stock is None or stock.gpencil_brush_type != 'DRAW':
            raise JobError("Blender's marker brush was not found")
        brush = stock.copy()
        brush.name = MARKER_BRUSH_NAME
        brush.asset_mark()                              # only a brush that is an asset can be activated
    brush.gpencil_brush_type = 'DRAW'
    brush.strength = 1.0
    brush.use_locked_size = 'SCENE'
    brush.use_unified_size = brush.use_unified_strength = False
    brush.use_pressure_size = brush.use_pressure_strength = False       # a light hand would weaken guides unseen
    values = brush.gpencil_settings
    values.stroke_type = 'STROKE'
    values.hardness = values.pen_strength = 1.0
    values.use_material_pin = values.pin_draw_mode = False
    values.simplify_factor = 0.0                        # keep all points
    values.active_smooth_factor = 0.35
    for name in ('use_settings_postprocess', 'use_settings_random', 'use_settings_outline', 'use_settings_stabilizer',
                 'use_trim', 'use_cyclic_stroke'):
        setattr(values, name, False)
    return brush


def _size_marker(context, source) -> None:
    """Width of the marker. `unprojected_size` is a diameter in the units of the guide object."""
    brush = _marker()
    if brush is not None:
        props = settings(context).guides
        share = 2.0 * props.density_radius if props.active_kind == 'DENSITY' else LINE_WIDTH
        brush.unprojected_size = max(share * local_diagonal(source), MIN_BRUSH)


def _activate_marker(context) -> None:
    """Make our brush the current one, also after the eraser."""
    if context.tool_settings.gpencil_paint.brush == _ensure_marker(context) and _tool_id(context) == _DRAW_TOOL:
        return
    bpy.ops.wm.tool_set_by_id(name=_DRAW_TOOL)
    bpy.ops.brush.asset_activate(asset_library_type='LOCAL', relative_asset_identifier=f"Brush/{MARKER_BRUSH_NAME}")
    if context.tool_settings.gpencil_paint.brush != _marker():
        raise JobError("The marker brush could not be activated")


def _remove_marker() -> None:
    brush = _marker()
    if brush is not None:
        bpy.data.brushes.remove(brush)


def erasing(context) -> bool:
    """True while the eraser is the current brush in draw mode. Cheap."""
    if context.mode != DRAW_MODE:
        return False
    brush = context.tool_settings.gpencil_paint.brush
    return brush is not None and brush.gpencil_brush_type == 'ERASE'


def select_kind(context, ob, kind: str) -> None:
    """New strokes go to this layer with this material."""
    ob.data.layers.active = ob.data.layers[KIND_LABELS[kind]]
    ob.active_material_index = ob.data.materials.find(_ensure_material(kind).name)


def in_draw_mode(context, ob) -> bool:
    """True when `ob` is the active object and in draw mode."""
    return ob is not None and context.mode == DRAW_MODE and context.view_layer.objects.active == ob


def ready(context, ob) -> bool:
    """True when strokes drawn now would lie on the surface. False after undoing Finish, for example: that brings draw
    mode back, but not the tool settings. Cheap."""
    tools = context.tool_settings
    brush = tools.gpencil_paint.brush
    return (in_draw_mode(context, ob) and tools.gpencil_stroke_placement_view3d == 'SURFACE'
            and tools.use_gpencil_project_only_selected
            and brush is not None and (brush == _marker() or brush.gpencil_brush_type == 'ERASE'))


# ----------------------------------------------------------------------------------- draw mode

@contextlib.contextmanager
def _view3d(context):
    """Context in the main region of a 3D viewport: the current one, else any. Yields the space, or None."""
    area, window = context.area, context.window
    if area is None or area.type != 'VIEW_3D':
        found = next(((w, a) for w in context.window_manager.windows for a in w.screen.areas
                      if a.type == 'VIEW_3D' and w.scene == context.scene), None)
        if found is None:
            yield None
            return
        window, area = found
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with context.temp_override(window=window, area=area, region=region):
        yield area.spaces.active


def has_view3d(context) -> bool:
    """True when there is a viewport to draw in."""
    return any(a.type == 'VIEW_3D' for w in context.window_manager.windows for a in w.screen.areas)


def _owner(context, path: str):
    """The struct below tool_settings that holds a setting, and the name of the setting."""
    *parents, name = path.split('.')
    owner = context.tool_settings
    for parent in parents:
        owner = getattr(owner, parent)
    return owner, name


def _get(context, path: str):
    owner, name = _owner(context, path)
    return getattr(owner, name)


def _set(context, path: str, value) -> None:
    owner, name = _owner(context, path)
    setattr(owner, name, value)


def _tool_id(context) -> str:
    tool = context.workspace.tools.from_space_view3d_mode(DRAW_MODE, create=False)
    return tool.idname if tool is not None else ''


def _brush_reference(context) -> list[str]:
    reference = context.tool_settings.gpencil_paint.brush_asset_reference
    if reference is None:
        return []
    return [reference.asset_library_type, reference.asset_library_identifier, reference.relative_asset_identifier]


def live_record(context) -> dict | None:
    """The record of this session, unless it belongs to another scene: tool settings are kept per scene."""
    record = runtime.drawing
    return record if record and record.get('scene', context.scene.name) == context.scene.name else None


def record_of(context) -> dict | None:
    """What must be restored in this scene, or None. Two copies exist, because each can get lost: the one in `runtime`
    when a file is saved and opened again, the one in the scene by undoing past the start of drawing."""
    record = live_record(context)
    if record:
        return record
    text = settings(context).guides.session_json
    if not text:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        record = None
    return record if isinstance(record, dict) else {}


def session_object(context):
    """The guide object that is being drawn on. Not always that of the current source: that one may have been deleted or
    changed meanwhile."""
    ob = context.view_layer.objects.get((record_of(context) or {}).get('guides', ''))
    return ob if ob is not None and ob.retopro.role == 'GUIDES' else find_guides(context)


def _store_record(context, record: dict) -> None:
    runtime.drawing = record
    settings(context).guides.session_json = json.dumps(record)


def _clear_record(context) -> None:
    if live_record(context):
        runtime.drawing = None
    if settings(context).guides.session_json:
        settings(context).guides.session_json = ""


def _show(space, obj) -> None:
    """Make an object visible, so that it can be selected and drawn on."""
    if obj.hide_viewport:
        obj.hide_viewport = False
    if obj.hide_get():
        obj.hide_set(False)
    if space is not None and space.local_view is not None and not obj.local_view_get(space):
        obj.local_view_set(space, True)


def begin(context, source, ob, *, erase: bool = False) -> None:
    """Enter draw mode with our marker, or with the eraser. Also repairs a session that was interrupted."""
    for obj in (source, ob):
        if not in_view_layer(context, obj):
            raise JobError(f"'{obj.name}' is not in the current view layer")
    layer = context.view_layer
    with _view3d(context) as space:
        if space is None:
            raise JobError("Open a 3D viewport to draw guides")
        record = record_of(context)
        if not record:
            active = layer.objects.active
            record = {'scene': context.scene.name, 'active': active.name if active is not None else '',
                      'mode': active.mode if active is not None and active != ob else 'OBJECT',
                      'selected': [o.name for o in context.selected_objects],
                      'settings': {path: _get(context, path) for path in (*_DRAW_SETTINGS, _OFFSET)}}
        record['guides'] = ob.name                      # also when the source was changed during a session
        _store_record(context, record)
        try:
            if not in_draw_mode(context, ob):
                if context.mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                for obj in (source, ob):
                    _show(space, obj)
                for other in context.selected_objects:
                    other.select_set(False)
                layer.objects.active = ob
                ob.select_set(True)
                bpy.ops.object.mode_set(mode=DRAW_MODE)
            source.select_set(True)                     # "only selected" would miss it otherwise
            ob.select_set(True)
            # Without these two, every stroke would miss the surface, and Blender says nothing about it.
            if not source.visible_get():
                raise JobError(f"'{source.name}' is hidden by its collection. Show the collection to draw on it")
            if not source.select_get():
                raise JobError(f"'{source.name}' cannot be selected. Make it selectable in the Outliner to draw on it")
            for path, value in _DRAW_SETTINGS.items():
                _set(context, path, value)
            _set(context, _OFFSET, SURFACE_OFFSET * world_diagonal(source))
            select_kind(context, ob, settings(context).guides.active_kind)
            if 'brush' not in record:                   # known only now: Blender picks a brush on entering the mode
                record['tool'], record['brush'] = _tool_id(context), _brush_reference(context)
                _store_record(context, record)
            if erase:
                bpy.ops.wm.tool_set_by_id(name=_ERASE_TOOL)
            else:
                _activate_marker(context)
                _size_marker(context, source)
        except Exception:
            end(context, ob)
            raise


def update_marker(context, source, ob) -> None:
    """The marker or its size was changed in the panel."""
    select_kind(context, ob, settings(context).guides.active_kind)
    if not in_draw_mode(context, ob):
        return
    if record_of(context) is not None:
        with _view3d(context) as space:
            if space is not None:
                _activate_marker(context)
    _size_marker(context, source)


def resize_marker(context, source, ob) -> None:
    """The radius of the density brush was changed."""
    if in_draw_mode(context, ob):
        _size_marker(context, source)


def _restore_brush(context, record: dict) -> None:
    """Needs draw mode of any object."""
    if record.get('tool') and record['tool'] != _tool_id(context):
        with contextlib.suppress(RuntimeError):
            bpy.ops.wm.tool_set_by_id(name=record['tool'])
    brush = record.get('brush') or []
    if len(brush) == 3 and brush[2] and brush != _brush_reference(context):
        with contextlib.suppress(RuntimeError, TypeError):      # the asset may be gone
            bpy.ops.brush.asset_activate(asset_library_type=brush[0], asset_library_identifier=brush[1],
                                         relative_asset_identifier=brush[2])


@contextlib.contextmanager
def _borrowed_draw_mode(context):
    """Draw mode on a temporary object: the brush can only be changed there, and the user may have left it by hand."""
    layer = context.view_layer
    active, selected = layer.objects.active, list(context.selected_objects)
    data = bpy.data.grease_pencils.new("RetoPro Temporary")
    ob = bpy.data.objects.new(data.name, data)
    context.scene.collection.objects.link(ob)
    try:
        layer.objects.active = ob
        with _view3d(context) as space:
            _show(space, ob)
            bpy.ops.object.mode_set(mode=DRAW_MODE)
            yield
    finally:
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.data.objects.remove(ob)
        bpy.data.grease_pencils.remove(data)
        for obj in selected:
            obj.select_set(True)
        layer.objects.active = active


def end(context, ob) -> None:
    """Leave draw mode and put everything back that `begin` has changed. Does nothing when there is nothing to do."""
    record = record_of(context)
    layer = context.view_layer
    ours = ob is not None and layer.objects.active == ob        # else the user has moved on: leave the selection alone
    if record is None:
        if in_draw_mode(context, ob):
            bpy.ops.object.mode_set(mode='OBJECT')
        return
    try:
        if ours and context.mode not in ('OBJECT', DRAW_MODE):
            bpy.ops.object.mode_set(mode='OBJECT')
        if record.get('brush') and _brush_reference(context) != record['brush']:
            if context.mode == DRAW_MODE:
                with _view3d(context):
                    _restore_brush(context, record)
            elif context.mode == 'OBJECT':
                with _borrowed_draw_mode(context):
                    _restore_brush(context, record)
        for path, value in record.get('settings', {}).items():
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                _set(context, path, value)
        if ours:
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            for obj in list(context.selected_objects):
                obj.select_set(False)
            for name in record.get('selected', ()):
                obj = layer.objects.get(name)
                if obj is not None and obj.visible_get():
                    obj.select_set(True)
            active = layer.objects.get(record.get('active', ''))
            layer.objects.active = active
            mode = record.get('mode', 'OBJECT')
            if active is not None and mode != 'OBJECT' and active.visible_get():
                with contextlib.suppress(RuntimeError, TypeError):
                    bpy.ops.object.mode_set(mode=mode)
    finally:
        _clear_record(context)


def drop_marker_if_unused(context) -> None:
    """Remove our brush from the file when no guides are left."""
    if context.tool_settings.gpencil_paint.brush != _marker():
        _remove_marker()
