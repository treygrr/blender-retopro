import subprocess,sys,time
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless'
for n,q in(('sculpt_330k',2000),('sculpt_330k',10000),('sculpt_1300k',50000)):
    p=subprocess.Popen([W+'/build/retopro-engine',f'{W}/data/{n}.obj',W+'/out/gap.obj','--quads',str(q)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
    last=t0=time.time(); g=[]; prev='(start/read)'
    for l in p.stdout:
        x=time.time(); g.append((round(x-last,2),prev)); last=x; prev=l.strip()
    print(n,q,'total',round(time.time()-t0,2),sorted(g,reverse=True)[:4])
