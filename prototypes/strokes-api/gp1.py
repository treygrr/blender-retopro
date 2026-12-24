import bpy, traceback
from mathutils import Vector, Matrix
def T(name,f):
    try: print("OK  ",name,"->",f())
    except Exception as e: print("FAIL",name,"->",type(e).__name__,str(e)[:1200])
C=bpy.context
bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32); hi=C.object
ts=C.scene.tool_settings
for a in ['gpencil_stroke_placement_view3d','gpencil_surface_offset','use_gpencil_project_only_selected','gpencil_stroke_snap_mode','use_gpencil_draw_additive','use_keyframe_insert_auto','annotation_stroke_placement_view3d','use_gpencil_automerge_strokes']:
    print(a,getattr(ts,a))
gp=bpy.data.grease_pencils.new("Guides"); ob=bpy.data.objects.new("Guides",gp); C.scene.collection.objects.link(ob)
print("grease_pencils type",type(gp), "depth order",gp.stroke_depth_order, gp.layers.bl_rna.identifier,[f.identifier for f in gp.layers.bl_rna.functions])
C.view_layer.objects.active=ob; hi.select_set(True); ob.select_set(True)
L=gp.layers.new("Flow"); fr=L.frames.new(C.scene.frame_current); d=fr.drawing
def m():
    mat=bpy.data.materials.new("RP_Flow"); bpy.data.materials.create_gpencil_data(mat); mat.grease_pencil.color=(0,1,1,1); gp.materials.append(mat); return mat, ob.active_material_index
T("mat",m)
T("mode_set",lambda:(bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL'),ob.mode))
T("gpencil_paint",lambda:[(p.identifier, str(getattr(ts.gpencil_paint,p.identifier))[:60]) for p in ts.gpencil_paint.bl_rna.properties])
T("tools",lambda:C.workspace)
wm=C.window_manager
w=wm.windows[0] if wm.windows else None
print("windows",len(wm.windows), w and w.screen)
if w:
    ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]
    with C.temp_override(window=w,area=ar,region=rg):
        T("tool_set",lambda:bpy.ops.wm.tool_set_by_id(name="builtin.brush"))
        T("tool_active",lambda:C.workspace.tools.from_space_view3d_mode('PAINT_GREASE_PENCIL').idname)
        T("asset_activate",lambda:bpy.ops.brush.asset_activate(asset_library_type='ESSENTIALS',relative_asset_identifier="brushes/essentials_brushes-gp_draw.blend/Brush/Pencil"))
        T("brush",lambda:ts.gpencil_paint.brush)
        T("brush_stroke.poll",lambda:bpy.ops.grease_pencil.brush_stroke.poll())
        T("annotate.poll",lambda:bpy.ops.gpencil.annotate.poll())
        T("region",lambda:(rg.width,rg.height,ar.spaces.active.region_3d.view_perspective))
with bpy.data.libraries.load("/Applications/Blender.app/Contents/Resources/5.3/datafiles/assets/brushes/essentials_brushes-gp_draw.blend") as (a,b): print(a.brushes); b.brushes=a.brushes
br=[x for x in b.brushes if x and x.name.startswith("Pencil")]
for x in b.brushes:
    if x: g=x.gpencil_settings; print(x.name,x.size,x.unprojected_size if hasattr(x,'unprojected_size') else '', x.use_locked_size if hasattr(x,'use_locked_size') else '', x.gpencil_brush_type)
x=br[0]
print([(p.identifier,getattr(x.gpencil_settings,p.identifier)) for p in x.gpencil_settings.bl_rna.properties if p.type in('BOOLEAN','FLOAT','INT','ENUM')])
print("brush pressure props",[(p.identifier,getattr(x,p.identifier)) for p in x.bl_rna.properties if 'pressure' in p.identifier or 'size' in p.identifier or 'strength' in p.identifier])
T("newbrush",lambda:bpy.data.brushes.new("RetoPro Marker",mode='PAINT_GREASE_PENCIL'))
def sb(): ts.gpencil_paint.brush=bpy.data.brushes["RetoPro Marker"]; return ts.gpencil_paint.brush
T("setbrush",sb)
