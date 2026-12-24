import bpy,subprocess,json,time,os,sys,threading,queue
W0=os.path.dirname(os.path.abspath(__file__))
def start(low,high,res,out):
    t=time.time(); lib=W0+'/job.blend'; bpy.data.libraries.write(lib,{low,high},fake_user=False,compress=False); print('lib write %.2f'%(time.time()-t),'%.0fMB'%(os.path.getsize(lib)/1e6))
    return subprocess.Popen([bpy.app.binary_path,'-b','--factory-startup','--python-exit-code','3','--python',W0+'/worker.py','--',json.dumps(dict(lib=lib,low=low.name,high=high.name,res=res,margin=16,out=out))],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
for f in ('uv','gap'):
    bpy.ops.wm.open_mainfile(filepath=W0+f'/{f}.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
    if f=='uv': low.data.uv_layers.active=low.data.uv_layers['grow65_ANGL']
    for R in (2048,4096):
        t=time.time(); p=start(low,high,R,W0+f'/out_{f}_{R}')
        for l in p.stdout:
            if 'RETOPRO' in l or 'Error' in l: print(l.rstrip())
        print(f,R,'TOTAL %.2fs rc %s'%(time.time()-t,p.wait()),open(W0+f'/out_{f}_{R}.json').read(),flush=True)
p=start(low,high,4096,W0+'/out_cancel'); q=queue.Queue(); threading.Thread(target=lambda:[q.put(l) for l in p.stdout],daemon=True).start(); time.sleep(2.0); t=time.time(); p.terminate(); print('CANCEL rc',p.wait(),'%.3fs'%(time.time()-t),'files',[x for x in os.listdir(W0) if 'out_cancel' in x])
