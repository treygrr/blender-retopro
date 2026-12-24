# SPDX-License-Identifier: GPL-3.0-or-later
"""Split-and-snap playground: quadsplit.py behind a slider in Blender's sidebar. A prototype, not part of the addon.

    prototypes/quad-split/play.sh            opens Blender, away from your own configuration, with three test meshes

Then: 3D viewport > sidebar (N) > Quad Split. Pick any mesh as Source and drag the slider; the result is the object
`QuadSplit`. Other meshes can be imported or appended as usual.

    tools/blender-isolated.sh --python prototypes/quad-split/play_blender.py -- --selftest      no window, for checks

The source is measured in world space. Of a dense mesh only `Vertices tested` vertices are measured (a fixed random
choice), because every one of them is a Python call into Blender's BVH tree.
"""
from __future__ import annotations

import os
import sys
import time

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import quadsplit  # noqa: E402

RESULT = 'QuadSplit'
MARK = 'tjunction'                             # boolean point attribute of the result


class BlenderSource:
    """What quadsplit.Source is, with Blender's BVH tree in place of scipy."""

    def __init__(self, obj, depsgraph, tested):
        evaluated = obj.evaluated_get(depsgraph)
        me = evaluated.to_mesh()
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get('co', co)
        corners = np.empty(len(me.loops), np.int32)
        me.loops.foreach_get('vertex_index', corners)
        polygons = [tuple(p.vertices) for p in me.polygons]
        evaluated.to_mesh_clear()
        if not polygons:
            raise ValueError(f'"{obj.name}" has no faces')
        world = np.array(obj.matrix_world, np.float64)
        co = co.reshape(-1, 3).astype(np.float64) @ world[:3, :3].T + world[:3, 3]
        self.tree = BVHTree.FromPolygons(co.tolist(), polygons)
        used = np.unique(corners)              # loose vertices are not surface
        self.lo, self.hi = co[used].min(0), co[used].max(0)
        self.diagonal = float(np.linalg.norm(self.hi - self.lo))
        self.vertices = len(used)
        if len(used) > tested:
            used = np.sort(np.random.default_rng(1).choice(used, tested, replace=False))
        self.co = co[used]
        self.points = self.co.tolist()

    def project(self, p):
        find = self.tree.find_nearest
        return np.array([find(q)[0][:] for q in np.asarray(p, np.float64).tolist()], np.float64)

    def fit(self, verts, quads):
        find = BVHTree.FromPolygons(verts.tolist(), quads.tolist()).find_nearest
        hits = [find(p) for p in self.points]
        return np.array([h[2] for h in hits], np.int64), np.array([h[3] for h in hits], np.float64)


# -- running ---------------------------------------------------------------------------------------------------------

_cache = {}                                    # the source and the ring stages of the last run, while they still fit


def _source(context, settings, fresh):
    obj = settings.source
    key = (obj.name, settings.tested, tuple(map(tuple, obj.matrix_world)))
    if fresh or _cache.get('key') != key:
        _cache.clear()
        _cache.update(key=key, src=BlenderSource(obj, context.evaluated_depsgraph_get(), settings.tested))
    return _cache['src']


def run(context, fresh=False):
    """Make or replace the result for the scene's settings. `fresh` reads the source mesh again."""
    settings = context.scene.quadsplit
    if settings.source is None or settings.source.type != 'MESH':
        settings.status = 'Pick a mesh as Source'
        return False
    start = time.time()
    try:
        src = _source(context, settings, fresh)
    except ValueError as error:
        settings.status = str(error)
        return False
    unit = src.diagonal / 100
    tol = settings.slider * unit
    if settings.split == 'RINGS':
        if _cache.get('rings_rule') != settings.rule:
            _cache.update(rings=quadsplit.Rings(src, settings.rule), rings_rule=settings.rule)
        rings = _cache['rings']
        worst, quads, mean, largest, _ = rings.upto(tol, settings.max_quads)
        verts, hanging, crack = rings.verts, np.zeros((0, 3), np.int64), 0.0
        reached = worst <= tol
    else:
        verts, quads, dist, hanging = quadsplit.split_adaptive(src, tol, settings.rule, max_quads=settings.max_quads)
        owner, dist = src.fit(verts, quads)
        reached = not (quadsplit.quad_error(owner, dist, len(quads), settings.rule) > tol).any()
        mean, largest = float(dist.mean()), float(dist.max())
        crack = float(quadsplit.gaps(verts, hanging).max()) if len(hanging) else 0.0
    junctions = np.unique(hanging[:, 0])
    obj = _write(context, verts, quads, junctions)
    obj.color = (.35, .62, .95, 1) if settings.split == 'RINGS' else (.96, .62, .22, 1)
    settings.quads, settings.junctions = len(quads), len(junctions)
    settings.status = (f'{len(quads)} quads, {len(junctions)} T-junctions|'
                       f'Distance: mean {mean / unit:.2f}%, worst {largest / unit:.2f}%|'
                       + (f'Widest crack {crack / unit:.2f}%|' if len(junctions) else '')
                       + ('' if reached else 'Stopped early: some quads still fail|')
                       + (f'{len(src.points)} of {src.vertices} vertices tested|' if len(src.points) < src.vertices
                          else '')
                       + f'{time.time() - start:.2f} s')
    return True


def _write(context, verts, quads, junctions):
    used, index = np.unique(quads, return_inverse=True)
    index = index.reshape(-1).astype(np.int32)
    me = bpy.data.meshes.new(RESULT)
    me.vertices.add(len(used))
    me.loops.add(len(index))
    me.polygons.add(len(quads))
    me.vertices.foreach_set('co', verts[used].astype(np.float32).ravel())
    me.loops.foreach_set('vertex_index', index)
    me.polygons.foreach_set('loop_start', np.arange(0, len(index), 4, dtype=np.int32))
    me.update(calc_edges=True)
    flags = np.zeros(len(used), bool)
    flags[np.searchsorted(used, junctions)] = True
    me.attributes.new(MARK, 'BOOLEAN', 'POINT').data.foreach_set('value', flags)
    obj = bpy.data.objects.get(RESULT)
    if obj is None or obj.type != 'MESH':
        obj = bpy.data.objects.new(RESULT, me)
        context.scene.collection.objects.link(obj)
        obj.show_wire = obj.show_all_edges = True
    else:
        if obj.mode != 'OBJECT':               # the mesh of an object in edit mode cannot be swapped
            with context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
                bpy.ops.object.mode_set(mode='OBJECT')
        old, obj.data = obj.data, me
        if old.users == 0:
            bpy.data.meshes.remove(old)
    return obj


_changed = [0.0]


def _later():
    """Runs once the slider has been still for a moment: a run per mouse move would pile up."""
    if time.time() - _changed[0] < .12:
        return .05
    try:
        run(bpy.context)
    except Exception as error:                 # a timer must not die silently with half a result
        bpy.context.scene.quadsplit.status = f'Failed: {error}'
        raise
    return None


def _on_change(self, context):
    if not self.live:
        return
    if bpy.app.background:
        run(context)
        return
    _changed[0] = time.time()
    if not bpy.app.timers.is_registered(_later):
        bpy.app.timers.register(_later, first_interval=.05)


# -- interface -------------------------------------------------------------------------------------------------------

def _is_source(self, obj):
    return obj.type == 'MESH' and obj.name != RESULT


class QuadSplitSettings(bpy.types.PropertyGroup):
    source: bpy.props.PointerProperty(name='Source', type=bpy.types.Object, poll=_is_source, update=_on_change,
                                      description='The mesh to cover with quads')
    slider: bpy.props.FloatProperty(
        name='Allowed distance', subtype='PERCENTAGE', default=1.0, min=.02, soft_min=.1, max=10, soft_max=4,
        precision=2, step=5, update=_on_change,
        description='A quad is split while the source vertices under it are further from it than this, '
                    'in percent of the size of the source. Smaller: more quads')
    split: bpy.props.EnumProperty(
        name='Split', update=_on_change, default='ADAPTIVE',
        items=(('ADAPTIVE', 'Failing Quad', 'Only the quad that fails is split, into four. Leaves T-junctions '
                                            'where it meets a quad that was not split'),
               ('RINGS', 'Whole Ring', 'The quad that fails is cut in two together with its whole ring of quads. '
                                       'No T-junctions, more quads')))
    rule: bpy.props.EnumProperty(
        name='Measure', update=_on_change, default='mean',
        items=(('mean', 'Mean', 'A quad fails when the mean distance of the vertices under it is too large'),
               ('max', 'Worst Vertex', 'A quad fails when any vertex under it is too far away')))
    tested: bpy.props.IntProperty(name='Vertices Tested', default=20000, min=500, soft_max=200000, update=_on_change,
                                  description='How many source vertices are measured at most')
    max_quads: bpy.props.IntProperty(name='Quad Limit', default=20000, min=6, soft_max=100000, update=_on_change,
                                     description='Splitting stops here even if quads still fail')
    live: bpy.props.BoolProperty(name='Update While Dragging', default=True,
                                 description='Run again whenever a setting changes')
    status: bpy.props.StringProperty()
    quads: bpy.props.IntProperty()
    junctions: bpy.props.IntProperty()


class QUADSPLIT_OT_run(bpy.types.Operator):
    bl_idname = 'quadsplit.run'
    bl_label = 'Run'
    bl_description = 'Read the source mesh again and make the quads'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if not run(context, fresh=True):
            self.report({'WARNING'}, context.scene.quadsplit.status)
            return {'CANCELLED'}
        return {'FINISHED'}


class QUADSPLIT_OT_select_junctions(bpy.types.Operator):
    bl_idname = 'quadsplit.select_junctions'
    bl_label = 'Select T-junctions'
    bl_description = 'Go to edit mode on the result with every T-junction vertex selected'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = bpy.data.objects.get(RESULT)
        return obj is not None and obj.type == 'MESH' and MARK in obj.data.attributes

    def execute(self, context):
        obj = bpy.data.objects[RESULT]
        if context.object is not None and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for other in context.selected_objects:
            other.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        me = obj.data
        flags = np.zeros(len(me.vertices), bool)
        me.attributes[MARK].data.foreach_get('value', flags)
        me.polygons.foreach_set('select', np.zeros(len(me.polygons), bool))
        me.edges.foreach_set('select', np.zeros(len(me.edges), bool))
        me.vertices.foreach_set('select', flags)
        bpy.ops.object.mode_set(mode='EDIT')
        context.tool_settings.mesh_select_mode = (True, False, False)
        self.report({'INFO'}, f'{int(flags.sum())} T-junctions')
        return {'FINISHED'}


class QUADSPLIT_PT_panel(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Quad Split'
    bl_label = 'Split-and-Snap Prototype'

    def draw(self, context):
        settings = context.scene.quadsplit
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(settings, 'source')
        layout.prop(settings, 'slider', slider=True)
        layout.prop(settings, 'split')
        layout.prop(settings, 'rule')
        column = layout.column(align=True)
        column.prop(settings, 'tested')
        column.prop(settings, 'max_quads')
        layout.prop(settings, 'live')
        layout.operator('quadsplit.run', icon='PLAY')
        if settings.status:
            box = layout.box().column(align=True)
            for line in settings.status.split('|'):
                if line:
                    box.label(text=line)
        layout.operator('quadsplit.select_junctions', icon='VERTEXSEL')
        if settings.source is not None:
            layout.prop(settings.source, 'hide_viewport', text='Hide Source')


CLASSES = (QuadSplitSettings, QUADSPLIT_OT_run, QUADSPLIT_OT_select_junctions, QUADSPLIT_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.quadsplit = bpy.props.PointerProperty(type=QuadSplitSettings)


def unregister():
    del bpy.types.Scene.quadsplit
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


# -- the test meshes and the checks ----------------------------------------------------------------------------------

def demo_scene():
    """Blob, turned cube and capsule side by side, in place of the default cube."""
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    made = {}
    for name, x, smooth in (('blob', 0, True), ('cube_turned', 4.2, False), ('capsule', -2.6, True)):
        obj = quadsplit.assets.to_object(name, *quadsplit.ASSETS[name]())
        obj.location.x = x
        obj.color = (.6, .6, .6, 1)
        if smooth:
            obj.data.polygons.foreach_set('use_smooth', np.ones(len(obj.data.polygons), bool))
        made[name] = obj
    bpy.context.view_layer.update()
    return made


def _dress_window():
    """Object colours, sidebar open, everything in view. Only cosmetic, so nothing here may stop the playground."""
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type != 'VIEW_3D':
                    continue
                space = area.spaces.active
                space.shading.color_type = 'OBJECT'
                space.show_region_ui = True
                region = next(r for r in area.regions if r.type == 'WINDOW')
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.view3d.view_all()
    except Exception as error:
        print('quad split: could not set up the window:', error)
    return None


def selftest():
    """Every setting once, without a window. Raises on the first thing that is not as it should be."""
    made = demo_scene()
    settings = bpy.context.scene.quadsplit
    settings.live = False
    settings.source = made['blob']
    print('\n  source        split     measure  slider %   quads  T-junctions  status')
    for name in ('blob', 'capsule', 'cube_turned'):
        settings.source = made[name]
        for split in ('ADAPTIVE', 'RINGS'):
            for rule in ('mean', 'max') if name == 'blob' else ('mean',):
                last = 0
                for value in (2.0, 1.0, .5):
                    settings.split, settings.rule, settings.slider = split, rule, value
                    assert bpy.ops.quadsplit.run() == {'FINISHED'}, settings.status
                    me = bpy.data.objects[RESULT].data
                    assert len(me.polygons) == settings.quads >= last, 'a smaller slider value gave fewer quads'
                    assert all(len(p.vertices) == 4 for p in me.polygons)
                    assert (split == 'RINGS') <= (settings.junctions == 0)
                    if split == 'RINGS':                           # closed and all-quad: every edge has two quads
                        assert len(me.edges) == 2 * len(me.polygons), 'the ring mesh is not closed'
                    last = settings.quads
                    print(f'  {name:12}  {split:8}  {rule:7}  {value:8.2f}  {settings.quads:6d}  '
                          f'{settings.junctions:11d}  {settings.status.replace("|", "; ")}')
    # the slider itself, as the window drives it
    settings.source, settings.split, settings.rule, settings.live = made['blob'], 'ADAPTIVE', 'mean', True
    settings.slider = 1.5
    first = settings.quads
    settings.slider = .4
    assert settings.quads > first, 'moving the slider did not run'
    assert bpy.ops.quadsplit.select_junctions() == {'FINISHED'}
    obj = bpy.data.objects[RESULT]
    assert obj.mode == 'EDIT'
    settings.slider = .8                       # must get the result out of edit mode by itself
    assert obj.mode == 'OBJECT' and len(obj.data.polygons) == settings.quads
    settings.source = None
    assert bpy.ops.quadsplit.run() == {'CANCELLED'}
    print('\nselftest passed')


if __name__ == '__main__':
    register()
    arguments = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    if '--selftest' in arguments:
        selftest()
    elif '--demo' in arguments:
        meshes = demo_scene()
        bpy.context.scene.quadsplit.source = meshes['blob']
        run(bpy.context)
        if not bpy.app.background:
            bpy.app.timers.register(_dress_window, first_interval=.5)
