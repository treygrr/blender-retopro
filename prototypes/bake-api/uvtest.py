import bpy,bmesh,numpy as np,time,os,sys,math
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
W=os.path.dirname(os.path.abspath(__file__))
bpy.ops.wm.open_mainfile(filepath=W+'/scene.blend')
low=bpy.data.objects['Low']
bpy.ops.object.select_all(action='DESELECT'); low.select_set(True); bpy.context.view_layer.objects.active=low
def edit(f):
    bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT'); f(); bpy.ops.object.mode_set(mode='OBJECT')
def newuv(n):
    l=low.data.uv_layers.new(name=n,do_init=False); low.data.uv_layers.active=l; l.active_render=True
def clearseams(): low.data.edges.foreach_set('use_seam',np.zeros(len(low.data.edges),bool))
def seams_from_islands(): bpy.ops.uv.seams_from_islands(mark_seams=True,mark_sharp=False)
def auto_seams(target_dist=math.radians(65),minfaces=24):
    """Region grow with normal cone, merge small, guarantee disk topology (split if euler !=1)."""
    import heapq
    bm=bmesh.new(); bm.from_mesh(low.data); bm.faces.ensure_lookup_table(); bm.normal_update()
    n=len(bm.faces); lab=[-1]*n; N=[f.normal.copy() for f in bm.faces]; A=[f.calc_area() for f in bm.faces]
    cur=0
    cosl=math.cos(target_dist)
    # seeds: farthest-first not needed; take largest-unassigned flattest
    order=sorted(range(n),key=lambda i:max(N[i].angle(g.normal) for e in bm.faces[i].edges for g in e.link_faces))
    sums={}
    for s in order:
        if lab[s]>=0: continue
        axis=N[s]*A[s]; heap=[(0,s)]
        while heap:
            _,i=heapq.heappop(heap)
            if lab[i]>=0 or N[i].dot(axis.normalized())<cosl: continue
            lab[i]=cur; axis+=N[i]*A[i]
            for e in bm.faces[i].edges:
                for g in e.link_faces:
                    if lab[g.index]<0: heapq.heappush(heap,(1-N[g.index].dot(axis.normalized()),g.index))
        sums[cur]=axis; cur+=1
    # merge small regions into neighbour with longest shared border
    while True:
        cnt={}
        for l in lab: cnt[l]=cnt.get(l,0)+1
        small=[(c,l) for l,c in cnt.items() if c<minfaces]
        if not small or len(cnt)==1: break
        l0=min(small)[1]; b={}
        for i in range(n):
            if lab[i]!=l0: continue
            for e in bm.faces[i].edges:
                for g in e.link_faces:
                    if lab[g.index]!=l0: b[lab[g.index]]=b.get(lab[g.index],0)+e.calc_length()
        if not b: break
        t=max(b,key=b.get); lab=[t if l==l0 else l for l in lab]
    # cut non-disk charts: add shortest cuts between boundary loops
    for e in bm.edges: e.seam=len(e.link_faces)==2 and lab[e.link_faces[0].index]!=lab[e.link_faces[1].index]
    import collections
    for l in set(lab):
        while True:
            fs=[bm.faces[i] for i in range(n) if lab[i]==l]; es={e for f in fs for e in f.edges}
            be=[e for e in es if e.seam or len(e.link_faces)<2]
            # boundary components by vertex
            comp={}
            adj=collections.defaultdict(list)
            for e in be: a,b=e.verts; adj[a].append(b); adj[b].append(a)
            k=0
            for v in adj:
                if v in comp: continue
                st=[v]; comp[v]=k
                while st:
                    x=st.pop()
                    for y in adj[x]:
                        if y not in comp: comp[y]=k; st.append(y)
                k+=1
            if k<=1: break
            # multi-source dijkstra from comp 0 to any other comp
            D={v:0 for v in comp if comp[v]==0}; P={}; h=[(0,v.index,v) for v in D]; heapq.heapify(h); end=None
            while h:
                d,_,v=heapq.heappop(h)
                if d>D.get(v,1e9): continue
                if comp.get(v,0)!=0: end=v;break
                for e in v.link_edges:
                    if e not in es or e.seam: continue
                    w=e.other_vert(v); nd=d+e.calc_length()
                    if nd<D.get(w,1e9): D[w]=nd; P[w]=(v,e); heapq.heappush(h,(nd,w.index,w))
            if end is None: break
            while end in P: end2,e=P[end]; e.seam=True; end=end2
    bm.to_mesh(low.data); bm.free(); return len(set(lab))
def metrics(name,res=1024):
    me=low.data; me.calc_loop_triangles(); nt=len(me.loop_triangles)
    tl=np.empty(nt*3,'i4'); me.loop_triangles.foreach_get('loops',tl); tv=np.empty(nt*3,'i4'); me.loop_triangles.foreach_get('vertices',tv)
    uv=np.empty(len(me.loops)*2,'f'); me.uv_layers[name].uv.foreach_get('vector',uv); uv=uv.reshape(-1,2)[tl].reshape(-1,3,2).astype('f8')
    co=np.empty(len(me.vertices)*3,'f'); me.vertices.foreach_get('co',co); p=co.reshape(-1,3)[tv].reshape(-1,3,3).astype('f8')
    e1,e2=p[:,1]-p[:,0],p[:,2]-p[:,0]; n=np.cross(e1,e2); a3=np.linalg.norm(n,axis=1)/2
    x=np.linalg.norm(e1,axis=1); e1n=e1/x[:,None]; u=(e2*e1n).sum(1); v=2*a3/x
    d1,d2=uv[:,1]-uv[:,0],uv[:,2]-uv[:,0]; a2=.5*(d1[:,0]*d2[:,1]-d1[:,1]*d2[:,0])
    J=np.stack([d1/x[:,None],(d2-d1*(u/x)[:,None])/v[:,None]],-1); s=np.linalg.svd(J,compute_uv=False)
    sc=math.sqrt(abs(a2).sum()/a3.sum()); s=s/sc
    aniso=s[:,0]/np.maximum(s[:,1],1e-9); w=a3/a3.sum()
    L2=math.sqrt((w*(s[:,0]**-2+np.maximum(s[:,1],1e-3)**-2)/2).sum())
    # islands via bmesh
    bm=bmesh.new(); bm.from_mesh(me); L=bm.loops.layers.uv[name]; seen=set(); isl=0
    for f in bm.faces:
        if f in seen: continue
        isl+=1; st=[f]; seen.add(f)
        while st:
            q=st.pop()
            for l in q.loops:
                for r in l.edge.link_loops:
                    if r.face in seen: continue
                    if (l[L].uv-r.link_loop_next[L].uv).length<1e-6 and (l.link_loop_next[L].uv-r[L].uv).length<1e-6: seen.add(r.face); st.append(r.face)
    seamlen=0
    for e in bm.edges:
        if len(e.link_loops)==2:
            l,r=e.link_loops
            if (l[L].uv-r.link_loop_next[L].uv).length>1e-6 or (l.link_loop_next[L].uv-r[L].uv).length>1e-6: seamlen+=e.calc_length()
    bm.free()
    cov=np.zeros((res,res),'i4')
    for t in uv*res-.5:
        lo=np.ceil(t.min(0)).astype(int); hi=np.floor(t.max(0)).astype(int)
        if (hi<lo).any(): continue
        X,Y=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1))
        g=lambda a,b:(b[0]-a[0])*(Y-a[1])-(b[1]-a[1])*(X-a[0])
        w0,w1,w2=g(t[0],t[1]),g(t[1],t[2]),g(t[2],t[0])
        ins=((w0>0)&(w1>0)&(w2>0))|((w0<0)&(w1<0)&(w2<0))
        cov[np.clip(Y[ins],0,res-1),np.clip(X[ins],0,res-1)]+=1
    dens=s[:,0]*s[:,1]
    print(f"UV {name:10s} islands={isl:4d} seamlen={seamlen:6.2f} cover={(cov>0).mean()*100:5.1f}% overlap={(cov>1).sum()/max(1,(cov>0).sum())*100:.2f}% flipped={min((a2<0).sum(),(a2>0).sum())} aniso mean={(w*aniso).sum():.3f} p95={np.percentile(aniso,95):.2f} max={aniso.max():.1f} L2stretch={L2:.3f} texelDensityMin/med={np.percentile(dens,1)**.5/np.median(dens)**.5:.2f} px/unit@2K={2048*sc:.0f}",flush=True)
MARGIN=8/2048
def pack(shape='CONCAVE',rot='ANY'):
    bpy.ops.uv.select_all(action='SELECT'); bpy.ops.uv.average_islands_scale(); t=time.time(); bpy.ops.uv.pack_islands(rotate=True,rotate_method=rot,margin_method='FRACTION',margin=MARGIN,shape_method=shape); return time.time()-t
KEEP={'smart66','smart66_ANGL','grow65_ANGL','grow65_MINI','grow80_ANGL'}
if __name__=='__main__':
    while low.data.uv_layers: low.data.uv_layers.remove(low.data.uv_layers[0])
    def run(nm,f,**pk):
        newuv(nm); t=time.time(); R=[]
        edit(lambda:(f(),R.append(time.time()-t),R.append(pack(**pk))))
        print(f'{nm}: unwrap {R[0]:.2f}s pack {R[1]:.2f}s'); metrics(nm)
        if nm not in KEEP: low.data.uv_layers.remove(low.data.uv_layers[nm])
    run('smart66',lambda:bpy.ops.uv.smart_project(angle_limit=math.radians(66)))
    low.data.uv_layers.active=low.data.uv_layers['smart66']; clearseams(); edit(seams_from_islands)
    uw=lambda m:(lambda:bpy.ops.uv.unwrap(method=m,**({'iterations':50} if m[0]=='M' else {})))
    run('smart66_ANGL',uw('ANGLE_BASED'))
    for a in (45,65,80):
        clearseams(); t=time.time(); k=auto_seams(math.radians(a)); print('grow',a,'charts',k,'seams %.2fs'%(time.time()-t))
        for m in ('ANGLE_BASED','CONFORMAL','MINIMUM_STRETCH'): run(f'grow{a}_{m[:4]}',uw(m))
        if a==65:
            for sh in ('CONCAVE','CONVEX','AABB'):
                for r in ('ANY','CARDINAL'): run(f'pk_{sh[:4]}_{r}',uw('ANGLE_BASED'),shape=sh,rot=r)
    bpy.ops.wm.save_as_mainfile(filepath=W+'/uv.blend'); print([u.name for u in low.data.uv_layers])
