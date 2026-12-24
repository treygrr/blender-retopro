import bpy, bmesh, sys, os, json
from mathutils.bvhtree import BVHTree
a=sys.argv[sys.argv.index('--')+1:]
def load(p):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=p,forward_axis='Y',up_axis='Z',validate_meshes=False)
    bm=bmesh.new(); bm.from_mesh(bpy.context.selected_objects[0].data); bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table(); return bm
def bb(bm): return [f(v.co[i] for v in bm.verts) for i in range(3) for f in(min,max)]
def comps(bm):
    seen=set(); n=0
    for v in bm.verts:
        if v in seen: continue
        n+=1; st=[v]; seen.add(v)
        while st:
            for e in st.pop().link_edges:
                for w in e.verts:
                    if w not in seen: seen.add(w); st.append(w)
    return n
cache={}
for pair in a:
    src,out=pair.split(',')
    if src not in cache:
        s=load(src); cache={src:(BVHTree.FromBMesh(s),bb(s),comps(s),sum(e.is_boundary for e in s.edges))}; s.free()
    tree,sb,sc,sbd=cache[src]
    bm=load(out)
    c={}
    for f in bm.faces: c[len(f.verts)]=c.get(len(f.verts),0)+1
    diag=sum((sb[2*i+1]-sb[2*i])**2 for i in range(3))**.5
    b=bb(bm)
    d=sorted(tree.find_nearest(v.co)[3] for v in bm.verts)
    dc=sorted(tree.find_nearest(f.calc_center_median())[3] for f in bm.faces)
    flip=0
    for f in bm.faces:
        n=tree.find_nearest(f.calc_center_median())[1]
        flip+= f.normal.dot(n)<0
    inner=[v for v in bm.verts if not v.is_boundary and v.is_manifold]
    val={}
    for v in inner: val[len(v.link_edges)]=val.get(len(v.link_edges),0)+1
    asp=sorted(max(e.calc_length() for e in f.edges)/max(1e-12,min(e.calc_length() for e in f.edges)) for f in bm.faces)
    faces=len(bm.faces)
    print('CHECK',json.dumps(dict(out=os.path.basename(out),faces=faces,quad=c.get(4,0),tri=c.get(3,0),ngon=sum(n for k,n in c.items() if k>4),
      quad_pct=round(100*c.get(4,0)/faces,1),nm_edges=sum(len(e.link_faces)>2 for e in bm.edges),wire=sum(e.is_wire for e in bm.edges),
      boundary=sum(e.is_boundary for e in bm.edges),src_boundary=sbd,islands=comps(bm),src_islands=sc,
      irregular=sum(n for k,n in val.items() if k!=4),irr_pct=round(100*sum(n for k,n in val.items() if k!=4)/max(1,len(inner)),1),valence=dict(sorted(val.items())),
      bbox_err_pct=round(100*max(abs(x-y) for x,y in zip(b,sb))/diag,3),
      vdist_max_pct=round(100*d[-1]/diag,3),fdist_mean_pct=round(100*sum(dc)/len(dc)/diag,3),flipped=flip,aspect_med=round(asp[len(asp)//2],2),aspect_p95=round(asp[int(len(asp)*.95)],2))))
    bm.free()
