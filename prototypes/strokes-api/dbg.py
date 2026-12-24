import sys; sys.path.insert(0,sys.argv[-1])
import bpy, gpu, numpy as np, os; gpu.init()
W=sys.argv[-1]; bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
hi=bpy.data.objects["hi"]; ob=G.find_guides(hi); dg=bpy.context.evaluated_depsgraph_get(); ev=hi.evaluated_get(dg); mi=hi.matrix_world.inverted()
print("prefs addons isolated:",len(bpy.context.preferences.addons), bpy.utils.user_resource('CONFIG'))
s=ob.data.layers["Flow"].frames[0].drawing.strokes[2]
print("PTS"," ".join("%d:%.2f/%.3f"%(i,(mi@(ob.matrix_world@p.position)).x,(hi.matrix_world@ev.closest_point_on_mesh(mi@(ob.matrix_world@p.position))[1]-ob.matrix_world@p.position).length) for i,p in enumerate(s.points)))
C=bpy.context; sc=C.scene
w=C.window_manager.windows[0]; ar=[a for a in w.screen.areas if a.type=='VIEW_3D'][0]; rg=[r for r in ar.regions if r.type=='WINDOW'][0]; sp=ar.spaces.active; r3=sp.region_3d
ob.select_set(False); hi.select_set(False)
def shot(name):
    C.view_layer.update(); W2,H2=900,640; off=gpu.types.GPUOffScreen(W2,H2); off.draw_view3d(sc,C.view_layer,sp,rg,r3.view_matrix,r3.window_matrix,do_color_management=True)
    with off.bind(): buf=gpu.state.active_framebuffer_get().read_color(0,0,W2,H2,4,0,'UBYTE')
    buf.dimensions=W2*H2*4; a=np.array(buf,dtype=np.float32)/255; im=bpy.data.images.new(name,W2,H2); im.pixels.foreach_set(a); im.filepath_raw=W+"/"+name+".png"; im.file_format='PNG'; im.save(); q=a.reshape(-1,4); print(name,"blue",int(((q[:,2]-q[:,0])>.35).sum()),"orange",int(((q[:,0]-q[:,2])>.5).sum()))
print("visible",ob.visible_get(),sp.shading.type)
shot("hr1"); ob.hide_render=False; shot("hr0_2D"); ob.data.stroke_depth_order='3D'; shot("hr0_3D")
print("offset 0 z-fight test")
mm=ob.modifiers[0]; mm.show_viewport=True; mm.show_render=True; shot("hr0_mirror"); ob.show_in_front=True; shot("hr0_front")
