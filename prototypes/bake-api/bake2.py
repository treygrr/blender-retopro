import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
bpy.ops.wm.open_mainfile(filepath=W0+'/uv.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
u='grow65_ANGL'; l=low.data.uv_layers[u]; low.data.uv_layers.active=l; l.active_render=True
ext,ray,st=auto_cage(low,high); node=target_mat(low); fm=lambda d:' '.join(f'{k}={v:.3g}' for k,v in d.items())
tr=Truth(low,high,u,ext,ray)
def go(gpu,spp,typ,R,ex=ext,ry=ray,mg=16,**k):
    cycles_setup(gpu,spp); im=new_float('x_'+typ,R); t=time.time(); s2a(low,high,node,im,typ,ex,ry,mg,**k); return im,time.time()-t
im,t=go(True,1,'NORMAL',1024); print('FIRST METAL %.2f'%t,flush=True)
# position scale vs samples
for s in (1,4,16):
    P,t=go(True,s,'POSITION',512,mg=0); a=pixels(P); print('POSITION spp',s,'max',a[...,:3].max(),'cov',(a[...,3]>.5).mean())
P,t=go(False,4,'POSITION',512,mg=0); print('POSITION CPU spp 4 max',pixels(P)[...,:3].max(),'true max',max(max(abs(c) for c in high.matrix_world@v.co) for v in high.data.vertices),flush=True)
for gpu in (True,False):
    for R in (2048,4096):
        for s in (1,4,16):
            im,t=go(gpu,s,'NORMAL',R); print(('METAL' if gpu else 'CPU'),R,'spp',s,'NORMAL %.2fs'%t,fm(tr.normal(pixels(im))),flush=True)
        P,t=go(gpu,1,'POSITION',R,mg=0); a=pixels(P); t0=time.time(); h,m,n,lat=height_from_position(low,a[...,:3],a[...,3]>.5,u); t1=time.time(); dilate(h,m,16); t2=time.time()
        print(('METAL' if gpu else 'CPU'),R,'POSITION %.2fs raster %.2f dilate %.2f texels %d'%(t,t1-t0,t2-t1,n),'lat p99 %.2g'%np.percentile(lat,99),'HEIGHT',fm(tr.height(h)),flush=True)
        np.save(W0+f'/h{R}.npy',h)
for R in (2048,4096):
    t=time.time(); h,m,tb,tl,n=height_raycast(low,high,R,u,ext,ray); t1=time.time(); dilate(h,m,16); print('RAYCAST',R,'total %.2f loop %.2f rays %d dil %.2f'%(t1-t,tl,n,time.time()-t1),'miss',n-0,fm(tr.height(h)),flush=True)
    q=np.load(W0+f'/h{R}.npy'); print('  |cycles-raycast| on hits mean %.2g p99.9 %.2g'%(abs(q-h)[m].mean(),np.percentile(abs(q-h)[m],99.9)))
# cage sensitivity
for ex,ry in ((0,0),(.02,.04),(.05,.1),(ext,0),(ext,ray),(.5,1.0),(ext,ext)):
    P,t=go(True,1,'POSITION',1024,ex,ry,0); a=pixels(P); h,m,n,_=height_from_position(low,a[...,:3],a[...,3]>.5,u); im,_=go(True,4,'NORMAL',1024,ex,ry)
    miss=1-m.sum()/n; dilate(h,m,16); print('CAGE ext %.3f ray %.3f miss %.3f%%'%(ex,ry,miss*100),'H',fm(tr.height(h)),'N',fm(tr.normal(pixels(im))),flush=True)
