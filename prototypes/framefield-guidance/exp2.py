import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
from sweep import *
head()
for q in (2000,8000):
  for s in ('capsule_loop','blob_loop'):
    m=s.split('_')[0]; t='%s_%d_'%(s,q); Q=['quads=%d'%q]
    go(t+'unguided',m,Q,s,useguide=False)
    go(t+'asflow',m,Q+['mode=0','boost=10'],s)
    for lw in (1,10,100): go(t+'softiso%d'%lw,m,Q+['mode=1','loopw=%d'%lw,'boost=10'],s)
    go(t+'embed',m,Q+['mode=2','boost=10','curve=0'],s)
    go(t+'embed_curve',m,Q+['mode=2','boost=10'],s)
    go(t+'embed_curve_boost0',m,Q+['mode=2','boost=0'],s)
  for s in ('blob','capsule'):
    t='%s_%d_'%(s,q); Q=['quads=%d'%q]
    go(t+'unguided',s,Q,useguide=False)
    for b in (0,3,10,30): go(t+'flow_boost%d'%b,s,Q+['boost=%d'%b])
