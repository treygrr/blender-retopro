import bpy,time,random,math,numpy as np
from mathutils import Vector, Matrix, noise
from mathutils.bvhtree import BVHTree
C=bpy.context
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
def build(sub,name):
    # cube-sphere grid ; 6*n*n quads =12 n^2 tris
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=sub); o=C.object; o.name=name
    n=len(o.data.vertices); co=np.empty(n*3,np.float32); o.data.vertices.foreach_get('co',co); co=co.reshape(-1,3)
    co*= (1+0.05*np.sin(8*co[:,:1])*np.cos(9*co[:,1:2])+0.004*np.sin(90*co[:,2:3])*np.sin(80*co[:,:1])); o.data.vertices.foreach_set('co',co.ravel()); o.data.update(); return o
for sub in (8,9):
    o=build(sub,f"hi{sub}"); o.matrix_world=Matrix.Translation((1,2,3))@Matrix.Rotation(.5,4,'X')@Matrix.Scale(2,4)
    C.view_layer.update(); dg=C.evaluated_depsgraph_get()
    print("tris",len(o.data.polygons))
    mi=o.matrix_world.inverted()
    random.seed(1); rays=[]
    for i in range(5000):
        d=Vector([random.gauss(0,1) for _ in range(3)]).normalized(); org=o.matrix_world@(d*4); tgt=o.matrix_world@Vector([random.uniform(-.6,.6) for _ in range(3)]); rays.append((org,(tgt-org).normalized()))
    def bench(n,f):
        t=time.perf_counter(); f(*rays[0]); t1=time.perf_counter()
        h=0; ts=[]
        for r in rays:
            a=time.perf_counter(); h+=bool(f(*r)); ts.append(time.perf_counter()-a)
        ts=np.array(ts)*1e6; print(f"  {n}: first {1e3*(t1-t):.1f} ms, mean {ts.mean():.1f} us, p99 {np.percentile(ts,99):.1f} us, hits {h}/{len(rays)}")
    bench("scene.ray_cast",lambda a,b:C.scene.ray_cast(dg,a,b)[0])
    ev=o.evaluated_get(dg)
    bench("Object.ray_cast(eval)",lambda a,b:ev.ray_cast(mi@a,(mi.to_3x3()@b))[0])
    t=time.perf_counter(); bv=BVHTree.FromObject(o,dg); print("  BVHTree.FromObject build %.0f ms"%(1e3*(time.perf_counter()-t)))
    bench("BVHTree.ray_cast",lambda a,b:bv.ray_cast(mi@a,mi.to_3x3()@b)[0] is not None)
    bench("BVHTree.find_nearest",lambda a,b:bv.find_nearest(mi@(a+b*3))[0] is not None)
    bench("Object.closest_point_on_mesh",lambda a,b:ev.closest_point_on_mesh(mi@(a+b*3))[0])
    # edit mesh -> cache invalidated
    o.data.vertices[0].co.x+=.001; o.data.update(); C.view_layer.update(); dg=C.evaluated_depsgraph_get()
    t=time.perf_counter(); C.scene.ray_cast(dg,*rays[0]); print("  scene.ray_cast after mesh edit %.1f ms"%(1e3*(time.perf_counter()-t)))
    bpy.data.objects.remove(o)
