import bpy, sys, os, time, importlib.util, numpy as np
W=os.environ["W"]; sys.path.insert(0,W+"/tests"); from gen import blob
sp=importlib.util.spec_from_file_location("io_",f"{W}/dev/retopro_proto/mesh_io.py"); io=importlib.util.module_from_spec(sp); sp.loader.exec_module(io)
def run(n,scale,tf=5000):
    o=blob(io,n,"q"); me=o.data; co=np.empty(len(me.vertices)*3,np.float32); me.vertices.foreach_get("co",co); co*=scale; me.vertices.foreach_set("co",co); me.update()
    e=np.empty(len(me.edges)*2,np.int32); me.edges.foreach_get("vertices",e); c=co.reshape(-1,3); L=np.linalg.norm(c[e[::2]]-c[e[1::2]],axis=1)
    t=time.perf_counter(); r=bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=tf,use_mesh_symmetry=False)
    print(f"QF n={n} tris={4*n*(n-1)} scale={scale} min_edge={L.min():.2e} -> {r} {time.perf_counter()-t:.2f}s faces={len(o.data.polygons)}",flush=True)
    bpy.data.objects.remove(o)
for n,s in ((50,1),(50,.05),(50,.02),(50,.005),(500,1),(500,10)): run(n,s)
