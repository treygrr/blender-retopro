import bpy, sys, os, time, importlib.util, numpy as np, bmesh
W=os.environ["W"]; sys.path.insert(0,W+"/tests"); from gen import blob
def load(n):
    sp=importlib.util.spec_from_file_location(n,f"{W}/dev/retopro_proto/{n}.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
io=load("mesh_io"); dia=load("diagnose"); C=bpy.context
def clk(l,f):
    t=time.perf_counter(); r=f(); print(f"  {l}: {(time.perf_counter()-t)*1000:.1f} ms", r if isinstance(r,(dict,set,tuple,str,int)) else ''); return r
def read(o): return io.read_object_triangles(o,C.evaluated_depsgraph_get())
print("== fast tri read"); o=blob(io,500); me=o.data; n=len(me.loops)
cv=np.empty(n,np.int32); clk(".corner_vert foreach_get",lambda:me.attributes[".corner_vert"].data.foreach_get("value",cv))
me.calc_loop_triangles(); lt=np.empty(len(me.loop_triangles)*3,np.int32); clk("loop_triangles 'loops'",lambda:me.loop_triangles.foreach_get("loops",lt))
print("== diagnose clean 1M"); clk("analyse",lambda:dia.analyse(*read(o)))
def bm():
    b=bmesh.new(); b.from_mesh(o.data); r=(sum(not e.is_manifold for e in b.edges),); b.free(); return r
clk("bmesh is_manifold equivalent",bm)
print("== diagnose dirty mesh")
s=blob(io,40,"a"); co,t=read(s); co2=np.vstack([co,co+3,[[0,0,9]]]); t2=np.vstack([t[:-7],t+len(co),t[:1]+len(co),[[0,0,1]]]); t2[100]=t2[100][::-1]
print(dia.analyse(co2,t2))
def modeval(ob,typ,**kw):
    m=ob.modifiers.new("x",typ)
    for k,v in kw.items(): setattr(m,k,v)
    me=bpy.data.meshes.new_from_object(ob.evaluated_get(C.evaluated_depsgraph_get())); ob.modifiers.remove(m); return me
print("== voxel / decimate of 1M tris via modifier on evaluated copy")
diag=max(o.dimensions)
for div in (100,200,400):
    me=clk(f"voxel size=dim/{div}",lambda:modeval(o,'REMESH',mode='VOXEL',voxel_size=diag/div)); 
    x=bpy.data.objects.new("v",me); C.collection.objects.link(x); r=dia.analyse(*read(x)); print("     ",{k:r[k] for k in("tris","boundary_edges","nonmanifold_edges","islands")})
me=clk("decimate ratio .1",lambda:modeval(o,'DECIMATE',ratio=.1)); x=bpy.data.objects.new("d",me); C.collection.objects.link(x); r=dia.analyse(*read(x)); print("     ",{k:r[k] for k in("tris","boundary_edges","nonmanifold_edges","islands")})
dm=bpy.data.meshes.new("dirty"); 
dm=io.build_mesh("dirty",co2.astype(np.float32),t2[:-1].astype(np.int32).ravel(),np.arange(0,(len(t2)-1)*3+1,3,dtype=np.int32)); d=bpy.data.objects.new("dirty",dm); C.collection.objects.link(d); C.view_layer.update()
me=clk("voxel on dirty mesh",lambda:modeval(d,'REMESH',mode='VOXEL',voxel_size=.05)); x=bpy.data.objects.new("v",me); C.collection.objects.link(x); print("     ",dia.analyse(*read(x)))
print("== quadriflow")
def qf(ob,**kw):
    bpy.ops.object.select_all(action='DESELECT'); ob.select_set(True); C.view_layer.objects.active=ob
    try: r=bpy.ops.object.quadriflow_remesh(mode='FACES',use_mesh_symmetry=False,**kw)
    except RuntimeError as e: r="ERR "+str(e)
    q=[len(p.vertices) for p in ob.data.polygons]; val=np.bincount(np.bincount(np.array([v for e in ob.data.edges for v in e.vertices]))) if len(q)<1e5 else None
    return f"{r} faces={len(q)} sizes={set(q)} valence4={None if val is None else round(val[4]/val.sum(),3)}"
for n,tf in ((50,1000),(50,1000),(100,2000),(100,5000),(200,5000),(200,20000),(500,5000)):
    b=blob(io,n,"q"); clk(f"tris={len(b.data.polygons)} target={tf}",lambda:qf(b,target_faces=tf,seed=0))
b=blob(io,50,"q"); clk("seed=3",lambda:qf(b,target_faces=1000,seed=3))
clk("dirty mesh",lambda:qf(d,target_faces=1000))
print("== multires / sculpt mode")
bpy.ops.mesh.primitive_cube_add(); c=C.object; m=c.modifiers.new("mr",'MULTIRES')
for _ in range(4): bpy.ops.object.multires_subdivide(modifier="mr",mode='CATMULL_CLARK')
print("  levels",m.levels,m.sculpt_levels,m.render_levels,m.total_levels,"tris",len(read(c)[1]))
m.levels=1; print("  viewport level 1 -> tris",len(read(c)[1]))
m.levels=m.total_levels; print("  forced to total_levels -> tris",len(read(c)[1]))
b=blob(io,50,"s"); 
try:
    print("  sculpt",bpy.ops.object.mode_set(mode='SCULPT'),C.mode); print("  dyntopo",bpy.ops.sculpt.dynamic_topology_toggle(),b.use_dynamic_topology_sculpting); print("  tris in dyntopo",len(read(b)[1])); bpy.ops.object.mode_set(mode='OBJECT'); print("  tris after exit",len(read(b)[1]),C.mode)
except Exception as e: print("  sculpt err",e)
