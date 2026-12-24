import bpy, bmesh, numpy as np, struct, os, time, math, random
D=os.path.join(os.path.dirname(os.path.abspath(__file__)),"mesh"); os.makedirs(D,exist_ok=True)
def save(name,co,off,cv):
    co=np.asarray(co,np.float32).ravel(); off=np.asarray(off,np.uint32); cv=np.asarray(cv,np.uint32)
    with open(f"{D}/{name}.rpm","wb") as f:
        f.write(struct.pack("<4sIIIQQQ",b"RPM1",1,0,0,len(co)//3,len(off)-1,len(cv))); f.write(co.tobytes()); f.write(off.tobytes()); f.write(cv.tobytes())
    print(name,"v",len(co)//3,"f",len(off)-1)
def arr(me):
    t=time.time(); n=len(me.vertices); co=np.empty(n*3,np.float32); me.vertices.foreach_get("co",co)
    me.calc_loop_triangles(); k=len(me.loop_triangles); tv=np.empty(k*3,np.int32); me.loop_triangles.foreach_get("vertices",tv)
    return co.reshape(-1,3),tv.reshape(-1,3),time.time()-t
def tris(name,co,t): save(name,co,np.arange(0,len(t)*3+1,3),np.asarray(t).ravel())
def mk(build,mods=()):
    me=bpy.data.meshes.new("m"); bm=bmesh.new(); build(bm); bm.to_mesh(me); bm.free(); ob=bpy.data.objects.new("o",me); bpy.context.collection.objects.link(ob)
    for typ,kw in mods:
        m=ob.modifiers.new("x",typ)
        for k,v in kw.items(): setattr(m,k,v)
    dg=bpy.context.evaluated_depsgraph_get(); return bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
monk=lambda bm: bmesh.ops.create_monkey(bm)
SS=lambda n:("SUBSURF",dict(levels=n,render_levels=n)); 
c,t,_=arr(mk(monk,[SS(2)])); tris("monkey",c,t); M=(c,t)          # 3 islands, open eyes
c,t,_=arr(mk(monk,[("REMESH",dict(mode="VOXEL",voxel_size=0.03))])); tris("monkey_vox",c,t); MV=(c,t)
c,t,_=arr(mk(lambda bm:bmesh.ops.create_icosphere(bm,subdivisions=6,radius=1))); tris("ico",c,t); I=(c,t)
c,t,_=arr(mk(lambda bm:bmesh.ops.create_cube(bm,size=2),[("SUBSURF",dict(levels=5,render_levels=5,subdivision_type="SIMPLE"))])); tris("cube",c,t)
c,t,_=arr(mk(lambda bm:bmesh.ops.create_grid(bm,x_segments=100,y_segments=100,size=1))); c=c.copy(); c[:,2]=.2*np.sin(4*c[:,0])*np.cos(3*c[:,1]); tris("grid_open",c,t); G=(c,t)
# failures
c,t=I; tris("nonman_fin",np.vstack([c,[[0,0,3]]]),np.vstack([t,[[t[0][0],t[0][1],len(c)]]]))
rng=np.random.default_rng(1); t2=t.copy(); fl=rng.random(len(t))<.3; t2[fl]=t2[fl][:,::-1]; tris("flipped30",c,t2)
tris("soup",c[t].reshape(-1,3),np.arange(len(t)*3).reshape(-1,3))
tris("dupfaces",c,np.vstack([t,t[:2000]]))
tris("degenerate",c,np.vstack([t,np.c_[t[:500,0],t[:500,0],t[:500,1]]]))
cn=c.copy(); cn[5]=np.nan; tris("nan",cn,t)
tb=t.copy(); tb[7,1]=9999999; tris("badindex",c,tb)
tris("holes",c,t[rng.random(len(t))>.05])
tris("one_tri",c[t[0]],[[0,1,2]])
tris("empty",np.zeros((0,3)),np.zeros((0,3),int))
s=mk(lambda bm:bmesh.ops.create_icosphere(bm,subdivisions=2,radius=1)); sc,st,_=arr(s)
C=[c];T=[t];n=len(c)
for i in range(300): C.append(sc*.01+rng.random(3)*3+2);T.append(st+n);n+=len(sc)
tris("tiny_islands",np.vstack(C),np.vstack(T))
mc,mt=MV; tris("tiny_scale",mc*1e-4,mt); tris("huge_scale",mc*1e4,mt); tris("offset",mc+np.array([1e4,0,0]),mt)
# thin plate, two close sheets, closed
c,t,_=arr(mk(lambda bm:bmesh.ops.create_cube(bm,size=2),[("SUBSURF",dict(levels=6,render_levels=6,subdivision_type="SIMPLE"))])); c=c.copy(); c[:,2]*=.01; tris("thin",c,t)
# large sculpt-like
for name,lv in(("sculpt_1M",3),("sculpt_4M",4)):
    me=mk(monk,[("REMESH",dict(mode="VOXEL",voxel_size=0.02)),SS(lv)]); c,t,dt=arr(me); c=c.copy(); c*= (1+.01*np.sin(40*c[:,[0]])*np.sin(37*c[:,[1]])*np.sin(43*c[:,[2]])); tris(name,c,t); print("extract s",dt)
