import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
import uvtest as U
bpy.ops.wm.open_mainfile(filepath=W0+'/gap.blend'); low=U.low=bpy.data.objects['Low']; bpy.ops.object.select_all(action='DESELECT'); low.select_set(True); bpy.context.view_layer.objects.active=low
def run(n,f): U.newuv(n); t=time.time(); U.edit(lambda:(f(),U.pack())); print('%.2fs'%(time.time()-t)); U.metrics(n); low.data.uv_layers.remove(low.data.uv_layers[n])
for a in (65,50):
    U.clearseams(); print('grow',a,U.auto_seams(math.radians(a)))
    for m in ('ANGLE_BASED','CONFORMAL','MINIMUM_STRETCH'):
        for nf in (False,True): run(f'{a}{m[:4]}_nf{int(nf)}',lambda:bpy.ops.uv.unwrap(method=m,no_flip=nf,**({'iterations':50} if m[0]=='M' else {})))
run('smart66',lambda:bpy.ops.uv.smart_project(angle_limit=math.radians(66)))
