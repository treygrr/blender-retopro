import bpy, os
f=os.path.join(os.environ["W"],"out/persist.blend")
bpy.types.WindowManager.rp_wm=bpy.props.IntProperty()
bpy.types.WindowManager.rp_wm_skip=bpy.props.IntProperty(options={'SKIP_SAVE'})
o=bpy.context.object; bpy.context.scene.retopro.source=o; o.retopro.is_generated=True; o.retopro.source=o
wm=bpy.context.window_manager; wm.rp_wm=7; wm.rp_wm_skip=7; bpy.context.scene.retopro.target_faces=1234
bpy.ops.wm.save_as_mainfile(filepath=f); bpy.ops.wm.open_mainfile(filepath=f)
s=bpy.context.scene.retopro; wm=bpy.context.window_manager
print("PERSIST scene",s.target_faces,s.source,"object",bpy.context.object.retopro.source,"wm",wm.rp_wm,"wm skip",wm.rp_wm_skip)
bpy.context.preferences.edit.use_global_undo=True
bpy.ops.ed.undo_push(message="a"); s=bpy.context.scene.retopro; s.target_faces=99; wm.rp_wm=55; bpy.ops.ed.undo_push(message="b")
print("UNDO", bpy.ops.ed.undo(), bpy.context.scene.retopro.target_faces, bpy.context.window_manager.rp_wm)
