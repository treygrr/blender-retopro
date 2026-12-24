import bpy,gpu
gpu.init()
C=bpy.context
b=bpy.data.brushes.new("X",mode='PAINT_GREASE_PENCIL'); s=b.gpencil_settings
f=lambda t:print("BR",t,b.size,round(b.unprojected_size,4),b.use_locked_size,"hard",s.hardness,"str",b.strength,s.pen_strength,"pin",s.use_material_pin,"samples",s.input_samples,"simp",s.simplify_factor,"smooth",s.active_smooth_factor,"radius unit",[p.identifier for p in s.bl_rna.properties if 'radius' in p.identifier])
f("new"); b.use_locked_size='SCENE'; b.unprojected_size=.0857; f("set"); b.size=50; f("size50"); b.unprojected_size=.0857; f("un")
print("BR",[(p.identifier,p.hard_min,p.hard_max) for p in b.bl_rna.properties if p.identifier in('unprojected_size','size')])
