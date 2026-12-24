import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
from sweep import *
B=['weight=10','boost=3','quads=5000']
head()
for s,m,r in (('blob_loop','blob',None),('capsule_loop','capsule',None),('small0.3','sphere',None),('small0.2','sphere',None),('small0.12','sphere',None),('jitl0.005','sphere','sphere'),('jitl0.015','sphere','sphere'),('l90','sphere',None),('cube_band','cube',None)): go('final_'+s,m,B,s,ref=r)
for q in (3000,8000):
  go('final_blob_paint_q%d'%q,'blob',['weight=10','boost=3','quads=%d'%q,'sizing=1,0,0.1,.55,.5'],'blob_loop')
  go('final_blob_nopaint_q%d'%q,'blob',['weight=10','boost=3','quads=%d'%q],'blob_loop')
