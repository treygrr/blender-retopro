import json,numpy as np
R=json.load(open('/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/exp3.json'))
print('blob by quad count (adapt/aniso pooled, 3 runs each): median edge dev / on_stroke / nonquad / h')
for q in (1000,1500,2200,3300,5000,7500,11000):
    s='%6d '%q
    for sf,v in (('blob','unguided'),('blob','guided_b3'),('blob_loop','guided_b0'),('blob_loop','guided_b3'),('blob_loop','softiso_b3')):
        X=[r for r in R if r['sf']==sf and r['v']==v and r['q']==q]; m=lambda k:np.median([r[k] for r in X])
        s+=' | %s %s: %5.1f %.2f nq%.0f h%.3f'%(sf[4:] or 'flow',v[-9:],m('edge'),m('on_stroke'),m('nonquad'),m('h'))
    print(s)
print('faces/target ratio by adapt,aniso unguided'); 
for a in ((0,0),(1,1),(.5,0)):
    print(a,{sf:round(float(np.median([r['faces']/r['q'] for r in R if r['sf']==sf and r['v']=='unguided' and (r['ad'],r['an'])==a])),2) for sf in ('capsule','sphere','blob')})
print('worst guided'); 
for r in sorted([r for r in R if r['v'].startswith('guided')],key=lambda r:-r['edge'])[:8]: print({k:r[k] for k in ('sf','v','q','ad','an','edge','frame','uvgrad','h','nonquad','nonman')})
