import sys; W=sys.argv[-1]; sys.path.insert(0,W)
import bpy, numpy as np
bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
C=bpy.context; hi=bpy.data.objects["hi"]; ob=G.find_guides(hi); sc=C.scene; ob.hide_render=False
r3=[a for a in C.window_manager.windows[0].screen.areas if a.type=='VIEW_3D'][0].spaces.active.region_3d
cd=bpy.data.cameras.new("c"); co=bpy.data.objects.new("c",cd); sc.collection.objects.link(co); co.matrix_world=r3.view_matrix.inverted(); sc.camera=co; sc.render.engine='BLENDER_WORKBENCH'; sc.render.resolution_x=700; sc.render.resolution_y=600
def R(n):
    sc.render.filepath=W+"/v_"+n+".png"; bpy.ops.render.render(write_still=True); im=bpy.data.images.load(W+"/v_"+n+".png"); a=np.array(im.pixels[:]).reshape(-1,4); print("RES",n,"blue",int((a[:,2]-a[:,0]>.3).sum()),"orange",int((a[:,0]-a[:,2]>.3).sum())); bpy.data.images.remove(im)
print("frame",sc.frame_current,"mod",[(m.name,m.show_viewport,m.show_render) for m in ob.modifiers]); s=ob.data.layers["Flow"].frames[0].drawing.strokes[1]
p=s.points[5]; print("pt",tuple(p.position),p.radius,p.opacity,tuple(p.vertex_color),"soft",s.softness,"layer op",ob.data.layers["Flow"].opacity, "tint",ob.data.layers["Flow"].tint_factor,"masks",ob.data.layers["Flow"].use_masks, "vl",repr(ob.data.layers["Flow"].viewlayer_render))
R("base")
m=ob.modifiers[0]; m.show_viewport=m.show_render=True; R("mirror"); m.show_viewport=m.show_render=False
ob.data.stroke_depth_order='3D'; R("3D"); ob.data.stroke_depth_order='2D'; ob.show_in_front=True; R("front")
