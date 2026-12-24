import sys,os; W=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W)
import bpy, gpu, numpy as np, time, math
gpu.init()
from mathutils import Vector, Matrix
from bpy_extras.view3d_utils import location_3d_to_region_2d as l2r
import retopro_guides as G
C=bpy.context
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=9); hi=C.object; hi.name="hi"
n=len(hi.data.vertices); co=np.empty(n*3,np.float32); hi.data.vertices.foreach_get('co',co); co=co.reshape(-1,3)
co*=(1+0.05*np.sin(8*np.abs(co[:,:1]))*np.cos(9*co[:,1:2])+0.004*np.sin(90*co[:,2:3])*np.cos(80*co[:,:1])); hi.data.vertices.foreach_set('co',co.ravel()); hi.data.update()
hi.matrix_world=Matrix.Translation((3,-1,2))@Matrix.Rotation(.6,4,'Z')@Matrix.Diagonal((2,1.5,2,1)); C.view_layer.update()
w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]
sp=ar.spaces.active; r3=sp.region_3d; r3.view_location=hi.matrix_world.translation; r3.view_distance=8; r3.view_perspective='PERSP'
r3.view_rotation=(hi.matrix_world.to_quaternion()@Matrix.Rotation(math.radians(80),4,'X').to_quaternion()); r3.update()
def S(f,n=60,pr=lambda t:1.0):
    s=[]
    for i in range(n):
        m=f(i/(n-1)); s.append(dict(name="",location=(0,0,0),mouse=m,mouse_event=m,pressure=pr(i/(n-1)),size=10,is_start=i==0,time=i*.01,x_tilt=0,y_tilt=0))
    return s
T0=dict(window=w,area=ar,region=rg)
with C.temp_override(**T0):
    C.view_layer.objects.active=hi; hi.select_set(True); bpy.ops.object.mode_set(mode='SCULPT')
    before={k:getattr(C.tool_settings,k) for k in G.SAVED}
    ob,saved=G.begin_drawing(C,hi,"FLOW")
    print("mode",ob.mode,"brush",C.tool_settings.gpencil_paint.brush.name,"tool",C.workspace.tools.from_space_view3d_mode('PAINT_GREASE_PENCIL').idname,"unproj",C.tool_settings.gpencil_paint.brush.unprojected_size, "off",C.tool_settings.gpencil_surface_offset)
    c=l2r(rg,r3,hi.matrix_world.translation); print("c",c); R=180
    B=lambda s,**k:bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=s,**k)
    B(S(lambda t:(c.x+30+.5*R*t,c.y+.3*R+40*math.sin(6*t)),pr=lambda t:.2+.8*t))   # flow, right side
    B(S(lambda t:(c.x,c.y-.5*R+R*t)))                                              # on the seam
    B(S(lambda t:(c.x+.2*R+3*R*t,c.y-.2*R)))                                        # runs off silhouette
    G.set_guide_type(ob,"LOOP")
    B(S(lambda t:(c.x-.45*R+50*math.cos(2*math.pi*t),c.y+50*math.sin(2*math.pi*t))))
    for l in ob.data.layers: print("layer",l.name,[(len(s.points),s.material_index) for s in l.current_frame().drawing.strokes])
    G.end_drawing(C,hi,saved); print("restored",before=={k:getattr(C.tool_settings,k) for k in G.SAVED},C.object.name,C.object.mode)
def show(tag,ob,**k):
    t=time.perf_counter(); g=G.extract(C,ob,step=.08,**k); print(tag,"%.2fs"%(time.perf_counter()-t))
    for x in g:
        P=x["points"]; d=np.linalg.norm(np.diff(P,axis=0),axis=1); L=np.array([hi.matrix_world.inverted()@Vector(p) for p in P])
        print("  ",x["type"],"closed" if x["closed"] else "open","mirr" if x["mirrored"] else "","n",len(P),"spacing %.3f..%.3f"%(d.min(),d.max()),"str %.2f..%.2f"%(x["strength"].min(),x["strength"].max()),"localX %.2f..%.2f"%(L[:,0].min(),L[:,0].max()))
    return g
a=show("extract",ob); b=show("mirror",ob,mirror='X')
img=os.path.join(W,"view.png")
def shot(name):
    W2,H2=900,640; off=gpu.types.GPUOffScreen(W2,H2); 
    off.draw_view3d(C.scene,C.view_layer,sp,rg,r3.view_matrix,r3.window_matrix,do_color_management=True)
    with off.bind(): buf=gpu.state.active_framebuffer_get().read_color(0,0,W2,H2,4,0,'UBYTE')
    buf.dimensions=W2*H2*4; im=bpy.data.images.get(name) or bpy.data.images.new(name,W2,H2); im.pixels.foreach_set(np.array(buf,dtype=np.float32)/255); im.filepath_raw=os.path.join(W,name+".png"); im.file_format='PNG'; im.save(); print("shot",name)
sp.overlay.show_overlays=True
try:
    ob.modifiers["RetoPro Mirror"].show_viewport=True; C.view_layer.update(); shot("mirrormod"); ob.modifiers["RetoPro Mirror"].show_viewport=False; C.view_layer.update(); shot("order2D"); ob.data.stroke_depth_order='3D'; shot("order3D"); ob.show_in_front=True; shot("infront"); ob.show_in_front=False; ob.data.stroke_depth_order='2D'
except Exception as e: print("shot ERR",repr(e))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(W,"t.blend")); bpy.ops.wm.open_mainfile(filepath=os.path.join(W,"t.blend"))
C=bpy.context; hi=bpy.data.objects["hi"]; ob=G.find_guides(hi); b2=show("after reload",ob,mirror='X')
print("identical after reload",all(np.allclose(x["points"],y["points"]) and x["type"]==y["type"] for x,y in zip(b,b2)) and len(b)==len(b2), "brush kept",G.BRUSH in bpy.data.brushes)
hi.matrix_world=Matrix.Translation((1,1,1))@hi.matrix_world; C.view_layer.update(); b3=G.extract(C,ob,step=.08); print("moves with target",np.allclose(b3[0]["points"],b2[0]["points"]+1,atol=1e-3))
C.scene.frame_set(50); print("at frame 50:",len(G.extract(C,ob,step=.08)))
C.scene.frame_set(0); print("at frame 0 (before key):",len(G.extract(C,ob,step=.08)))
