import bpy
for n in ("bake","bake_image"):
    print(n, bpy.ops.object.__getattr__(n).get_rna_type().description)
