import sys,os,json,time; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from bakelib import *
import OpenImageIO as oiio
a=json.loads(sys.argv[sys.argv.index('--')+1]); T=time.time()
def say(p,m): print('RETOPRO',json.dumps(dict(p=p,m=m,t=round(time.time()-T,2))),flush=True)
def wr(path,a,fmt):
    a=np.flipud(a if a.ndim==3 else a[...,None]).copy(); sp=oiio.ImageSpec(a.shape[1],a.shape[0],a.shape[2],fmt); o=oiio.ImageOutput.create(path); ok=o.open(path,sp) and o.write_image(a); o.close()
    if not ok: raise RuntimeError('write failed '+path)
sc=bpy.data.scenes[0]; bpy.context.window.scene=sc
with bpy.data.libraries.load(a['lib']) as (src,dst): dst.objects=[a['low'],a['high']]
low,high=dst.objects; [sc.collection.objects.link(o) for o in (low,high)]
for o in (low,high): o.hide_render=False; o.hide_set(False); o.hide_viewport=False
bpy.context.view_layer.update(); u=low.data.uv_layers.active.name; R=a['res']; say(.05,'loaded')
ext,ray,st=auto_cage(low,high); say(.1,'cage %.4f %.4f'%(ext,ray)); node=target_mat(low); cycles_setup(False,4)
im=new_float('N',R); s2a(low,high,node,im,'NORMAL',ext,ray,a['margin']); say(.4,'normal'); wr(a['out']+'_normal.png',pixels(im)[...,:3],'uint16'); say(.5,'normal saved')
cycles_setup(False,1); P=new_float('P',R); s2a(low,high,node,P,'POSITION',ext,ray,0); say(.7,'position'); q=pixels(P); h,m,n,lat=height_from_position(low,q[...,:3],q[...,3]>.5,u); miss=1-m.sum()/n; dilate(h,m,a['margin']); say(.9,'height')
S=float(abs(h).max()); wr(a['out']+'_height.exr',h,'float'); wr(a['out']+'_height.png',np.clip(.5+h/(2*S),0,1),'uint16')
json.dump(dict(midlevel=.5,scale=2*S,exr_midlevel=0,exr_scale=1,miss=miss,ext=ext,ray=ray,min=float(h.min()),max=float(h.max())),open(a['out']+'.json','w')); say(1,'done')
