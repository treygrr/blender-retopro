import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import measure,numpy as np
W=measure.os.path.dirname(measure.__file__)+'/'
def cert(V,F):
    F=np.array(F);n=np.cross(V[F[:,1]]-V[F[:,0]],V[F[:,2]]-V[F[:,0]]);n/=np.linalg.norm(n,axis=1)[:,None]
    E={}
    for f,t in enumerate(F):
        for a,b in ((t[0],t[1]),(t[1],t[2]),(t[2],t[0])): E.setdefault((min(a,b),max(a,b)),[]).append((f,a,b))
    T=np.zeros((len(V),3,3))
    for k,x in E.items():
        if len(x)!=2: continue
        (f,a,b),(g,_,_)=x;e=V[b]-V[a];L=np.linalg.norm(e);u=e/L;c=np.clip(n[f]@n[g],-1,1);s=-1 if np.cross(n[f],n[g])@e>0 else 1
        T[a]+=L*s*np.arccos(c)*np.outer(u,u);T[b]+=L*s*np.arccos(c)*np.outer(u,u)
    w=np.linalg.eigvalsh(T[F].sum(1));w=np.take_along_axis(w,np.argsort(-np.abs(w),1),1);c=np.abs(w[:,0]-w[:,1]);return (c/c.max())**2
for s in ('capsule_8000_unguided','blob_8000_unguided','sphere_unguided','cube_un'):
    try: V,F=measure.obj(W+'out/%s_iso.obj'%s)
    except FileNotFoundError: continue
    w=cert(V,F);print(s,'curvature row weight percentiles 5/25/50/75/95/100:',np.round(np.percentile(w,[5,25,50,75,95,100]),4))
    if s.startswith('blob'):
        U=V.copy();i=np.argmax(V[:,1]);nb=[t for t in F if i in t];U[i]=U[i]*1.25
        w=cert(U,F);print('  same mesh with ONE vertex pulled out 25%:',np.round(np.percentile(w,[5,25,50,75,95,100]),5))
