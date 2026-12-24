import bpy,sys,numpy
print(bpy.app.version_string,numpy.__version__)
for op in ("object.bake","object.bake_image","uv.unwrap","uv.smart_project","uv.pack_islands","uv.average_islands_scale","uv.minimize_stretch","object.quadriflow_remesh","object.multires_reshape","object.multires_subdivide"):
    m,n=op.split('.')
    try:
        r=getattr(getattr(bpy.ops,m),n).get_rna_type()
        print("==",op)
        for p in r.properties:
            if p.identifier=='rna_type':continue
            print("  ",p.identifier,p.type,getattr(p,'default',None),[e.identifier for e in p.enum_items] if p.type=='ENUM' else '')
    except Exception as e: print(op,e)
bs=bpy.context.scene.render.bake
print("BAKE",[(p.identifier,getattr(p,'default',None),[e.identifier for e in p.enum_items] if p.type=='ENUM' else '') for p in bs.bl_rna.properties])
print("RENDER bake",[p.identifier for p in bpy.context.scene.render.bl_rna.properties if 'bake' in p.identifier])
print("cycles bake type",[e.identifier for e in bpy.context.scene.cycles.bl_rna.properties['bake_type'].enum_items] if 'bake_type' in bpy.context.scene.cycles.bl_rna.properties else None)
p=bpy.context.preferences.addons['cycles'].preferences
p.compute_device_type='METAL'; p.get_devices()
print([(d.name,d.type,d.use) for d in p.devices])
print([e.identifier for e in bpy.types.BakeSettings.bl_rna.properties['type'].enum_items] if 'type' in bpy.types.BakeSettings.bl_rna.properties else '')
