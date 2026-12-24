import bpy, bmesh, sys, os
from mathutils import noise, Vector
D=sys.argv[sys.argv.index('--')+1]
def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)
def export(name):
    o=bpy.context.object
    bm=bmesh.new(); bm.from_mesh(o.data); bmesh.ops.triangulate(bm,faces=bm.faces); bm.to_mesh(o.data)
    nm=sum(not e.is_manifold for e in bm.edges); n=len(bm.faces); bm.free()
    bpy.ops.wm.obj_export(filepath=os.path.join(D,name+'.obj'),export_selected_objects=True,export_materials=False,export_normals=False,export_uv=False,export_triangulated_mesh=True,forward_axis='Y',up_axis='Z')
    print('INPUT',name,'tris',n,'nonmanifold',nm)
def sub(o,l):
    m=o.modifiers.new('s','SUBSURF'); m.levels=l; m.render_levels=l
    bpy.ops.object.modifier_apply(modifier='s')
for name,l,n in(('suzanne_30k',3,30000),('suzanne_500k',5,500000)):
    clear(); bpy.ops.mesh.primitive_monkey_add(); o=bpy.context.object; sub(o,l)
    m=o.modifiers.new('d','DECIMATE'); m.ratio=n/sum(len(p.vertices)-2 for p in o.data.polygons)
    bpy.ops.object.modifier_apply(modifier='d'); export(name)
