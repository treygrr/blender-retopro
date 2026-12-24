import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
from sweep import *
B=['weight=10','boost=3','quads=5000']
head(); print('reference = clean stroke, h ~ .055')
for sm in (0,1):
  go('clean_smooth%d'%sm,'sphere',B+['smooth=%d'%sm],'sphere')
  for g in ('.005','.015','.03'):
    go('jit0%s_smooth%d'%(g,sm),'sphere',B+['smooth=%d'%sm],'jit0'+g,ref='sphere'); go('jitl0%s_smooth%d'%(g,sm),'sphere',B+['smooth=%d'%sm],'jitl0'+g,ref='sphere')
for s,m in (('blob','blob'),('blob_loop','blob'),('capsule','capsule'),('capsule_loop','capsule'),('small0.2','sphere'),('small0.12','sphere'),('small0.08','sphere')):
  for sm in (0,1): go('%s_smooth%d'%(s,sm),m,B+['smooth=%d'%sm],s)
