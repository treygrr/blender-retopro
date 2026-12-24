import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
from sweep import *
head()
for s in ('plane','capsule','sphere','blob'):
    go(s+'_unguided',s,[],useguide=False)
    go(s+'_soft.1',s,['hard=0','weight=0.1'])
    go(s+'_soft1',s,['hard=0','weight=1'])
    go(s+'_soft10',s,['hard=0','weight=10'])
    go(s+'_soft100',s,['hard=0','weight=100'])
    go(s+'_hard_w10',s,['weight=10'])
    go(s+'_hard_w10_noanchor',s,['weight=10','anchor=0'])
    go(s+'_hard_w10_nofreeze',s,['weight=10','freeze=0'])
    go(s+'_hard_w10_boost10',s,['weight=10','boost=10'])
