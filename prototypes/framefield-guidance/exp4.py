import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
from sweep import *
B=['weight=10','boost=3']
head()
for s in ('x90','x45','l90','open'):
    go(s+'_un','sphere',['quads=5000'],s,useguide=False); go(s,'sphere',['quads=5000']+B,s)
print('h at 5000 quads ~ 0.055')
for g in ('.3','.15','.08','.04','.02'): go('rings0'+g,'sphere',['quads=5000']+B,'rings0'+g)
for g in ('.3','.2','.12','.08','.05'): go('small0'+g,'sphere',['quads=5000']+B,'small0'+g)
for g in ('.005','.015','.03'):
    go('jit0'+g,'sphere',['quads=5000']+B,'jit0'+g,rad=.3); go('jitl0'+g,'sphere',['quads=5000']+B,'jitl0'+g,rad=.3)
for s in ('cube_diag','cube_band'):
    go(s+'_un','cube',['quads=3000'],s,useguide=False); go(s,'cube',['quads=3000']+B,s)
