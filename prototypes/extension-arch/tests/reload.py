import bpy, addon_utils, sys, os
M="bl_ext.rp_dev.retopro_proto"; f=os.path.join(os.environ["W"],"dev/retopro_proto/op_remesh.py"); src=open(f).read()
try:
    open(f,"w").write(src.replace('"Generate Retopology"','"EDITED LABEL"'))
    addon_utils.disable(M); 
    for k in [k for k in sys.modules if k==M or k.startswith(M+".")]: del sys.modules[k]
    addon_utils.enable(M)
    print("RELOAD label:", bpy.ops.retopro.remesh.get_rna_type().name)
finally: open(f,"w").write(src)
