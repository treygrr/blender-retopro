import bpy, numpy as np
def blob(io, n, name="blob", noise=.15):
    """Bumpy closed triangle sphere, about 2*n*n*2 tris (n rings, 2n segments), sculpt-like."""
    s=2*n; th=np.pi*np.arange(1,n)/n; ph=2*np.pi*np.arange(s)/s
    t,p=np.meshgrid(th,ph,indexing="ij"); t,p=t.ravel(),p.ravel()
    d=np.stack([np.sin(t)*np.cos(p),np.sin(t)*np.sin(p),np.cos(t)],1); d=np.vstack([d,[0,0,1],[0,0,-1]])
    r=1+noise*np.sin(5*d[:,0])*np.sin(6*d[:,1]+1)*np.cos(4*d[:,2])+.01*np.sin(60*d[:,0])*np.sin(60*d[:,2])
    co=(d*r[:,None]).astype(np.float32)
    i,j=np.meshgrid(np.arange(n-2),np.arange(s),indexing="ij"); i,j=i.ravel(),j.ravel(); k=(j+1)%s
    a,b,c,e=i*s+j,(i+1)*s+j,(i+1)*s+k,i*s+k; N,S=(n-1)*s,(n-1)*s+1; j=np.arange(s); k=(j+1)%s
    f=np.vstack([np.stack([a,b,c],1),np.stack([a,c,e],1),np.stack([np.full(s,N),j,k],1),np.stack([np.full(s,S),(n-2)*s+k,(n-2)*s+j],1)]).astype(np.int32)
    me=io.build_mesh(name,co,f.ravel(),np.arange(0,f.size+1,3,dtype=np.int32)); o=bpy.data.objects.new(name,me)
    bpy.context.collection.objects.link(o); bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o
    return o
