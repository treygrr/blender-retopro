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
for name,l in(('suzanne_30k',2),('suzanne_500k',4)):
    clear(); bpy.ops.mesh.primitive_monkey_add(); sub(bpy.context.object,l); export(name)
def sculpt(name,sub_):
    clear(); bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=sub_,radius=1); o=bpy.context.object
    for v in o.data.vertices:
        p=v.co.normalized()
        d=0.35*noise.noise(p*1.3+Vector((3,1,7)))+0.10*noise.noise(p*4)+0.025*noise.noise(p*14)+0.006*noise.noise(p*50)
        v.co=p*(1+d)
    export(name)
sculpt('sculpt_80k',7); sculpt('sculpt_330k',8); sculpt('sculpt_1300k',9)
# clean closed remeshed suzanne (no open eye borders)
clear(); bpy.ops.mesh.primitive_monkey_add(); o=bpy.context.object; sub(o,2)
m=o.modifiers.new('r','REMESH'); m.mode='VOXEL'; m.voxel_size=0.0125; bpy.ops.object.modifier_apply(modifier='r'); export('suzanne_voxel')
