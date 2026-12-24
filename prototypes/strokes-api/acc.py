import sys; W=sys.argv[-1]; sys.path.insert(0,W)
import bpy, gpu, numpy as np, math, time; gpu.init()
from bpy_extras.view3d_utils import region_2d_to_origin_3d as ro, region_2d_to_vector_3d as rv, location_3d_to_region_2d as l2r
from mathutils import Vector
bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
C=bpy.context; hi=bpy.data.objects["hi"]
w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]; sp=ar.spaces.active; r3=sp.region_3d
def S(f,n=100,pr=1.0):
    s=[]
    for i in range(n):
        m=f(i/(n-1)); s.append(dict(name="",location=(0,0,0),mouse=m,mouse_event=m,pressure=pr,size=10,is_start=i==0,time=i*.01,x_tilt=0,y_tilt=0))
    return s
with C.temp_override(window=w,area=ar,region=rg):
    ob,_=G.begin_drawing(C,hi,"FLOW"); ts=C.scene.tool_settings; br=ts.gpencil_paint.brush; c=l2r(rg,r3,hi.matrix_world.translation)
    mi=hi.matrix_world.inverted()
    def err(tag):
        ob.data.layers["Flow"].current_frame().drawing.remove_strokes()
        bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=S(lambda t:(c.x-100+200*t,c.y-36)))
        dg=C.evaluated_depsgraph_get(); ev=hi.evaluated_get(dg); a=[];b=[];px=[]
        for s in ob.data.layers["Flow"].current_frame().drawing.strokes:
          for p in s.points:
            q=ob.matrix_world@p.position; m=l2r(rg,r3,q); px.append(abs(m.y-(c.y-36)))
            h=C.scene.ray_cast(dg,ro(rg,r3,m),rv(rg,r3,m)); b.append((h[1]-q).length if h[0] else 9)
            a.append((hi.matrix_world@ev.closest_point_on_mesh(mi@q)[1]-q).length)
        print("%-34s n=%d nearest max %.4f mean %.4f | along-ray max %.4f mean %.4f | px drift %.2f"%(tag,len(a),max(a),np.mean(a),max(b),np.mean(b),max(px)))
    err("addon defaults")
    ts.gpencil_surface_offset=0; err("offset 0"); br.gpencil_settings.active_smooth_factor=0; err("offset 0, smooth 0")
    print("clip",sp.clip_start,sp.clip_end); sp.clip_start=1; sp.clip_end=20; r3.update(); err(" + tight clip")
    sp.clip_start=.01; sp.clip_end=1000; r3.update(); 
    sp.shading.type='WIREFRAME'; err("wireframe shading"); sp.shading.type='SOLID'; sp.shading.show_xray=True; err("xray"); sp.shading.show_xray=False
    ts.gpencil_surface_offset=.0071; err("offset .0071 smooth 0")
    bpy.ops.mesh.primitive_plane_add if 0 else None
    # automerge test
    d=ob.data.layers["Flow"].current_frame().drawing; d.remove_strokes(); ts.use_gpencil_automerge_strokes=True
    for a,b in((0,60),(62,120)): bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=S(lambda t:(c.x-60+a+(b-a)*t,c.y),n=30))
    print("automerge strokes:",len(ob.data.layers["Flow"].current_frame().drawing.strokes))
    ts.use_gpencil_automerge_strokes=False
    d=ob.data.layers["Flow"].current_frame().drawing; d.remove_strokes(); G.set_guide_type(ob,"FLOW")
    bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=S(lambda t:(c.x+30+60*t,c.y+50*t),n=40)); G.set_guide_type(ob,"LOOP")
    bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=S(lambda t:(c.x+90+40*math.cos(6.28*t),c.y-50+40*math.sin(6.28*t)),n=60))
    bpy.ops.object.mode_set(mode='OBJECT')
ob.hide_render=False
sc=C.scene; cd=bpy.data.cameras.new("c"); co=bpy.data.objects.new("c",cd); sc.collection.objects.link(co); co.matrix_world=r3.view_matrix.inverted(); sc.camera=co; cd.lens=50; sc.render.engine='BLENDER_WORKBENCH'; sc.render.resolution_x=700; sc.render.resolution_y=600; sc.render.film_transparent=False
mm=ob.modifiers[0]
for nm,off,order,mir in(("r_2D",0,'2D',0),("r_3D",0,'3D',0),("r_mirror",0,'2D',1)):
    ob.data.stroke_depth_order=order; mm.show_viewport=mm.show_render=bool(mir); sc.render.filepath=W+"/"+nm+".png"; bpy.ops.render.render(write_still=True)
