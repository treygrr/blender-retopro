import bpy
for t,n in (("WindowManager","event_timer_add"),("WindowManager","event_timer_remove"),("WindowManager","progress_begin"),("WindowManager","progress_update"),("WindowManager","progress_end"),("Area","header_text_set"),("Region","tag_redraw"),("Operator","report"),("Mesh","validate"),("Mesh","calc_loop_triangles"),("Mesh","set_sharp_from_angle"),("Object","evaluated_get"),("Object","to_mesh"),("Object","to_mesh_clear"),("Object","convert_to_mesh"),("Mesh","update"),("Mesh","has_custom_normals"),("UILayout","template_modifiers"),("UILayout","template_progress"),("UILayout","template_running_jobs"),("UILayout","template_icon"),("UILayout","textbox")):
    f=getattr(bpy.types,t).bl_rna.functions.get(n)
    print(t,n,[p.identifier for p in f.parameters] if f else ("PY" if hasattr(getattr(bpy.types,t),n) else None))
print([p.identifier for p in bpy.types.Mesh.bl_rna.properties])
print([p.identifier for p in bpy.types.MeshLoopTriangle.bl_rna.properties])
print([p.identifier for p in bpy.types.MeshPolygon.bl_rna.properties], bpy.types.MeshPolygon.bl_rna.properties['loop_total'].is_readonly)
print(sorted({p.bl_category for p in bpy.types.Panel.__subclasses__() if getattr(p,'bl_category',None) and getattr(p,'bl_space_type','')=='VIEW_3D'}))
print([i.identifier for i in bpy.types.Operator.bl_rna.functions['report'].parameters['type'].enum_items])
print(bpy.context.window, bpy.app.background, bpy.context.screen)
