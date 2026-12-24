import numpy as np, os, sys
D='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/scenes/'
def save(n,V,F):
    with open(D+n+'.obj','w') as f:
        for v in V: f.write('v %.9g %.9g %.9g\n'%tuple(v))
        for t in F: f.write('f '+' '.join(str(i+1) for i in t)+'\n')
def stroke(n,polys,kind='flow',w=1.0,r=None):
    # file format:  S kind weight radius closed npts \n x y z ...
    with open(D+n+'.strokes','w') as f:
        for p,closed,k,rad in polys:
            f.write('S %s %g %g %d %d\n'%(k,w,rad,int(closed),len(p)))
            for q in p: f.write('%.9g %.9g %.9g\n'%tuple(q))
def ico(sub):
    t=(1+5**.5)/2
    V=[(-1,t,0),(1,t,0),(-1,-t,0),(1,-t,0),(0,-1,t),(0,1,t),(0,-1,-t),(0,1,-t),(t,0,-1),(t,0,1),(-t,0,-1),(-t,0,1)]
    F=[(0,11,5),(0,5,1),(0,1,7),(0,7,10),(0,10,11),(1,5,9),(5,11,4),(11,10,2),(10,7,6),(7,1,8),(3,9,4),(3,4,2),(3,2,6),(3,6,8),(3,8,9),(4,9,5),(2,4,11),(6,2,10),(8,6,7),(9,8,1)]
    V=[np.array(v)/np.linalg.norm(v) for v in V]
    for _ in range(sub):
        m={};G=[]
        def mid(a,b):
            k=(min(a,b),max(a,b))
            if k not in m:
                p=V[a]+V[b]; m[k]=len(V); V.append(p/np.linalg.norm(p))
            return m[k]
        for a,b,c in F:
            x,y,z=mid(a,b),mid(b,c),mid(c,a); G+=[(a,x,z),(b,y,x),(c,z,y),(x,y,z)]
        F=G
    return np.array(V),np.array(F)
def grid_tris(nu,nv,wrapu):
    F=[]
    nuv=nu if wrapu else nu+1
    idx=lambda i,j:(i%nu if wrapu else i)+j*nuv
    for j in range(nv):
        for i in range(nu):
            a,b,c,d=idx(i,j),idx(i+1,j),idx(i+1,j+1),idx(i,j+1)
            F+=[(a,b,c),(a,c,d)] if (i+j)%2 else [(a,b,d),(b,c,d)]
    return F
# 1 flat square
n=120; x=np.linspace(-1,1,n+1); X,Y=np.meshgrid(x,x); V=np.c_[X.ravel(),Y.ravel(),0*X.ravel()]
save('plane',V,grid_tris(n,n,False))
a=np.radians(30); t=np.linspace(-.6,.6,60)
stroke('plane',[(np.c_[t*np.cos(a),t*np.sin(a),0*t],0,'flow',.25)])
# 2 capsule (arm), radius .5 , length 3 along z
def capsule(R=.5,L=3,nu=160,nz=240,nc=40):
    prof=[]
    for k in range(1,nc): th=np.pi/2*k/nc; prof.append((R*np.sin(th),-L/2-R*np.cos(th)))
    for k in range(nz+1): prof.append((R,-L/2+L*k/nz))
    for k in range(nc-1,0,-1): th=np.pi/2*k/nc; prof.append((R*np.sin(th),L/2+R*np.cos(th)))
    V=[];ph=2*np.pi*np.arange(nu)/nu
    for r,z in prof: V+=[(r*np.cos(p),r*np.sin(p),z) for p in ph]
    F=grid_tris(nu,len(prof)-1,True)
    b=len(V);V.append((0,0,-L/2-R));V.append((0,0,L/2+R)); m=(len(prof)-1)*nu
    for i in range(nu): F.append((b,(i+1)%nu,i)); F.append((b+1,m+i,m+(i+1)%nu))
    return np.array(V),F
V,F=capsule(); save('capsule',V,F)
s=np.linspace(-1,1,200); ph=s*2.0; z=ph*.5   # 45 deg helix: dz = R dphi
stroke('capsule',[(np.c_[.5*np.cos(ph),.5*np.sin(ph),z],0,'flow',.3)])
# ring loops on capsule for LOOP guide (off-grid height, tilted slightly)
ph=np.linspace(0,2*np.pi,240,endpoint=False)
z=.37+.12*np.sin(ph); stroke('capsule_loop',[(np.c_[.5*np.cos(ph),.5*np.sin(ph),z],1,'loop',.15)])
# 3 sphere
V,F=ico(6); save('sphere',V,F)
s=np.linspace(-1.1,1.1,200); lon=s; lat=.5*np.sin(1.8*s)
stroke('sphere',[(np.c_[np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)],0,'flow',.3)])
# 4 blob: smooth head-like bump sphere, with 2 'eye' loops + 1 'mouth' loop
def disp(P):
    P=P/np.linalg.norm(P,axis=1)[:,None]
    b=lambda c,s,h:h*np.exp(-((P-np.array(c)/np.linalg.norm(c))**2).sum(1)/s**2)
    r=1+b((1,.0,.0),.18,.22)+b((1,.38,.3),.22,-.10)+b((1,-.38,.3),.22,-.10)+b((1,0,-.45),.28,.10)+b((0,1,0),.2,.12)+b((0,-1,0),.2,.12)+.03*np.sin(5*P[:,2])*np.cos(4*P[:,1])
    return P*r[:,None]*np.array([1,.8,1.15])
V,F=ico(6); save('blob',disp(V),F)
def loop(c,ry,rz,n=160):
    c=np.array(c,float);c/=np.linalg.norm(c);t=np.linspace(0,2*np.pi,n,endpoint=False)
    e1=np.cross((0,0,1),c);e1/=np.linalg.norm(e1);e2=np.cross(c,e1)
    return disp(c+np.outer(np.cos(t)*ry,e1)+np.outer(np.sin(t)*rz,e2))
E=[loop((1,.38,.3),.27,.2),loop((1,-.38,.3),.27,.2),loop((1,0,-.45),.36,.2)]
stroke('blob',[(e,1,'flow',.12) for e in E]); stroke('blob_loop',[(e,1,'loop',.12) for e in E])
# 5 cube (sharp edges)
V=[];F=[];n=40;g=np.linspace(-1,1,n+1)
m={}
for ax in range(3):
    for s in (-1,1):
        def vid(i,j):
            p=[0,0,0];p[ax]=s;p[(ax+1)%3]=g[i];p[(ax+2)%3]=g[j];k=tuple(round(q,6) for q in p)
            if k not in m: m[k]=len(V);V.append(k)
            return m[k]
        for i in range(n):
            for j in range(n):
                a,b,c,d=vid(i,j),vid(i+1,j),vid(i+1,j+1),vid(i,j+1)
                q=[(a,b,c),(a,c,d)]
                F+=[t if s>0 else t[::-1] for t in q]
save('cube',V,F)
print('ok')
