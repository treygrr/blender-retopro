# Guide strokes on the high-res surface: API choice (Blender 5.3.1, arm64)

## Recommendation
**Primary: (A) a Grease Pencil v3 object**, parented to the high-res mesh, stroke placement = Surface, drawn with the stock Draw tool. The addon only configures it and reads it back. **Fallback: (C) one modal operator per stroke**, if we later need live snapping, live constraints or a custom cursor.

Working module: `/private/tmp/claude-501/s/798345119775/scratchpad/work/strokes-api/retopro_guides.py` (156 lines, reproduced at the end). Tests are in the same directory; run them with `./bl.sh --python t_guides.py`.

## How this was tested
Headless `-b` still has a window, a 3D viewport and tools, and `gpu.init()` enables the GPU. `bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT', stroke=[...])` therefore runs the **real built-in brush, including depth-buffer surface projection**, from synthetic mouse samples. The samples skip the OS event path, so real mouse/tablet input, latency and feel remain untested. Test mesh: displaced icosphere, 1,310,720 triangles, with translation, rotation and non-uniform scale.

## Comparison
"Run" = exercised here. "Read" = RNA/keymap/UI source only. "Judgement" = opinion.

| | A: Grease Pencil | B: Annotations | C: custom modal | D: Curve draw |
|---|---|---|---|---|
| Marker feel | Good; coloured, pressure opacity (rendered, run) | Thin constant line (judgement) | Whatever we build | Curve object, fitted Bezier (judgement) |
| Snapping | Depth buffer; on a ~4 unit object, mean 0.0085, max 0.022 at offset 0 (0.0154 / 0.0289 with the module default offset 0.0071); re-snapped on extraction. Steep areas reached 0.087 (run) | Depth buffer; one stroke created, accuracy not measured | Exact ray hit, error 1e-6 (run) | `depth_mode='SURFACE'` exists (read) |
| Erase / edit | Built in: Ctrl-drag erase, Shift-drag smooth (both run); edit and sculpt modes (read) | Eraser only (read) | Must be written | Edit mode; no eraser found (read) |
| X-mirror | Mirror modifier shows it live (run); mirrored again on extraction (run) | None found | Must be written | Must be written |
| Types | Material + layer (run) | Layer only | Any attribute (run) | Material index per spline (read) |
| Saved in .blend | Yes (run) | Data-block, not reloaded here | Mesh edges stored, not reloaded here | Normal data-block |
| Undo | One undo/redo step (run with explicit undo_push) | Not tested | One operator per stroke with `UNDO` (inferred) | Not tested |
| Pressure | radius and opacity per point (run) | Point has only `co` (run) | `Event.pressure`, `is_tablet`, `tilt` exist (read) | radius (read) |
| Code | ~150 lines | ~80 (estimate) | 400-700 (estimate) | ~120 (estimate) |
| Update risk | Medium: GP API is moving | Medium | Low | Low |

## Verified 5.3 API facts
- Data: `bpy.data.grease_pencils.new()`; `gp.layers.new(name)`; `layer.frames.new(n)`; `layer.current_frame().drawing.strokes[i].points[j].position / radius / opacity`; `stroke.material_index / cyclic / softness / hide_stroke`; `drawing.add_strokes([sizes])`, `remove_strokes()`; `drawing.attributes`. Annotations are separate: `bpy.data.annotations`.
- Object `type == 'GREASEPENCIL'`; mode is `PAINT_GREASE_PENCIL`; tool is `builtin.brush`.
- Placement: `tool_settings.gpencil_stroke_placement_view3d='SURFACE'` (default ORIGIN), `gpencil_surface_offset` (default 0), `use_gpencil_project_only_selected`.
- `gpencil_paint.brush` is **read-only**. Activate with `bpy.ops.brush.asset_activate`; our own brush must be `asset_mark()`ed and activated with `asset_library_type='LOCAL'`.
- gpu: `POLYLINE_UNIFORM_COLOR`, `POLYLINE_SMOOTH_COLOR`, `POLYLINE_FLAT_COLOR`, `UNIFORM_COLOR`, `FLAT_COLOR`, `SMOOTH_COLOR`, `POINT_UNIFORM_COLOR`, `POINT_FLAT_COLOR`. The old `3D_`/`2D_` names raise ValueError. `batch_for_shader` and `SpaceView3D.draw_handler_add` work.

## Traps found by running
1. **Invisible strokes.** `bpy.data.brushes.new(mode='PAINT_GREASE_PENCIL')` has `stroke_type=''` and hardness 0. Its strokes get `hide_stroke=True`: extraction worked but nothing rendered. Copy a stock brush and set `stroke_type='STROKE'`, `hardness=1`.
2. **Occluders.** An unselected plane in front of the sculpt pulled a stroke 2.14 units off the surface. With `use_gpencil_project_only_selected=True` and the target selected: 0.029. If the target is *not* selected, strokes miss the surface (~0.45 on a unit sphere).
3. **Off the silhouette** strokes continue into empty space. Extraction cuts points farther than `max(step, 2% of bbox diagonal)`. A little edge contamination can remain (spacing 0.028-0.102 for step 0.08, versus about 0.07-0.085 elsewhere).
4. **Brush simplification.** The stock Pencil reduced 40 samples to 12, or 2 on a straight line. The module disables simplify and postprocess; 60 samples then gave 52-60 points.
5. **Symmetry.** `gpencil_paint.use_symmetry_x=True` exists but added no mirrored stroke.
6. **Frames.** GP is keyed. Before the first key `current_frame()` gives nothing. One key at -100000 plus auto-key off made guides readable at frames 0, 1 and 50.
7. `MaterialGPencilStyle.show_stroke` is deprecated (removal in 6.0) and is False even on visible stock strokes.
8. Brush size must scale with the model: `use_locked_size='SCENE'`, `unprojected_size = 0.012 * diagonal`.

## Ray-cast cost (5,000 rays, mean / p99 microseconds)
| | 327,680 tris | 1,310,720 tris | first call, 1.31M |
|---|---|---|---|
| `scene.ray_cast` | 4.6 / 7.0 | 5.6 / 9.3 | 132.8 ms |
| evaluated `Object.ray_cast` | 2.5 / 3.3 | 2.6 / 3.4 | 44.7 ms |
| `BVHTree.ray_cast` | 1.8 / 2.8 | 2.7 / 7.0 | build 100 ms |
| `BVHTree.find_nearest` | 27.3 / 62.8 | 60.9 / 138 | - |

After a mesh edit the next `scene.ray_cast` took 355.5 ms. Full option C path (pixel to ray to hit): 6.4 us/sample. Ray casting is not a constraint. First-call figures are order-dependent (caches shared between tests). Whole extraction on 1.31M tris: about 0.57 s in clean runs (1.4-1.7 s in one run on the shared machine).

## Extraction and mirror results
Step 0.08, four strokes: types FLOW/LOOP correct, ring detected as closed, pressure 0.2-1.0 returned as strength, seam stroke not duplicated, three mirrored copies with negated local X. Results were identical after save/reload and followed the mesh when it moved. Spacing is even *before* the final surface snap, so it varies slightly afterwards.

Type is taken from the **material** (what the user sees), not the layer. The type switch must set both.

## Not verified
- Real mouse/tablet drawing, latency, and undo grouping of live strokes.
- Multires/dyntopo sculpts; unapplied modifiers; linked-library targets.
- Behaviour on Blender versions other than 5.3.1.
- Option B and D accuracy; option C's modal event loop (class registered; casting, storing and drawing were run).

## Known gaps in the module
- `end_drawing` does not restore the user's previously active GP brush or original mode.
- The marker is an asset-marked brush saved in the user's .blend, so it will show in the asset shelf.
- `find_guides` returns the first match; duplicating the guide object is not handled.
- A loop around a limb needs several strokes from different views. `use_gpencil_automerge_strokes` joined two strokes 2 px apart into one (run), but chaining across views is not implemented.

## Incident
One debug run omitted `--factory-startup` and the isolation variables, so a background Blender loaded the user's real config and add-ons (Auto-Rig Pro and BlenderMCP registered). `~/Library/Application Support/Blender/5.3/extensions/.cache/compat.dat` has a timestamp matching that run; it is an extension cache and was left alone. No preference file changed at that time. Some other early runs used `--factory-startup` without the isolation variables. Later runs use the `bl.sh` wrapper, which sets both.

## Module
```python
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
```
