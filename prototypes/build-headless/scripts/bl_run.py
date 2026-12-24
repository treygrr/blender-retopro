# in-process ctypes vs subprocess, inside Blender 5.3.1 / Python 3.13
import bpy, ctypes as C, numpy as np, subprocess, sys, time, os, threading, sysconfig, signal
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless'
print('OUT py',sys.version.split()[0],'inc',sysconfig.get_path('include'),os.path.exists(os.path.join(sysconfig.get_path('include'),'Python.h')),'soabi',sysconfig.get_config_var('SOABI'))
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.obj_import(filepath=W+'/data/sculpt_1300k.obj',forward_axis='Y',up_axis='Z')
me=bpy.context.selected_objects[0].data
t=time.time(); me.calc_loop_triangles()
v=np.empty(len(me.vertices)*3,np.float32); me.vertices.foreach_get('co',v); v=v.astype(np.float64)
f=np.empty(len(me.loop_triangles)*3,np.int32); me.loop_triangles.foreach_get('vertices',f); f=f.astype(np.uint32)
print('OUT extract arrays s',round(time.time()-t,3),len(v)//3,len(f)//3)
L=C.CDLL(W+'/build/libretopro_capi.dylib')
CB=C.CFUNCTYPE(C.c_int,C.c_float,C.c_char_p)
L.rp_remesh.argtypes=[C.c_void_p,C.c_uint32,C.c_void_p,C.c_uint32,C.c_uint32,CB,C.POINTER(C.c_void_p)]
L.rp_counts.argtypes=[C.c_void_p,C.c_void_p,C.c_void_p]; L.rp_free.argtypes=[C.c_void_p]
def run(cancel_at=None):
    n=[0]; tc=[None]
    def cb(p,s):
        n[0]+=1
        if cancel_at is not None and p>=cancel_at:
            tc[0]=tc[0] or time.time(); return 1
        return 0
    c=CB(cb); r=C.c_void_p(); res=[]
    th=threading.Thread(target=lambda:res.append(L.rp_remesh(v.ctypes.data,len(v)//3,f.ctypes.data,len(f)//3,10000,c,C.byref(r))))
    t=time.time(); th.start(); gaps=0; last=time.time()
    while th.is_alive():
        time.sleep(.005); x=time.time(); gaps=max(gaps,x-last); last=x
    e=time.time(); a=C.c_uint32(); b=C.c_uint32(); vc=0
    if res[0]==0: vc=L.rp_counts(r,C.byref(a),C.byref(b)); L.rp_free(r)
    print('OUT ctypes rc',res[0],'s',round(e-t,2),'cbs',n[0],'faces',a.value,'maxgap_ms',round(gaps*1000),'cancel_latency_ms',tc[0] and round((e-tc[0])*1000))
run(); run(0.1); run(0.3); run(0.6); run()
t=time.time(); p=subprocess.Popen([W+'/build/retopro-engine',W+'/data/sculpt_1300k.obj',W+'/out/blsub.obj','--quads','10000'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
k=[l for l in p.stdout]; print('OUT subprocess rc',p.wait(),'s',round(time.time()-t,2),k[-1].strip())
p=subprocess.Popen([W+'/build/retopro-engine',W+'/data/sculpt_1300k.obj',W+'/out/blkill.obj','--quads','10000'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
time.sleep(.7); t=time.time(); p.kill(); print('OUT kill rc',p.wait(),'ms',round((time.time()-t)*1000,1),'partial file',os.path.exists(W+'/out/blkill.obj'))
