import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
bpy.ops.wm.open_mainfile(filepath=W0+'/uv.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
uvs=[u.name for u in low.data.uv_layers]; 
def setuv(n): l=low.data.uv_layers[n]; low.data.uv_layers.active=l; l.active_render=True
setuv('grow65_ANGL'); ext,ray,st=auto_cage(low,high); print('CAGE',ext,ray,st,flush=True)
node=target_mat(low)
fm=lambda d:' '.join(f'{k}={v:.3g}' for k,v in d.items())
def stats(im):
    a=pixels(im); m=a[...,3]>.5; print('   stats cov=%.3f nan=%d min=%s max=%s mean=%s'%(m.mean(),np.isnan(a).sum(),a[m][:,:3].min(0).round(3),a[m][:,:3].max(0).round(3),a[m][:,:3].mean(0).round(3)),flush=True); return a,m
R=1024
print('--- normal, by UV layout, 1K, 16spp Metal')
for u in uvs:
    setuv(u); cycles_setup(True,16); im=new_float('N',R); t=time.time(); r=s2a(low,high,node,im,'NORMAL',ext,ray,8); t=time.time()-t
    tr=Truth(low,high,u,ext,ray); a,m=stats(im); print(u,r,'%.2fs'%t,'NORM',fm(tr.normal(a)),flush=True)
    P=new_float('P',R); t=time.time(); s2a(low,high,node,P,'POSITION',ext,ray,0); t=time.time()-t; a,m=stats(P)
    t2=time.time(); h,hm,nr,lat=height_from_position(low,a[...,:3],m,u); t3=time.time(); dilate(h,hm,8); t4=time.time()
    print('   HEIGHT pos bake %.2f raster %.2f dilate %.2f'%(t,t3-t2,t4-t3),'misses',nr-hm.sum() if False else nr,'lat mean %.2g p99 %.2g'%(lat.mean(),np.percentile(lat,99)),fm(tr.height(h)),'range',h.min(),h.max(),'hit',tr.ok.mean(),flush=True)
u='grow65_ANGL'; setuv(u); tr=Truth(low,high,u,ext,ray)
t=time.time(); h,m,tb,tl,n=height_raycast(low,high,R,u,ext,ray); print('RAYCAST 1K total %.2f bvh %.2f loop %.2f rays %d'%(time.time()-t,tb,tl,n),'miss',n-m.sum()); dilate(h,m,8); print('  ',fm(tr.height(h)))
