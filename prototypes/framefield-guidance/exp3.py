import sys,json; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import measure,subprocess,numpy as np
from concurrent.futures import ThreadPoolExecutor
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/'
jobs=[]
for scene,sf in (('capsule','capsule'),('sphere','sphere'),('blob','blob'),('capsule','capsule_loop'),('blob','blob_loop')):
  for q in (1000,1500,2200,3300,5000,7500,11000):
    for ad,an in ((0,0),(1,1),(.5,0)):
      loop=sf.endswith('loop'); base=['quads=%d'%q,'adapt=%g'%ad,'aniso=%g'%an]
      V=[('unguided',None),('guided_b0',['weight=10','boost=0']),('guided_b3',['weight=10','boost=3']),('guided_b10',['weight=10','boost=10'])]
      if loop: V+=[('softiso_b3',['weight=10','boost=3','mode=1','loopw=10'])]
      for n,x in V: jobs.append((sf,n,scene,q,ad,an,base+(x or []),x is not None))
def one(i):
    sf,n,scene,q,ad,an,args,use=jobs[i]; out=W+'out/r%04d'%i
    try: p=subprocess.run([W+'ar_proto',W+'scenes/%s.obj'%scene,W+'scenes/%s.strokes'%sf if use else '-',out]+args,capture_output=True,text=True,timeout=300)
    except subprocess.TimeoutExpired: return dict(sf=sf,v=n,q=q,ad=ad,an=an,fail='timeout')
    if p.returncode: return dict(sf=sf,v=n,q=q,ad=ad,an=an,fail=p.returncode)
    r=measure.run(out,W+'scenes/%s.strokes'%sf); r.update(sf=sf,v=n,q=q,ad=ad,an=an,sing=int(p.stdout.split('singular=')[1])); return r
with ThreadPoolExecutor(8) as ex: R=list(ex.map(one,range(len(jobs))))
json.dump(R,open(W+'exp3.json','w'))
print('runs',len(R),'failures',[r for r in R if 'fail' in r])
K=['edge','edge90','frame','uvgrad','irr','nonquad','open','nonman','sj05','ar95','on_stroke','loopdist95']
print('%-26s'%'median [worst]',' '.join('%15s'%k for k in K))
for sf in ('capsule','sphere','blob','capsule_loop','blob_loop'):
    for v in ('unguided','guided_b0','guided_b3','guided_b10','softiso_b3'):
        X=[r for r in R if r['sf']==sf and r['v']==v and 'fail' not in r]
        if not X: continue
        bad={'sj05':min,'on_stroke':min}
        print('%-26s'%(sf+' '+v),' '.join('%15s'%('%.2f [%.2f]'%(np.median([r[k] for r in X]),bad.get(k,max)(r[k] for r in X))) for k in K))
