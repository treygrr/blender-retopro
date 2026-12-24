"""RetoPro guide strokes on Grease Pencil v3 (Blender 5.3)."""
import bpy, numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

GUIDE_TYPES = {"FLOW": ("Flow", (0.0, 0.55, 1.0, 1.0)), "LOOP": ("Loop", (1.0, 0.25, 0.05, 1.0))}
TYPE_KEY, TARGET_KEY, BRUSH = "retopro_guide_type", "retopro_target", "RetoPro Marker"
KEY_FRAME = -100000          # one key far before any timeline: guides exist on every frame

# ---------------------------------------------------------------- container
def ensure_material(kind):
    label, col = GUIDE_TYPES[kind]
    mat = next((m for m in bpy.data.materials if m.get(TYPE_KEY) == kind and m.library is None), None)
    if mat is None:
        mat = bpy.data.materials.new(f"RetoPro {label}")
        bpy.data.materials.create_gpencil_data(mat)
        mat[TYPE_KEY] = kind
    st = mat.grease_pencil
    st.color = col                                  # show_stroke/show_fill are deprecated in 5.3; do not touch
    return mat

def find_guides(target):
    return next((o for o in bpy.data.objects if o.type == 'GREASEPENCIL' and o.get(TARGET_KEY) == target), None)

def ensure_guides(context, target):
    ob = find_guides(target)
    if ob is None:
        gp = bpy.data.grease_pencils.new(f"{target.name} Guides")
        ob = bpy.data.objects.new(gp.name, gp)
        coll = target.users_collection[0] if target.users_collection else context.scene.collection
        coll.objects.link(ob)
        ob[TARGET_KEY] = target                    # ID pointer custom property
        ob.parent = target                         # strokes live in the target's local space
        ob.hide_render = True
        mm = ob.modifiers.new("RetoPro Mirror", 'GREASE_PENCIL_MIRROR')   # live display only; extraction reads originals
        mm.object = target; mm.use_axis_x = True; mm.show_viewport = False
    gp = ob.data
    for kind, (label, _) in GUIDE_TYPES.items():
        mat = ensure_material(kind)
        if mat.name not in gp.materials: gp.materials.append(mat)
        layer = gp.layers.get(label) or gp.layers.new(label, set_active=False)
        layer.use_lights = False
        if not len(layer.frames): layer.frames.new(KEY_FRAME)
    return ob

def set_guide_type(ob, kind):
    ob.data.layers.active = ob.data.layers[GUIDE_TYPES[kind][0]]
    ob.active_material_index = ob.data.materials.find(ensure_material(kind).name)

# ---------------------------------------------------------------- drawing state
def ensure_brush(diag):
    br = bpy.data.brushes.get(BRUSH)
    if br is None:
        # A blank brushes.new() has zeroed GP settings (stroke_type='' => hide_stroke=True => INVISIBLE strokes),
        # so copy a stock brush. Call inside PAINT_GREASE_PENCIL mode with a VIEW_3D context.
        bpy.ops.brush.asset_activate(asset_library_type='ESSENTIALS', relative_asset_identifier=
            "brushes/essentials_brushes-gp_draw.blend/Brush/Marker Bold")
        br = bpy.context.tool_settings.gpencil_paint.brush.copy(); br.name = BRUSH
        br.asset_mark()                            # required: only brush *assets* can be activated
    s = br.gpencil_settings
    br.gpencil_brush_type = 'DRAW'; s.stroke_type = 'STROKE'; s.hardness = 1.0; s.pen_strength = 1.0
    br.use_locked_size = 'SCENE'; br.unprojected_size = 0.012 * diag
    br.strength = 1.0
    br.use_pressure_size = False; br.use_pressure_strength = True     # pressure -> opacity only
    s.use_material_pin = False; s.pin_draw_mode = False
    s.simplify_factor = 0.0; s.use_settings_postprocess = False       # keep dense points
    s.active_smooth_factor = 0.35
    return br

SAVED = ("gpencil_stroke_placement_view3d", "gpencil_surface_offset", "use_gpencil_project_only_selected",
         "gpencil_stroke_snap_mode", "use_keyframe_insert_auto", "use_gpencil_draw_additive", "use_gpencil_automerge_strokes")

def begin_drawing(context, target, kind="FLOW"):
    """Needs a VIEW_3D context. Returns (guide object, saved tool settings)."""
    ts = context.tool_settings
    saved = {k: getattr(ts, k) for k in SAVED}
    if context.object and context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    ob = ensure_guides(context, target)
    diag = (Vector(target.bound_box[6]) - Vector(target.bound_box[0])).length * max(target.matrix_world.to_scale())
    for o in context.selected_objects: o.select_set(False)
    target.select_set(True); ob.select_set(True)   # target selected => "project only onto selected"
    context.view_layer.objects.active = ob
    set_guide_type(ob, kind)
    bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
    ts.gpencil_stroke_placement_view3d = 'SURFACE'
    ts.gpencil_surface_offset = 0.001 * diag
    ts.use_gpencil_project_only_selected = True
    ts.gpencil_stroke_snap_mode = 'NONE'
    ts.use_keyframe_insert_auto = False            # else a new key appears after a frame change
    ts.gpencil_paint.color_mode = 'MATERIAL'
    ensure_brush(diag)
    bpy.ops.wm.tool_set_by_id(name="builtin.brush")
    bpy.ops.brush.asset_activate(asset_library_type='LOCAL', relative_asset_identifier=f"Brush/{BRUSH}")
    return ob, saved

def end_drawing(context, target, saved):
    bpy.ops.object.mode_set(mode='OBJECT')
    for k, v in saved.items(): setattr(context.tool_settings, k, v)
    for o in context.selected_objects: o.select_set(False)
    target.select_set(True); context.view_layer.objects.active = target

# ---------------------------------------------------------------- extraction
def _resample(p, w, step, closed):
    if closed: p, w = np.vstack([p, p[:1]]), np.append(w, w[0])
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    keep = np.append(True, seg > 1e-9); p, w = p[keep], w[keep]
    if len(p) < 2: return None
    s = np.append(0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1)))
    n = max(int(round(s[-1] / step)), 3 if closed else 1)
    t = np.linspace(0, s[-1], n + 1)
    if closed: t = t[:-1]
    return np.column_stack([np.interp(t, s, p[:, k]) for k in range(3)]), np.interp(t, s, w)

def extract(context, ob, step, max_gap=None, close_tol=None, mirror=None, mirror_eps=None):
    """World-space polylines: dicts with type, strength(per point), points, normals, closed, mirrored.
    max_gap: raw points farther than this from the surface split the stroke. mirror: None or 'X','Y','Z'."""
    target = ob[TARGET_KEY]; dg = context.evaluated_depsgraph_get(); dg.update()
    me = target.evaluated_get(dg).to_mesh()
    mw = np.array(target.matrix_world); co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    me.calc_loop_triangles(); tri = np.empty(len(me.loop_triangles) * 3, np.int32); me.loop_triangles.foreach_get("vertices", tri)
    bvh = BVHTree.FromPolygons(co.tolist(), tri.reshape(-1, 3).tolist(), all_triangles=True)
    target.evaluated_get(dg).to_mesh_clear()
    max_gap = max_gap or max(step, 0.02 * float(np.linalg.norm(co.max(0) - co.min(0)))); close_tol = close_tol or 1.5 * step; mirror_eps = mirror_eps or 0.5 * step
    out, gm = [], ob.evaluated_get(dg).matrix_world
    for layer in ob.data.layers:
        fr = layer.current_frame() or (layer.frames[0] if len(layer.frames) else None)
        if layer.hide or fr is None: continue
        M = np.array(gm @ layer.matrix_local); mats = ob.data.materials
        for st in fr.drawing.strokes:
            mi = st.material_index
            kind = mats[mi].get(TYPE_KEY) if 0 <= mi < len(mats) and mats[mi] else None
            if kind is None or len(st.points) < 2: continue
            P = np.array([tuple(p.position) for p in st.points]) @ M[:3, :3].T + M[:3, 3]
            W = np.array([p.opacity for p in st.points])
            ok = np.array([bvh.find_nearest(Vector(p))[3] <= max_gap for p in P])
            runs = np.split(np.arange(len(P)), np.nonzero(~ok)[0])          # cut where off-surface
            runs = [r[ok[r]] for r in runs]; runs = [r for r in runs if len(r) >= 2]
            for r in runs:
                closed = len(r) == len(P) and len(r) > 3 and (st.cyclic or
                    (kind == "LOOP" and np.linalg.norm(P[r[0]] - P[r[-1]]) < close_tol))
                rs = _resample(P[r], W[r], step, closed)
                if rs is None: continue
                hits = [bvh.find_nearest(Vector(p)) for p in rs[0]]
                out.append(dict(type=kind, closed=bool(closed), strength=np.clip(rs[1], 0, 1), mirrored=False,
                                points=np.array([h[0] for h in hits]), normals=np.array([h[1] for h in hits])))
    if mirror:
        ax = "XYZ".index(mirror); tm = target.matrix_world; ti = tm.inverted()
        F = np.eye(4); F[ax, ax] = -1; R = np.array(tm) @ F @ np.array(ti)   # reflection in target local space
        for g in list(out):
            local = g["points"] @ np.array(ti)[:3, :3].T + np.array(ti)[:3, 3]
            scale = np.linalg.norm(np.array(tm)[:3, ax])
            if np.all(np.abs(local[:, ax]) * scale < mirror_eps): continue    # lies on the seam: self-symmetric
            hits = [bvh.find_nearest(Vector(p)) for p in g["points"] @ R[:3, :3].T + R[:3, 3]]
            out.append(dict(g, mirrored=True, points=np.array([h[0] for h in hits]), normals=np.array([h[1] for h in hits])))
    return out
