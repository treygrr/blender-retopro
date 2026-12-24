"""Option C: one modal operator per stroke (native undo step each), drawn with gpu, stored as mesh edges."""
import bpy, gpu, numpy as np
from bpy_extras import view3d_utils as v3
from gpu_extras.batch import batch_for_shader
from mathutils.bvhtree import BVHTree
class Caster:
    def __init__(s,ctx,ob): s.ob=ob; s.dg=ctx.evaluated_depsgraph_get(); s.ev=ob.evaluated_get(s.dg); s.mw=ob.matrix_world.copy(); s.mi=s.mw.inverted(); s.m3=s.mi.to_3x3()
    def cast(s,region,rv3d,xy):
        o=s.mi@v3.region_2d_to_origin_3d(region,rv3d,xy); d=s.m3@v3.region_2d_to_vector_3d(region,rv3d,xy)
        ok,co,no,_=s.ev.ray_cast(o,d); return (co,no) if ok else None
def draw(pts,mw,color=(0,.55,1,1),width=6):
    if len(pts)<2: return
    sh=gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR'); b=batch_for_shader(sh,'LINE_STRIP',{"pos":[mw@p for p in pts]})
    gpu.state.depth_test_set('LESS_EQUAL'); gpu.state.blend_set('ALPHA')
    sh.bind(); sh.uniform_float("viewportSize",gpu.state.viewport_get()[2:]); sh.uniform_float("lineWidth",width); sh.uniform_float("color",color); b.draw(sh)
    gpu.state.depth_test_set('NONE'); gpu.state.blend_set('NONE')
class RETOPRO_OT_marker(bpy.types.Operator):
    bl_idname="retopro.marker"; bl_label="Marker Stroke"; bl_options={'REGISTER','UNDO'}
    def invoke(s,ctx,ev):
        s.c=Caster(ctx,ctx.object); s.pts=[]; s.pr=[]; s.add(ctx,ev)
        s.h=bpy.types.SpaceView3D.draw_handler_add(lambda:draw(s.pts,s.c.mw),(),'WINDOW','POST_VIEW'); ctx.window_manager.modal_handler_add(s); return {'RUNNING_MODAL'}
    def add(s,ctx,ev):
        h=s.c.cast(ctx.region,ctx.region_data,(ev.mouse_region_x,ev.mouse_region_y))
        if h: s.pts.append(h[0]+h[1]*.002); s.pr.append(ev.pressure if ev.is_tablet else 1.0)
    def modal(s,ctx,ev):
        if ev.type in {'MOUSEMOVE','INBETWEEN_MOUSEMOVE'}: s.add(ctx,ev); ctx.area.tag_redraw()
        elif ev.type=='LEFTMOUSE' and ev.value=='RELEASE': bpy.types.SpaceView3D.draw_handler_remove(s.h,'WINDOW'); store(ctx,s.c.ob,s.pts,s.pr); return {'FINISHED'}
        elif ev.type=='ESC': bpy.types.SpaceView3D.draw_handler_remove(s.h,'WINDOW'); return {'CANCELLED'}
        return {'RUNNING_MODAL'}
def store(ctx,target,pts,pr,kind=0):
    n=target.name+" Marks"; me=bpy.data.meshes.get(n)
    if not me: me=bpy.data.meshes.new(n); o=bpy.data.objects.new(n,me); o.parent=target; ctx.scene.collection.objects.link(o)
    for a,t,d in(("strength",'FLOAT','POINT'),("guide_type",'INT','EDGE')):
        if a not in me.attributes: me.attributes.new(a,t,d)
    v,e=len(me.vertices),len(me.edges); k=len(pts); me.vertices.add(k); me.edges.add(k-1)
    for i,p in enumerate(pts): me.vertices[v+i].co=p; me.attributes["strength"].data[v+i].value=pr[i]
    for i in range(k-1): me.edges[e+i].vertices=(v+i,v+i+1); me.attributes["guide_type"].data[e+i].value=kind
    me.update(); return me
if __name__=="__main__":
    import sys,time,math; W=sys.argv[-1]; gpu.init(); bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
    C=bpy.context; hi=bpy.data.objects["hi"]; w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]; r3=ar.spaces.active.region_3d
    bpy.utils.register_class(RETOPRO_OT_marker); print("registered",hasattr(bpy.types,"RETOPRO_OT_marker"))
    print("Event props",[p for p in("pressure","is_tablet","tilt","mouse_region_x") if p in bpy.types.Event.bl_rna.properties])
    c=v3.location_3d_to_region_2d(rg,r3,hi.matrix_world.translation); k=Caster(C,hi); k.cast(rg,r3,c); t=time.perf_counter()
    hits=[k.cast(rg,r3,(c.x-150+3*i,c.y+20*math.sin(i/9))) for i in range(100)]; dt=time.perf_counter()-t; hits=[h for h in hits if h]
    bv=BVHTree.FromObject(hi,C.evaluated_depsgraph_get()); print("full cast path %.1f us/sample, hits %d, max dist to surface %.6f"%(dt*1e4,len(hits),max(bv.find_nearest(h[0])[3] for h in hits)))
    me=store(C,hi,[h[0] for h in hits],[1]*len(hits)); print("stored",len(me.vertices),len(me.edges),me.attributes["strength"].data[0].value)
    # depth-tested offscreen draw
    off=gpu.types.GPUOffScreen(400,300)
    with off.bind():
        gpu.state.active_framebuffer_get().clear(color=(0,0,0,1),depth=1.0)
        with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
            gpu.matrix.load_matrix(r3.view_matrix); gpu.matrix.load_projection_matrix(r3.window_matrix); draw([h[0] for h in hits],hi.matrix_world)
        b=gpu.state.active_framebuffer_get().read_color(0,0,400,300,4,0,'UBYTE'); b.dimensions=480000; print("drawn px",sum(1 for i in range(2,480000,4) if b[i]>128))
