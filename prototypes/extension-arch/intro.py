import bpy
print("USER", bpy.utils.user_resource('CONFIG'), bpy.utils.user_resource('EXTENSIONS'))
L=bpy.types.UILayout
for n in ("panel","panel_prop","progress","prop","operator","separator","label","box","prop_search","template_list"):
    f=L.bl_rna.functions.get(n); print("UILayout."+n, [(p.identifier,p.type, [e.identifier for e in p.enum_items] if p.type=='ENUM' and n!='prop' and len(p.enum_items)<20 else getattr(p,'default',None)) for p in f.parameters if p.identifier not in('icon','text_ctxt','translate')] if f else None)
print("props",[p.identifier for p in L.bl_rna.properties])
for t,n in (("WindowManager","event_timer_add"),("WindowManager","event_timer_remove"),("WindowManager","progress_begin"),("WindowManager","progress_update"),("WindowManager","progress_end"),("WindowManager","modal_handler_add"),("WindowManager","popup_menu"),("WorkSpace","status_text_set"),("WorkSpace","status_text_set_internal"),("Area","header_text_set"),("Region","tag_redraw"),("Operator","report"),("Operator","poll_message_set"),("Mesh","from_pydata"),("Mesh","validate"),("Mesh","shade_smooth"),("Mesh","calc_loop_triangles"),("Mesh","set_sharp_from_angle"),("Mesh","corner_normals"),("Object","evaluated_get"),("Object","to_mesh")):
    print(t,n,hasattr(getattr(bpy.types,t),n))
print("timers",[x for x in dir(bpy.app.timers)])
print("extension_path_user",bpy.utils.extension_path_user.__doc__)
print("poll_message_set",bpy.types.Operator.poll_message_set.__doc__)
print("status_text_set",bpy.types.WorkSpace.status_text_set.__doc__)
for op in (bpy.ops.object.quadriflow_remesh,bpy.ops.object.voxel_remesh,bpy.ops.mesh.print3d_check_all if hasattr(bpy.ops.mesh,'print3d_check_all') else bpy.ops.mesh.select_non_manifold, bpy.ops.preferences.extension_repo_add, bpy.ops.extensions.package_install_files):
    try:
        r=op.get_rna_type(); print("OP",r.identifier)
        for p in r.properties:
            if p.identifier!='rna_type': print("   ",p.identifier,p.type,getattr(p,'default',None),getattr(p,'hard_min',None),getattr(p,'hard_max',None),[e.identifier for e in p.enum_items] if p.type=='ENUM' else '', '|', p.description)
    except Exception as e: print("ERR",e)
for m in ("REMESH","DECIMATE"): pass
print("Remesh modes",[e.identifier for e in bpy.types.RemeshModifier.bl_rna.properties['mode'].enum_items],[p.identifier for p in bpy.types.RemeshModifier.bl_rna.properties])
print("Decimate",[p.identifier for p in bpy.types.DecimateModifier.bl_rna.properties])
print("op bl_options",[e.identifier for e in bpy.types.Operator.bl_rna.properties['bl_options'].enum_items])
print("panel opts",[e.identifier for e in bpy.types.Panel.bl_rna.properties['bl_options'].enum_items])
print("op_return",[ (p.identifier,[e.identifier for e in p.enum_items]) for p in bpy.types.Operator.bl_rna.functions['modal'].parameters if p.type=='ENUM'])
import numpy, sys; print(numpy.__version__, sys.version)
import importlib.util; print("scipy", importlib.util.find_spec("scipy"))
