import numpy as np, sys, os
def obj(fn):
    V=[];F=[]
    for l in open(fn):
        if l[:2]=='v ': V.append([float(x) for x in l.split()[1:4]])
        elif l[:2]=='f ': F.append([int(x)-1 for x in l.split()[1:]])
    return np.array(V),F
def strokes(fn):
    S=[];L=open(fn).read().split('\n');i=0
    while i<len(L) and L[i].startswith('S'):
        _,k,w,r,c,n=L[i].split();n=int(n)
        P=np.array([[float(x) for x in q.split()] for q in L[i+1:i+1+n]]);S.append((k,float(r),int(c),P));i+=1+n
    return S
def samples(S,sp,rad=None):
    P=[];T=[];R=[]
    for k,r,c,p in S:
        q=np.vstack([p,p[:1]]) if c else p
        s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q,axis=0),axis=1))]; n=max(8,int(s[-1]/sp)); t=np.linspace(0,s[-1],n)
        x=np.c_[tuple(np.interp(t,s,q[:,i]) for i in range(3))]; d=np.gradient(x,axis=0)
        P.append(x);T.append(d/np.linalg.norm(d,axis=1)[:,None]);R.append(np.full(n,rad or r))
    return np.vstack(P),np.vstack(T),np.concatenate(R)
def near(Q,P,chunk=2000):
    idx=[];ds=[]
    for i in range(0,len(Q),chunk):
        d=((Q[i:i+chunk,None]-P[None])**2).sum(2);j=d.argmin(1);idx.append(j);ds.append(np.sqrt(d[np.arange(len(j)),j]))
    return np.concatenate(idx),np.concatenate(ds)
def fold(c,s):  # angle mod 90 folded to 0..45
    a=np.degrees(np.arctan2(s,c))%90; return np.minimum(a,90-a)
def dev(D,N,T): # D direction, N normal, T stroke tangent
    t=T-N*(T*N).sum(1)[:,None]; t/=np.linalg.norm(t,axis=1)[:,None]; b=np.cross(N,t)
    return fold((D*t).sum(1),(D*b).sum(1))
def quadstats(V,F):
    E={};
    for f in F:
        for a,b in zip(f,f[1:]+f[:1]): E[(min(a,b),max(a,b))]=E.get((min(a,b),max(a,b)),0)+1
    val=np.zeros(len(V),int)
    for a,b in E: val[a]+=1;val[b]+=1
    bnd=set(v for e,c in E.items() if c==1 for v in e)
    irr=sum(1 for v in range(len(V)) if val[v] not in (0,4) and v not in bnd)
    sj=[];ar=[]
    for f in F:
        if len(f)!=4: continue
        p=V[f];e=np.roll(p,-1,0)-p;l=np.linalg.norm(e,axis=1);ar.append(max(l)/max(min(l),1e-12))
        n=np.cross(p[2]-p[0],p[3]-p[1]);n/=max(np.linalg.norm(n),1e-12)
        sj.append(min(np.dot(np.cross(e[i],-e[i-1]),n)/max(l[i]*l[i-1],1e-20) for i in range(4)))
    return E,dict(faces=len(F),nonquad=sum(len(f)!=4 for f in F),irr=irr,open=sum(c==1 for c in E.values()),nonman=sum(c>2 for c in E.values()),sj05=np.percentile(sj,5),sjmin=min(sj),ar95=np.percentile(ar,95)),val
def run(prefix,sfile,rad=None,verbose=True):
    V,F=obj(prefix+'_quad.obj'); S=strokes(sfile); E,st,val=quadstats(V,F)
    e=np.array(list(E));m=(V[e[:,0]]+V[e[:,1]])/2;D=V[e[:,1]]-V[e[:,0]];L=np.linalg.norm(D,axis=1);h=np.median(L)
    P,T,R=samples(S,h/4,rad)
    # vertex normals of output
    N=np.zeros_like(V)
    for f in F:
        n=np.cross(V[f[2]]-V[f[0]],V[f[-1]]-V[f[1]]); 
        for v in f: N[v]+=n
    n=N[e[:,0]]+N[e[:,1]];n/=np.maximum(np.linalg.norm(n,axis=1),1e-20)[:,None]
    j,d=near(m,P);ok=(d<R[j])&(L>1e-12)&(np.abs((T[j]*n).sum(1))<.8)
    dv=dev(D[ok]/L[ok][:,None],n[ok],T[j[ok]]); w=L[ok]
    out=dict(st,h=h,n=int(ok.sum()),edge=float((dv*w).sum()/w.sum()),edge90=float(np.percentile(dv,90)))
    IV,IF=obj(prefix+'_iso.obj');IF=np.array(IF);c=IV[IF].mean(1);fn=np.cross(IV[IF[:,1]]-IV[IF[:,0]],IV[IF[:,2]]-IV[IF[:,0]]);A=np.linalg.norm(fn,axis=1);fn/=A[:,None]
    j,d=near(c,P);ok=(d<R[j])&(np.abs((T[j]*fn).sum(1))<.8)
    for k in ('1_frame','2_simplified','3_curl'):
        p=prefix+'_field_'+k+'.txt'
        if os.path.exists(p):
            X=np.loadtxt(p); out[k[2:]]=float(np.average(dev(X[ok],fn[ok],T[j[ok]]),weights=A[ok]))
    p=prefix+'_uv.txt'
    if os.path.exists(p):
        U=np.loadtxt(p).reshape(-1,3,2)
        if len(U)==len(IF):
            e1=IV[IF[:,1]]-IV[IF[:,0]];e2=IV[IF[:,2]]-IV[IF[:,0]];du=U[:,1:]-U[:,:1]
            g=(np.cross(e2,fn)*du[:,0,:1]*-1+np.cross(e1,fn)*du[:,1,:1])  # ~grad u up to sign/area
            g2=(np.cross(e2,fn)*du[:,0,1:]*-1+np.cross(e1,fn)*du[:,1,1:])
            x=[dev(q[ok]/np.maximum(np.linalg.norm(q[ok],axis=1),1e-20)[:,None],fn[ok],T[j[ok]]) for q in (g,g2)]
            out['uvgrad']=float(np.average(np.r_[x[0],x[1]],weights=np.r_[A[ok],A[ok]]))
    # loop coverage: stroke samples with a well aligned output edge right on top of them
    a,b=V[e[:,0]],V[e[:,1]];hit=[];dist=[]
    for p,t in zip(P,T):
        s=np.clip(((p-a)*D).sum(1)/np.maximum(L*L,1e-20),0,1);q=np.linalg.norm(a+D*s[:,None]-p,axis=1)
        al=np.abs((D*t).sum(1))/np.maximum(L,1e-20)>np.cos(np.radians(20)); q=np.where(al,q,9e9);dist.append(q.min()/h)
    dist=np.array(dist);out['on_stroke']=float((dist<.15).mean());out['loopdist']=float(np.median(dist));out['loopdist95']=float(min(9,np.percentile(dist,95)))
    return out
if __name__=='__main__':
    import json
    r=run(sys.argv[1],sys.argv[2],float(sys.argv[3]) if len(sys.argv)>3 else None); print(json.dumps({k:round(v,3) for k,v in r.items()}))
