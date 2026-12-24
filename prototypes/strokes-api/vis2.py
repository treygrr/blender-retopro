import sys; W=sys.argv[-1]
import bpy, numpy as np
C=bpy.context; sc=C.scene
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
bpy.ops.object.camera_add(location=(0,-6,0),rotation=(1.5708,0,0)); sc.camera=C.object; sc.render.resolution_x=300; sc.render.resolution_y=300
bpy.ops.object.grease_pencil_add(type='MONKEY'); ob=C.object
def R(n):
    sc.render.filepath=W+"/v_"+n+".png"; bpy.ops.render.render(write_still=True); im=bpy.data.images.load(W+"/v_"+n+".png"); a=np.array(im.pixels[:]).reshape(-1,4); print("RES",n,"std",round(float(a[:,:3].std()),4)); bpy.data.images.remove(im)
for e in('BLENDER_WORKBENCH','BLENDER_EEVEE'):
    sc.render.engine=e; R("m_"+e)
print("RES vl",[(p.identifier,getattr(C.view_layer,p.identifier)) for p in C.view_layer.bl_rna.properties if 'pencil' in p.identifier.lower()])
d=ob.data.layers[0].frames[0].drawing
print("RES monkey stroke",len(d.strokes),d.strokes[0].softness,d.strokes[0].points[0].radius,d.strokes[0].points[0].opacity,[ (m.name,m.grease_pencil.show_stroke) for m in ob.data.materials])
