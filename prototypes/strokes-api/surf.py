import bpy, math, gpu, sys, time, numpy as np
gpu.init()
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree
from bpy_extras.view3d_utils import location_3d_to_region_2d as l2r
C=bpy.context; ts=C.scene.tool_settings
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=9); hi=C.object; hi.name="hi"
n=len(hi.data.vertices); co=np.empty(n*3,np.float32); hi.data.vertices.foreach_get('co',co); co=co.reshape(-1,3)
co*=(1+0.05*np.sin(8*co[:,:1])*np.cos(9*co[:,1:2])+0.004*np.sin(90*co[:,2:3])*np.sin(80*co[:,:1])); hi.data.vertices.foreach_set('co',co.ravel()); hi.data.update()
print("tris",len(hi.data.polygons))
w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]
sp=ar.spaces.active; r3=sp.region_3d; r3.view_location=(0,0,0); r3.view_distance=4; r3.view_perspective='PERSP'; r3.update()
bv=BVHTree.FromObject(hi,C.evaluated_depsgraph_get())
def S(p0,p1,n=40,pr=lambda t:1.0):
    s=[]
    for i in range(n):
        t=i/(n-1); m=(p0[0]+(p1[0]-p0[0])*t,p0[1]+(p1[1]-p0[1])*t)
        s.append(dict(name="",location=(0,0,0),mouse=m,mouse_event=m,pressure=pr(t),size=10,is_start=i==0,time=i*.01,x_tilt=0,y_tilt=0))
    return s
gp=bpy.data.grease_pencils.new("G"); ob=bpy.data.objects.new("G",gp); C.scene.collection.objects.link(ob)
L=gp.layers.new("Flow"); L.frames.new(1); m=bpy.data.materials.new("m"); bpy.data.materials.create_gpencil_data(m); gp.materials.append(m)
ts.gpencil_stroke_placement_view3d='SURFACE'; ts.gpencil_surface_offset=0
def D(): return gp.layers["Flow"].current_frame().drawing
def rep(tag):
    d=D(); P=np.array([tuple(a.vector) for a in d.attributes['position'].data]) if d.attributes.get('position') else np.zeros((0,3))
    print(tag,"strokes",len(d.strokes))
    for i,s in enumerate(d.strokes):
        dist=[bv.find_nearest(p.position)[3] for p in s.points]; sg=[ (Vector(p.position)-bv.find_nearest(p.position)[0]).dot(bv.find_nearest(p.position)[1]) for p in s.points]
        print("   s%d n=%d maxdist=%.5f mean=%.5f signed[%.5f %.5f] r[%.4f %.4f] op[%.2f %.2f] mat=%d cyc=%s bbx=%s"%(i,len(s.points),max(dist),sum(dist)/len(dist),min(sg),max(sg),min(p.radius for p in s.points),max(p.radius for p in s.points),min(p.opacity for p in s.points),max(p.opacity for p in s.points),s.material_index,s.cyclic,[round(v,2) for v in (P[:,0].min(),P[:,0].max())]))
with C.temp_override(window=w,area=ar,region=rg):
    C.view_layer.objects.active=ob; ob.select_set(True)
    bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
    c=l2r(rg,r3,(0,0,0)); R=abs((l2r(rg,r3,r3.view_rotation@Vector((1,0,0)))-c).x); print("center",c,"R",R)
    B=lambda **k:bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',**k)
    t=time.perf_counter()
    B(stroke=S((c.x-.6*R,c.y),(c.x+.6*R,c.y+.2*R),pr=lambda t:t)); rep("center pressure 0..1 t=%.3f"%(time.perf_counter()-t))
    B(stroke=S((c.x,c.y),(c.x+1.6*R,c.y))); rep("across silhouette")
    ts.gpencil_surface_offset=0.02
    B(stroke=S((c.x-.3*R,c.y-.3*R),(c.x+.3*R,c.y-.3*R))); rep("offset .02")
    ts.gpencil_surface_offset=0
    ts.gpencil_paint.use_symmetry_x=True
    n0=len(D().strokes); B(stroke=S((c.x+.1*R,c.y+.3*R),(c.x+.4*R,c.y+.3*R))); print("symmetry_x adds",len(D().strokes)-n0); ts.gpencil_paint.use_symmetry_x=False
    ts.use_gpencil_project_only_selected=True
    hi.select_set(True); B(stroke=S((c.x-.3*R,c.y+.4*R),(c.x+.3*R,c.y+.4*R))); rep("proj sel, hi selected")
    hi.select_set(False); B(stroke=S((c.x-.3*R,c.y+.4*R),(c.x+.3*R,c.y+.4*R))); rep("proj sel, hi NOT selected")
    ts.use_gpencil_project_only_selected=False
    # blocker object
    hi.select_set(True)
    k=len(D().strokes)
    B(stroke=S((c.x-.6*R,c.y+.1*R),(c.x+.6*R,c.y+.3*R)),brush_toggle='ERASE'); rep("after ERASE toggle")
    B(stroke=S((c.x-.6*R,c.y),(c.x+.6*R,c.y+.2*R)),brush_toggle='SMOOTH'); print("smooth ok, mode",ob.mode)
    print("undo:"); 
    try:
        bpy.ops.ed.undo_push(message="a"); n0=len(D().strokes); B(stroke=S((c.x-.3*R,c.y-.5*R),(c.x+.3*R,c.y-.5*R))); bpy.ops.ed.undo_push(message="b"); n1=len(D().strokes)
        print(bpy.ops.ed.undo()); gp=bpy.data.grease_pencils["G"]; print(n0,n1,len(gp.layers["Flow"].current_frame().drawing.strokes)); print(bpy.ops.ed.redo()); gp=bpy.data.grease_pencils["G"]; print("redo",len(gp.layers["Flow"].current_frame().drawing.strokes))
    except Exception as e: print("ERR",e)
