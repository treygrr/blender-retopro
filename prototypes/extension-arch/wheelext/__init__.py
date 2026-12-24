def register():
    import retopro_core, os, ctypes, subprocess
    e=os.path.join(retopro_core.HERE,"retopro_engine")
    print("WHEEL", retopro_core.HERE, "exec bit:", os.access(e,os.X_OK), "ctypes:", ctypes.CDLL(os.path.join(retopro_core.HERE,"libretopro.dylib")).rp_add(2,3))
def unregister(): pass
