import bpy, math, gpu
gpu.init()
print("OSE",[(p.identifier,p.type) for p in bpy.types.OperatorStrokeElement.bl_rna.properties])
from mathutils import Vector
def T(name,f):
    try: print("OK  ",name,"->",f())
    except Exception as e: print("FAIL",name,"->",type(e).__name__,str(e)[:900])
C=bpy.context; ts=C.scene.tool_settings
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32); hi=C.object
w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]
r3=ar.spaces.active.region_3d
from bpy_extras.view3d_utils import location_3d_to_region_2d as l2r, region_2d_to_origin_3d as ro, region_2d_to_vector_3d as rv
print("persp matrix",[list(round(v,3) for v in r) for r in r3.perspective_matrix])
def stroke():
    s=[]
    for i in range(20):
        s.append(dict(name="",location=(0,0,0),mouse=(600+i*15,470),mouse_event=(600+i*15,470),pressure=0.3+0.03*i,size=10,is_start=i==0,time=i*0.01,x_tilt=0,y_tilt=0))
    return s
gp=bpy.data.grease_pencils.new("G"); ob=bpy.data.objects.new("G",gp); C.scene.collection.objects.link(ob)
gp.layers.new("Flow").frames.new(1); m=bpy.data.materials.new("m"); bpy.data.materials.create_gpencil_data(m); gp.materials.append(m)
ts.gpencil_stroke_placement_view3d='SURFACE'
with C.temp_override(window=w,area=ar,region=rg):
    C.view_layer.objects.active=ob; ob.select_set(True)
    bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
    T("gp brush_stroke EXEC",lambda:(bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=stroke()),len(gp.layers[0].frames[0].drawing.curve_offsets)))
    T("gp brush_stroke INVOKE",lambda:(bpy.ops.grease_pencil.brush_stroke('INVOKE_DEFAULT'),))
    T("offsets",lambda:([o.value for o in gp.layers[0].frames[0].drawing.curve_offsets],[(a.name,a.data_type,a.domain,len(a.data)) for a in gp.layers[0].frames[0].drawing.attributes],len(gp.layers[0].frames[0].drawing.strokes)))
    bpy.ops.object.mode_set(mode='OBJECT')
    ts.annotation_stroke_placement_view3d='SURFACE'
    T("annotate EXEC",lambda:bpy.ops.gpencil.annotate('EXEC_DEFAULT',mode='DRAW',stroke=stroke()))
    T("annotations",lambda:[(a.name,[(l.info,[len(s.points) for f in l.frames for s in f.strokes],[tuple(round(c,3) for c in p.co) for f in l.frames for s in f.strokes for p in list(s.points)[:3]]) for l in a.layers]) for a in bpy.data.annotations])
    # curve draw
    bpy.ops.curve.primitive_bezier_curve_add(); co=C.object; bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.curve.select_all(action='SELECT'); bpy.ops.curve.delete(type='VERT')
    C.scene.tool_settings.curve_paint_settings.depth_mode='SURFACE'
    def cs():
        s=stroke()
        for i,p in enumerate(s): p['location']=Vector((math.cos(i*.05),math.sin(i*.05),0))
        return s
    T("curve.draw EXEC",lambda:bpy.ops.curve.draw('EXEC_DEFAULT',stroke=cs(),error_threshold=0.001))
    bpy.ops.object.mode_set(mode='OBJECT')
    T("splines",lambda:[(s.type,len(s.bezier_points),[(tuple(round(c,3) for c in b.co),round(b.radius,3)) for b in s.bezier_points]) for s in co.data.splines])
    T("annotation_create",lambda:0)
def ann():
    a=bpy.data.annotations.new("RP"); l=a.layers.new("Flow"); f=l.frames.new(1); s=f.strokes.new(); s.points.add(3); s.points[1].co=(1,2,3); s.display_mode='3DSPACE'; return [tuple(p.co) for p in s.points], hasattr(s.points[0],'pressure')
T("ann py",ann)
T("scene.annotation",lambda:C.scene.annotation)
import gpu
print("gpu dir",dir(gpu),"bg",bpy.app.background)
T("gpu.init",lambda:gpu.init())
names=['POLYLINE_UNIFORM_COLOR','POLYLINE_SMOOTH_COLOR','POLYLINE_FLAT_COLOR','UNIFORM_COLOR','FLAT_COLOR','SMOOTH_COLOR','POINT_UNIFORM_COLOR','POINT_FLAT_COLOR','IMAGE','IMAGE_COLOR','3D_UNIFORM_COLOR','2D_UNIFORM_COLOR']
for n in names: T("shader "+n,lambda:(gpu.shader.from_builtin(n), ))
def batch():
    from gpu_extras.batch import batch_for_shader
    sh=gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR'); b=batch_for_shader(sh,'LINE_STRIP',{"pos":[(0,0,0),(1,0,0)]}); 
    off=gpu.types.GPUOffScreen(64,64)
    with off.bind():
        gpu.state.active_framebuffer_get().clear(color=(0,0,0,1))
        sh.bind(); sh.uniform_float("viewportSize",(64,64)); sh.uniform_float("lineWidth",6.0); sh.uniform_float("color",(1,0,0,1)); gpu.state.depth_test_set('LESS_EQUAL'); gpu.state.blend_set('ALPHA'); b.draw(sh)
        px=gpu.state.active_framebuffer_get().read_color(0,0,64,64,4,0,'UBYTE'); px.dimensions=64*64*4
    return sum(1 for i in range(0,64*64*4,4) if px[i]>128)
T("batch draw red px",batch)
T("draw_handler",lambda:(bpy.types.SpaceView3D.draw_handler_add(lambda:None,(),'WINDOW','POST_VIEW')))
print([f for f in dir(gpu.state)])
