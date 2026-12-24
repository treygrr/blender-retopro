import bpy,numpy as np,hashlib
bpy.ops.mesh.primitive_uv_sphere_add(segments=48,ring_count=24); o=bpy.context.object
bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=500,use_mesh_symmetry=False,seed=0)
c=np.empty(len(o.data.vertices)*3,np.float32); o.data.vertices.foreach_get("co",c); print("DET",len(o.data.polygons),hashlib.md5(c.tobytes()).hexdigest()[:8])
