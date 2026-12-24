import subprocess,random,math,collections,time
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless'
L=[l for l in open(W+'/data/sculpt_80k.obj') if l[0] in 'vf']; V=[tuple(map(float,l.split()[1:4])) for l in L if l[0]=='v']; F=[tuple(int(x) for x in l.split()[1:4]) for l in L if l[0]=='f']
S=[l for l in open(W+'/data/suzanne_16k.obj') if l[0] in 'vf']; SV=[tuple(map(float,l.split()[1:4])) for l in S if l[0]=='v']; SF=[tuple(int(x) for x in l.split()[1:4]) for l in S if l[0]=='f']
R=random.Random(1); res=collections.Counter(); slow=[]
for k in range(60):
    v,f=(V,F) if k%2 else (SV,SF); v=[list(p) for p in v]; f=list(f); kind=k%6//2 if True else 0
    if kind==0:   # spiky noise
        a=R.choice([.005,.02,.05]); v=[[c+R.gauss(0,a) for c in p] for p in v]
    elif kind==1: # punch random holes + nonmanifold fins
        for _ in range(R.randint(20,400)): f.pop(R.randrange(len(f)))
        for _ in range(R.randint(5,60)): f.append(tuple(R.sample(range(1,len(v)+1),3)))
    else:         # flatten part to zero area, stretch
        for p in v: p[2]=max(p[2],R.choice([-.2,0,.2]) if R.random()<.001 else 0); p[0]*=8
    open(W+'/out/fz.obj','w').write(''.join('v %f %f %f\n'%tuple(p) for p in v)+''.join('f %d %d %d\n'%t for t in f))
    t=time.time()
    try: rc=subprocess.run([W+'/build/retopro-engine',W+'/out/fz.obj',W+'/out/fzo.obj','--quads',str(R.choice([500,2000,8000]))],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20).returncode
    except subprocess.TimeoutExpired: rc='timeout20'
    res[(('noise','holes+fins','flat')[kind],rc)]+=1; slow.append((round(time.time()-t,1),kind,k))
print(dict(res)); print(sorted(slow)[-4:])
