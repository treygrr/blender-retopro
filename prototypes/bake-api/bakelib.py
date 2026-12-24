import bpy, math, time, numpy as np
from mathutils.bvhtree import BVHTree

MARGIN_TYPE='EXTEND'
def fget(coll,attr,n,dtype='f4'):
    a=np.empty(len(coll)*n,dtype); coll.foreach_get(attr,a); return a.reshape(-1,n) if n>1 else a

class LowTris:
    """Triangulated low poly in object space, with corner normals, UVs, tangents."""
    def __init__(s,me,uvname,tangents=False):
        me.calc_loop_triangles()
        s.lt=fget(me.loop_triangles,'loops',3,'i4'); s.vt=fget(me.loop_triangles,'vertices',3,'i4')
        s.P=fget(me.vertices,'co',3)[s.vt].astype('f8')
        s.N=fget(me.corner_normals,'vector',3)[s.lt].astype('f8')
        s.UV=fget(me.uv_layers[uvname].uv,'vector',2)[s.lt].astype('f8')
        if tangents:
            me.calc_tangents(uvmap=uvname)
            s.T=fget(me.loops,'tangent',3)[s.lt].astype('f8'); s.S=fget(me.loops,'bitangent_sign',1)[s.lt[:,0]].astype('f8'); me.free_tangents()

def rasterize(uv,W,H,chunk=4_000_000):
    """texel-centre rasterisation. returns flat pixel index, tri index, barycentrics (n,3)"""
    t=uv*np.array([W,H])-.5
    lo=np.maximum(np.ceil(t.min(1)-1e-6).astype('i8'),0); hi=np.minimum(np.floor(t.max(1)+1e-6).astype('i8'),[W-1,H-1])
    sz=np.maximum(hi-lo+1,0); cnt=sz[:,0]*sz[:,1]; cs=np.cumsum(cnt)
    out=[]; a=0; T=len(uv)
    while a<T:
        b=max(a+1,int(np.searchsorted(cs,(cs[a-1] if a else 0)+chunk,'right')))
        c=cnt[a:b]; tri=np.repeat(np.arange(a,b),c); k=np.arange(c.sum())-np.repeat(np.cumsum(c)-c,c)
        w=sz[tri,0]; x=lo[tri,0]+k%w; y=lo[tri,1]+k//w
        A,B,C=t[tri,0],t[tri,1],t[tri,2]
        d=(B[:,0]-A[:,0])*(C[:,1]-A[:,1])-(C[:,0]-A[:,0])*(B[:,1]-A[:,1]); d=np.where(abs(d)<1e-20,np.nan,d)
        w1=((x-A[:,0])*(C[:,1]-A[:,1])-(C[:,0]-A[:,0])*(y-A[:,1]))/d
        w2=((B[:,0]-A[:,0])*(y-A[:,1])-(x-A[:,0])*(B[:,1]-A[:,1]))/d
        w0=1-w1-w2; ok=(w0>=-1e-6)&(w1>=-1e-6)&(w2>=-1e-6)
        out.append((y[ok]*W+x[ok],tri[ok],np.stack([w0[ok],w1[ok],w2[ok]],1))); a=b
    pix,tri,bc=(np.concatenate(z) for z in zip(*out))
    _,u=np.unique(pix,return_index=True)   # one owner per texel
    return pix[u],tri[u],bc[u]

def lerp(attr,tri,bc): return np.einsum('ij,ijk->ik',bc,attr[tri])
def norm(v): return v/np.maximum(np.linalg.norm(v,axis=1,keepdims=True),1e-20)

def dilate(img,mask,n):
    """frontier dilation, img HxW float, mask HxW bool; modifies in place"""
    H,W=mask.shape; m=np.pad(mask,1).ravel(); g=np.pad(img,1).ravel(); w=W+2
    valid=np.zeros((H+2,W+2),bool); valid[1:-1,1:-1]=True; valid=valid.ravel()
    off=np.array([1,-1,w,-w,w+1,w-1,-w+1,-w-1])
    idx=np.flatnonzero(m); fr=idx
    for _ in range(n):
        c=np.unique((fr[:,None]+off).ravel()); c=c[valid[c]&~m[c]]
        if not len(c): break
        nb=c[:,None]+off; mm=m[nb]; g[c]=(g[nb]*mm).sum(1)/mm.sum(1); m[c]=True; fr=c
    img[:]=g.reshape(H+2,W+2)[1:-1,1:-1]

def auto_cage(low,high,n=20000,seed=0):
    """Signed extents of the high surface about the low, in WORLD units -> (extrusion, max_ray_distance, stats)"""
    t0=time.time(); rng=np.random.default_rng(seed)
    dg=bpy.context.evaluated_depsgraph_get()
    hm=high.matrix_world; lm=low.matrix_world; hme=high.evaluated_get(dg).data
    bvl=BVHTree.FromObject(low,dg)
    co=fget(hme.vertices,'co',3); pick=rng.choice(len(co),min(n,len(co)),replace=False)
    M=np.array(lm.inverted()@hm); q=co[pick]@M[:3,:3].T+M[:3,3]
    lt=LowTris(low.data,low.data.uv_layers.active.name)
    d=np.empty(len(q)); polyN=low.data.polygons
    for i,p in enumerate(q.tolist()):
        c,nn,_,dist=bvl.find_nearest(p); 
        d[i]=dist if (p[0]-c[0])*nn[0]+(p[1]-c[1])*nn[1]+(p[2]-c[2])*nn[2]>=0 else -dist
    s=lm.median_scale; out=max(d.max(),0)*s; inn=max(-d.min(),0)*s
    diag=(np.ptp(q,axis=0)**2).sum()**.5*s
    pad=.002*diag
    ext=out*1.2+pad; ray=ext+inn*1.5+pad
    return ext,ray,dict(out=out,inn=inn,p99=np.percentile(abs(d),99)*s,diag=diag,t=time.time()-t0)

def new_float(name,W,H=None):
    i=bpy.data.images.get(name)
    if i: bpy.data.images.remove(i)
    i=bpy.data.images.new(name,W,H or W,alpha=True,float_buffer=True,is_data=True); i.colorspace_settings.name='Non-Color'; return i

def pixels(img):
    a=np.empty(img.size[0]*img.size[1]*img.channels,'f4'); img.pixels.foreach_get(a); return a.reshape(img.size[1],img.size[0],img.channels)

def target_mat(low):
    m=bpy.data.materials.new('_bake'); m.use_nodes=True; nt=m.node_tree; n=nt.nodes.new('ShaderNodeTexImage'); nt.nodes.active=n
    low.data.materials.clear(); low.data.materials.append(m); return n

def cycles_setup(gpu,samples):
    sc=bpy.context.scene; sc.render.engine='CYCLES'; p=bpy.context.preferences.addons['cycles'].preferences
    if gpu:
        p.compute_device_type='METAL'; p.get_devices()
        for d in p.devices: d.use=d.type=='METAL'
        sc.cycles.device='GPU'
    else: sc.cycles.device='CPU'
    sc.cycles.samples=samples; sc.cycles.use_adaptive_sampling=False; sc.cycles.use_denoising=False

def s2a(low,high,node,img,typ,ext,ray,margin,**k):
    for o in bpy.context.selected_objects: o.select_set(False)
    if high: high.select_set(True)
    low.select_set(True); bpy.context.view_layer.objects.active=low
    node.image=img; node.id_data.nodes.active=node
    return bpy.ops.object.bake(type=typ,use_selected_to_active=bool(high),use_cage=False,cage_extrusion=ext/low.matrix_world.median_scale,max_ray_distance=ray,
        margin=margin,margin_type=MARGIN_TYPE,use_clear=True,target='IMAGE_TEXTURES',save_mode='INTERNAL',**k)

def height_from_position(low,P,mask,uvname):
    """P: HxWx3 world hit positions, mask: HxW hit. returns height HxW in low OBJECT units, valid mask, raster count"""
    H,W=mask.shape; L=LowTris(low.data,uvname); pix,tri,bc=rasterize(L.UV,W,H)
    M=np.array(low.matrix_world.inverted()); p=P.reshape(-1,3)[pix].astype('f8')@M[:3,:3].T+M[:3,3]
    pl=lerp(L.P,tri,bc); n=norm(lerp(L.N,tri,bc)); h=np.einsum('ij,ij->i',p-pl,n); ok=mask.ravel()[pix]
    out=np.zeros(W*H,'f4'); m=np.zeros(W*H,bool); out[pix[ok]]=h[ok]; m[pix[ok]]=True
    lat=np.linalg.norm(p-pl-h[:,None]*n,axis=1)[ok]
    return out.reshape(H,W),m.reshape(H,W),len(pix),lat

def height_raycast(low,high,W,uvname,ext,ray):
    """pure-python BVH baker, world units assumed = object units after matrix"""
    L=LowTris(low.data,uvname); pix,tri,bc=rasterize(L.UV,W,W); p=lerp(L.P,tri,bc); n=norm(lerp(L.N,tri,bc))
    M=np.array(high.matrix_world.inverted()@low.matrix_world); s=low.matrix_world.median_scale
    o=(p+n*(ext/s))@M[:3,:3].T+M[:3,3]; d=norm(-n@M[:3,:3].T); k=np.linalg.norm(M[:3,0])
    dg=bpy.context.evaluated_depsgraph_get(); t=time.time(); bv=BVHTree.FromObject(high,dg); tb=time.time()-t
    t=time.time(); rc=bv.ray_cast; far=ray/s*k; h=np.full(len(o),np.nan)
    for i,(a,b) in enumerate(zip(o.tolist(),d.tolist())):
        r=rc(a,b,far)[3]
        if r is not None: h[i]=ext/s-r/k
    out=np.zeros(W*W,'f4'); m=np.zeros(W*W,bool); ok=~np.isnan(h); out[pix[ok]]=h[ok]; m[pix[ok]]=True
    return out.reshape(W,W),m.reshape(W,W),tb,time.time()-t,len(o)

def bilinear(img,uv):
    H,W=img.shape[:2]; x=np.clip(uv[:,0]*W-.5,0,W-1.001); y=np.clip(uv[:,1]*H-.5,0,H-1.001); x0=x.astype(int); y0=y.astype(int); fx=x-x0; fy=y-y0
    if img.ndim==3: fx=fx[:,None]; fy=fy[:,None]
    return (img[y0,x0]*(1-fx)+img[y0,x0+1]*fx)*(1-fy)+(img[y0+1,x0]*(1-fx)+img[y0+1,x0+1]*fx)*fy

class Truth:
    """random points on low -> true height & true smooth high normal by float raycast"""
    def __init__(s,low,high,uvname,ext,ray,n=60000,seed=1):
        s.L=L=LowTris(low.data,uvname,True); rng=np.random.default_rng(seed)
        a=np.linalg.norm(np.cross(L.P[:,1]-L.P[:,0],L.P[:,2]-L.P[:,0]),axis=1); s.tri=rng.choice(len(a),n,p=a/a.sum())
        r=rng.random((n,2)); f=r.sum(1)>1; r[f]=1-r[f]; s.bc=np.stack([1-r.sum(1),r[:,0],r[:,1]],1)
        p=lerp(L.P,s.tri,s.bc); s.n=norm(lerp(L.N,s.tri,s.bc)); s.uv=lerp(L.UV,s.tri,s.bc)
        dg=bpy.context.evaluated_depsgraph_get(); bv=BVHTree.FromObject(high,dg); hme=high.data
        M=np.array(high.matrix_world.inverted()@low.matrix_world); k=np.linalg.norm(M[:3,0]); sc=low.matrix_world.median_scale
        o=(p+s.n*(ext/sc))@M[:3,:3].T+M[:3,3]; d=norm(-s.n@M[:3,:3].T)
        s.h=np.full(n,np.nan); fi=np.zeros(n,int); q=np.zeros((n,3))
        for i in range(n):
            c,_,j,r_=bv.ray_cast(o[i].tolist(),d[i].tolist(),ray/sc*k)
            if c: s.h[i]=ext/sc-r_/k; fi[i]=j; q[i]=c
        s.ok=~np.isnan(s.h)
        # smooth normal at hit: BVH index = polygon index? FromObject returns looptri->poly index; use inverse-distance bary on quad corners
        vn=fget(hme.vertex_normals,'vector',3); co=fget(hme.vertices,'co',3); nl=np.empty(len(hme.polygons)*4,'i4'); hme.polygons.foreach_get('vertices',nl); quad=nl.reshape(-1,4)[fi]
        w=1/np.maximum(np.linalg.norm(co[quad]-q[:,None],axis=2),1e-9)**2; w/=w.sum(1,keepdims=True)
        s.hn=norm(norm(np.einsum('ij,ijk->ik',w,vn[quad]))@np.linalg.inv(M[:3,:3]).T)
    def height(s,img): 
        e=abs(bilinear(img,s.uv)-s.h)[s.ok]; return dict(mean=e.mean(),p95=np.percentile(e,95),p99=np.percentile(e,99),max=e.max())
    def normal(s,img):
        c=bilinear(img[...,:3],s.uv)*2-1; T=lerp(s.L.T,s.tri,s.bc); N=lerp(s.L.N,s.tri,s.bc); B=s.L.S[s.tri][:,None]*np.cross(N,T)
        n=norm(c[:,:1]*T+c[:,1:2]*B+c[:,2:3]*N); a=np.degrees(np.arccos(np.clip((n*s.hn).sum(1),-1,1)))[s.ok]
        b=np.degrees(np.arccos(np.clip((s.n*s.hn).sum(1),-1,1)))[s.ok]
        return dict(mean=round(a.mean(),2),med=round(np.median(a),2),p95=round(np.percentile(a,95),2),p99=round(np.percentile(a,99),2),nomap=round(b.mean(),2))
