import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import measure,subprocess,numpy as np
W=measure.os.path.dirname(measure.__file__)+'/'
def areas(fn):
    V,F=measure.obj(fn);A=np.array([.5*np.linalg.norm(np.cross(V[f[2]]-V[f[0]],V[f[-1]]-V[f[1]])) for f in F]);C=np.array([V[f].mean(0) for f in F]);return V,F,A,C
print('scene mult | asked edge ratio out/in | got edge ratio (median sqrt area) | iso-mesh ratio | faces irr sing open nonquad ar95 sj05')
for scene,c,R in (('sphere',(1,0,0),.6),('plane',(0,0,0),.45),('blob',(1,0,.1),.55),('capsule',(0,0,2.1),1.3)):
  for q in (3000,8000):
    for m in (.7,.5,.35,.25,2):
     for cf in (0,1):
       out=W+'out/den_%s_%g'%(scene,m)
       p=subprocess.run([W+'ar_proto',W+'scenes/%s.obj'%scene,'-',out,'quads=%d'%q,'sizing=%g,%g,%g,%g,%g'%(*c,R,m),'conf=%d'%cf],capture_output=True,text=True)
       if p.returncode: print(scene,q,m,'FAIL',p.stderr[-200:]);continue
       V,F,A,C=areas(out+'_quad.obj');d=np.linalg.norm(C-np.array(c),axis=1);r=np.median(np.sqrt(A[d<.7*R]))/np.median(np.sqrt(A[d>1.3*R]))
       IV,IF,IA,IC=areas(out+'_iso.obj');di=np.linalg.norm(IC-np.array(c),axis=1);ri=np.median(np.sqrt(IA[di<.7*R]))/np.median(np.sqrt(IA[di>1.3*R]))
       E,st,_=measure.quadstats(V,F);print('%-8s q%-5d x%-4g conf=%d -> got %.2f  iso %.2f | %5d %3d %s %3d %2d %.2f %.2f'%(scene,q,m,cf,r,ri,st['faces'],st['irr'],p.stdout.split('singular=')[1].strip(),st['open'],st['nonquad'],st['ar95'],st['sj05']))
