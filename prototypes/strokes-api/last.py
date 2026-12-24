import sys; W=sys.argv[-1]; sys.path.insert(0,W)
import bpy, gpu, numpy as np; gpu.init()
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d as l2r
bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
C=bpy.context; hi=bpy.data.objects["hi"]; w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]; r3=ar.spaces.active.region_3d
# occluder between camera and sculpt, NOT selected
cam=r3.view_matrix.inverted().translation; ctr=hi.matrix_world.translation
bpy.ops.mesh.primitive_plane_add(size=6,location=ctr+(cam-ctr)*.45,rotation=r3.view_rotation.to_euler()); pl=C.object
with C.temp_override(window=w,area=ar,region=rg):
    ob,sv=G.begin_drawing(C,hi,"FLOW"); c=l2r(rg,r3,ctr); ts=C.scene.tool_settings
    def st(y,x0=30): 
        s=[]
        for i in range(60): m=(c.x+x0+80*i/59,c.y+y); s.append(dict(name="",location=(0,0,0),mouse=m,mouse_event=m,pressure=1,size=10,is_start=i==0,time=i*.01,x_tilt=0,y_tilt=0))
        return s
    dr=lambda:ob.data.layers["Flow"].current_frame().drawing
    def last():
        ev=hi.evaluated_get(C.evaluated_depsgraph_get()); mi=hi.matrix_world.inverted()
        return "%.4f"%max((hi.matrix_world@ev.closest_point_on_mesh(mi@(ob.matrix_world@p.position))[1]-ob.matrix_world@p.position).length for p in dr().strokes[-1].points)
    dr().remove_strokes(); B=lambda s,**k:bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT',stroke=s,**k)
    B(st(-20)); print("L unselected occluder, project-only-selected ON: maxdist",last())
    ts.use_gpencil_project_only_selected=False; B(st(-20)); print("L same, OFF: maxdist",last()); ts.use_gpencil_project_only_selected=True
    pl.hide_set(True); dr().remove_strokes()
    for i in range(3): B(st(-20)); print("L stacked stroke",i,last())
    print("L before erase",[len(s.points) for s in dr().strokes]); B(st(-20,50)[:20],brush_toggle='ERASE'); print("L after ctrl-erase",[len(s.points) for s in dr().strokes])
    print("L hidden strokes",[s.hide_stroke for s in dr().strokes],"soft",[s.softness for s in dr().strokes]); G.end_drawing(C,hi,sv); print("L end",C.object.name,C.object.mode)
