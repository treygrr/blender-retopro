import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import measure,subprocess,numpy as np
W=measure.os.path.dirname(measure.__file__)+'/'
for q in (1500,6000):
    subprocess.run([W+'ar_base',W+'scenes/cube.obj',W+'out/cube_%d'%q,str(q),'0','0','60'],capture_output=True)
    V,F=measure.obj(W+'out/cube_%d_quad.obj'%q); E,st,_=measure.quadstats(V,F); e=np.array(list(E));h=np.median(np.linalg.norm(V[e[:,0]]-V[e[:,1]],axis=1))
    IV,IF=measure.obj(W+'out/cube_%d_iso.obj'%q)
    # distance from points on the 12 true cube edges to the nearest output vertex-chain, using closest output edge
    P=[];g=np.linspace(-.9,.9,41)
    for a in range(3):
        for s in (-1,1):
            for t in (-1,1):
                for x in g: p=[0,0,0];p[a]=x;p[(a+1)%3]=s;p[(a+2)%3]=t;P.append(p)
    P=np.array(P);
    def cover(V,E):
        a=V[E[:,0]];D=V[E[:,1]]-a;r=[]
        for p in P: s=np.clip(((p-a)*D).sum(1)/np.maximum((D*D).sum(1),1e-20),0,1);r.append(np.linalg.norm(a+D*s[:,None]-p,axis=1).min())
        return np.array(r)
    r=cover(V,e); ie=np.array([(f[i],f[(i+1)%3]) for f in IF for i in range(3)]); ri=cover(IV,ie)
    print('quads',q,'h=%.3f'%h,'cube-edge distance to nearest output edge: median %.4f (%.2f h) max %.4f (%.2f h); iso mesh median %.5f'%(np.median(r),np.median(r)/h,r.max(),r.max()/h,np.median(ri)),st)
