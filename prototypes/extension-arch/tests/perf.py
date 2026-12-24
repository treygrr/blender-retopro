import bpy, sys, os, time, importlib.util, numpy as np
W=os.environ["W"]
def load(n):
    sp=importlib.util.spec_from_file_location(n,f"{W}/dev/retopro_proto/{n}.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
io=load("mesh_io"); sys.path.insert(0,W+"/tests"); from gen import blob
def T(label,f,n=3):
    b=9e9
    for _ in range(n):
        t=time.perf_counter(); r=f(); b=min(b,time.perf_counter()-t)
    print(f"  {label:52s} {b*1000:9.1f} ms"); return r
for n in (500,1000):
    for o in list(bpy.data.objects): bpy.data.objects.remove(o)
    bpy.ops.outliner.orphans_purge(do_recursive=True)
    o=blob(io,n); me=o.data
    dg=bpy.context.evaluated_depsgraph_get(); me.calc_loop_triangles()
    nv,nt=len(me.vertices),len(me.loop_triangles); print(f"MESH verts {nv} tris {nt}")
    a=np.empty(nv*3,np.float32); a64=np.empty(nv*3,np.float64); tri=np.empty(nt*3,np.int32)
    T("vertices.foreach_get co float32",lambda:me.vertices.foreach_get("co",a))
    T("vertices.foreach_get co float64",lambda:me.vertices.foreach_get("co",a64))
    T("attributes['position'].foreach_get vector",lambda:me.attributes["position"].data.foreach_get("vector",a))
    T("loop_triangles.foreach_get vertices",lambda:me.loop_triangles.foreach_get("vertices",tri))
    if nt<1.5e6: T("list comprehension over verts (anti-pattern)",lambda:[v.co[:] for v in me.vertices],1)
    co,tr=T("read_object_triangles (eval+world)",lambda:io.read_object_triangles(o,dg))
    p=f"{W}/out/perf.rpm"; off=np.arange(0,tr.size+1,3,dtype=np.int32)
    T("write_rpm",lambda:io.write_rpm(p,co,tr,off)); print("  file MB",round(os.path.getsize(p)/1e6,1))
    r=T("read_rpm + validation",lambda:io.read_rpm(p))
    def bm(): m=io.build_mesh("t",*r,matrix_world=o.matrix_world); bpy.data.meshes.remove(m)
    T("build_mesh foreach_set (incl validate)",bm)
    def fp(arrs):
        def f(): m=bpy.data.meshes.new("t"); m.from_pydata(*arrs); bpy.data.meshes.remove(m)
        return f
    T("from_pydata numpy arrays",fp((r[0],np.empty((0,2),np.int32),r[1].reshape(-1,3))))
    if nt<1.5e6:
        lv,lt=r[0].tolist(),r[1].reshape(-1,3).tolist(); T("from_pydata python lists",fp((lv,[],lt)),1)
