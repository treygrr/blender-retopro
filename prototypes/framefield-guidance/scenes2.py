import sys; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import numpy as np
exec(open('/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/scenes.py').read().split('# 1 flat square')[0])
sph=lambda lon,lat: np.c_[np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)]
t=np.linspace(-1,1,120)
# crossing flow strokes at 90 (compatible), 45 (conflict) on the sphere
def line(a): return sph(.6*t*np.cos(a),.6*t*np.sin(a))
stroke('x90',[(line(.3),0,'flow',.2),(line(.3+np.pi/2),0,'flow',.2)])
stroke('x45',[(line(.3),0,'flow',.2),(line(.3+np.pi/4),0,'flow',.2)])
# same but one is a loop stroke pair crossing at 90
stroke('l90',[(line(.3),0,'loop',.2),(line(.3+np.pi/2),0,'loop',.2)])
# concentric loops at decreasing gap on the sphere (around +x)
def ring(r):
    p=np.linspace(0,2*np.pi,200,endpoint=False); return np.c_[np.full(200,np.cos(r)),np.sin(r)*np.cos(p),np.sin(r)*np.sin(p)]
for g in (.3,.15,.08,.04,.02): stroke('rings%g'%g,[(ring(.45),1,'loop',.1),(ring(.45+g),1,'loop',.1)])
for r in (.3,.2,.12,.08,.05): stroke('small%g'%r,[(ring(r),1,'loop',.1)])
stroke('open',[(line(.3),0,'loop',.2)])
# pen jitter: S curve with noise sigma, spaced like a real stroke
rng=np.random.default_rng(1)
s=np.linspace(-1.1,1.1,300)
for sg in (.005,.015,.03):
    p=sph(s+rng.normal(0,sg,300),.5*np.sin(1.8*s)+rng.normal(0,sg,300)); stroke('jit%g'%sg,[(p,0,'flow',.3)]); stroke('jitl%g'%sg,[(p,0,'loop',.3)])
# cube: stroke diagonal across the +x face (against 4 locked sharp edges), and loop around all four sides
u=np.linspace(-.7,.7,60); stroke('cube_diag',[(np.c_[np.full(60,1.),u,u],0,'flow',.25)])
c=np.r_[[(1,y) for y in np.linspace(-1,1,40,False)],[(x,1) for x in np.linspace(1,-1,40,False)],[(-1,y) for y in np.linspace(1,-1,40,False)],[(x,-1) for x in np.linspace(-1,1,40,False)]]
stroke('cube_band',[(np.c_[c,np.full(160,.23)],1,'loop',.1)])
