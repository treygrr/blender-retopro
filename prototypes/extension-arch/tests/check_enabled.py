import bpy
print("ADDONS", [a.module for a in bpy.context.preferences.addons if 'retopro' in a.module])
print("OP", bpy.ops.retopro.remesh.get_rna_type().identifier, "PANEL", hasattr(bpy.types,"RETOPRO_PT_main"))
