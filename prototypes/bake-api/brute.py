import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
bpy.ops.wm.open_mainfile(filepath=W0+'/uv.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
print('obj',low.matrix_world,low.dimensions,high.dimensions)
me=high.data; me.calc_loop_triangles(); V=fget(me.vertices,'co',3).astype('f8')[fget(me.loop_triangles,'vertices',3,'i4')]
E1=V[:,1]-V[:,0]; E2=V[:,2]-V[:,0]
def brute(o,d):
    p=np.cross(d,E2); det=(E1*p).sum(1); inv=1/np.where(abs(det)<1e-18,np.inf,det); s=o-V[:,0]; u=(s*p).sum(1)*inv; q=np.cross(s,E1); v=(q@d)*inv; t=(E2*q).sum(1)*inv
    ok=(u>=-1e-7)&(v>=-1e-7)&(u+v<=1+1e-7)&(t>0)&(abs(det)>1e-18); return np.sort(t[ok])
dg=bpy.context.evaluated_depsgraph_get(); bv=BVHTree.FromObject(high,dg); bl=BVHTree.FromPolygons([v.co[:] for v in me.vertices],[p.vertices[:] for p in me.polygons]) 
L=LowTris(low.data,'grow65_ANGL'); rng=np.random.default_rng(3); tri=rng.integers(0,len(L.P),400); bc=np.full((400,3),1/3); p=lerp(L.P,tri,bc); n=norm(lerp(L.N,tri,bc))
for ex in (.125,.5,1.0):
    bad=0;bad2=0;multi=0;w=[]
    for i in range(400):
        o=p[i]+n[i]*ex; t=brute(o,-n[i]); r=bv.ray_cast(o.tolist(),(-n[i]).tolist())[3]; r2=bl.ray_cast(o.tolist(),(-n[i]).tolist())[3]
        multi+=(len(t)>0 and abs(ex-t[0])>.15); b=abs((r or 1e9)-t[0])>1e-4; bad+=b; bad2+=abs((r2 or 1e9)-t[0])>1e-4
        if b and len(w)<4: w.append((t[:5].round(4).tolist(),r,r2))
    print('ext',ex,'first true hit far from low',multi,'FromObject mismatches brute',bad,'FromPolygons mismatches',bad2,w,flush=True)
