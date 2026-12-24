import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
import uvtest as U
# magnitude of the FromPolygons/FromObject difference
high=bpy.data.objects['High']; me=high.data; dg=bpy.context.evaluated_depsgraph_get(); bv=BVHTree.FromObject(high,dg); bl=BVHTree.FromPolygons([v.co[:] for v in me.vertices],[p.vertices[:] for p in me.polygons])
D=[]
for v in list(me.vertices)[::4000]:
    n=v.normal; o=v.co+n*.1+n.orthogonal()*.001; a=bv.ray_cast(o,-n)[3]; b=bl.ray_cast(o,-n)[3]
    if a and b: D.append(abs(a-b))
print('FromPolygons vs FromObject |d| max %.3g mean %.3g'%(max(D),sum(D)/len(D)))
bpy.ops.wm.read_factory_settings(use_empty=True)
objs=[]
for x in (-.33,.33):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32,radius=.3,location=(x,0,.9)); o=bpy.context.object; o.scale=(1,1,3); objs.append(o)
bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32,radius=.75,location=(0,0,-.1)); objs.append(bpy.context.object)
for o in objs: o.select_set(True)
bpy.ops.object.join(); o=bpy.context.object; o.name='High'; bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
def app(n,t,**k):
    m=o.modifiers.new(n,t); [setattr(m,a,b) for a,b in k.items()]; bpy.ops.object.modifier_apply(modifier=n)
app('r','REMESH',mode='VOXEL',voxel_size=.025); app('s','SMOOTH',iterations=5); app('u','SUBSURF',levels=2)
t=bpy.data.textures.new('n','CLOUDS'); t.noise_scale=.08; app('d','DISPLACE',texture=t,strength=.03); bpy.ops.object.shade_smooth()
bpy.ops.object.duplicate(); low=bpy.context.object; low.name='Low'; low.data.name='Low'; print(bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=2000,use_mesh_symmetry=False)); low=bpy.context.object
high=o; m=low.modifiers.new('sw','SHRINKWRAP'); m.target=high; bpy.ops.object.modifier_apply(modifier='sw'); bpy.ops.object.shade_smooth()
print('high',len(high.data.polygons),'low',len(low.data.polygons))
U.low=low; print('charts',U.auto_seams(math.radians(65)))
low.data.uv_layers.new(name='UV',do_init=False); U.edit(lambda:(bpy.ops.uv.unwrap(method='ANGLE_BASED'),U.pack())); U.metrics('UV')
bpy.ops.wm.save_as_mainfile(filepath=W0+'/gap.blend')
ext,ray,st=auto_cage(low,high); print('AUTO',ext,ray,st)
# nearest-of-two-directions caster from the low surface as reference
L=LowTris(low.data,'UV'); pix,tri,bc=rasterize(L.UV,1024,1024); p=lerp(L.P,tri,bc); n=norm(lerp(L.N,tri,bc)); bv=BVHTree.FromObject(high,bpy.context.evaluated_depsgraph_get())
def bidir(far):
    h=np.full(len(p),np.nan); t=time.time()
    for i,(a,d) in enumerate(zip(p.tolist(),n.tolist())):
        r=bv.ray_cast(a,d,far); s=bv.ray_cast(a,(-d[0],-d[1],-d[2]),far); f,g=r[3],s[3]
        # accept only front-facing hits
        if f is not None and r[1].dot(d)<0: f=None
        if g is not None and s[1].dot(d)<0: g=None
        if f is not None and (g is None or f<=g): h[i]=f
        elif g is not None: h[i]=-g
    return h,time.time()-t
hb,tb=bidir(ray); print('BIDIR %.2fs rays %d miss %.3f%% range %.4f %.4f'%(tb,2*len(p),np.isnan(hb).mean()*100,np.nanmin(hb),np.nanmax(hb)))
node=target_mat(low); cycles_setup(False,1)
for e,r in ((ext,ray),(.02,.04),(.05,.1),(.1,.2),(.2,.4),(.5,1.)):
    P=new_float('P',1024); s2a(low,high,node,P,'POSITION',e,r,0); a=pixels(P); h,m,k,_=height_from_position(low,a[...,:3],a[...,3]>.5,'UV'); q=h.ravel()[pix]; mm=m.ravel()[pix]
    print('ext %.3f ray %.3f miss %.3f%% wrong(|h-bidir|>.01) %.3f%% maxh %.3f'%(e,r,(1-mm.mean())*100,(abs(q-hb)[mm&~np.isnan(hb)]>.01).mean()*100,abs(q[mm]).max()))
