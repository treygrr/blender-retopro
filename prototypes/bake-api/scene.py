import bpy,time,numpy as np,os
W=os.path.dirname(os.path.abspath(__file__))
bpy.ops.wm.read_factory_settings(use_empty=True)
T=time.time()
bpy.ops.mesh.primitive_monkey_add(size=2)
o=bpy.context.object; o.name='High'
def app(name,typ,**k):
    m=o.modifiers.new(name,typ)
    for a,b in k.items(): setattr(m,a,b)
    bpy.ops.object.modifier_apply(modifier=name)
app('s','SUBSURF',levels=2)
app('r','REMESH',mode='VOXEL',voxel_size=0.05)
app('sm','SMOOTH',iterations=10,factor=.5)
base=len(o.data.polygons)
import math
lv=max(1,round(math.log(250000/base,4)))
app('s2','SUBSURF',levels=lv)
for i,(ns,st) in enumerate(((0.35,0.06),(0.06,0.012))):
    t=bpy.data.textures.new(f'n{i}','CLOUDS'); t.noise_scale=ns; t.noise_depth=3
    app('d','DISPLACE',texture=t,strength=st,mid_level=.5)
bpy.ops.object.shade_smooth()
me=o.data; me.calc_loop_triangles(); print('HIGH polys',len(me.polygons),'tris',len(me.loop_triangles),'t',time.time()-T)
# vertex colour for transfer test
ca=me.color_attributes.new('Col','BYTE_COLOR','POINT'); co=np.empty(len(me.vertices)*3,'f'); me.vertices.foreach_get('co',co); co=co.reshape(-1,3)
c=np.ones((len(co),4),'f'); c[:,:3]=.5+.5*np.sin(co*9); ca.data.foreach_set('color',c.ravel())
T=time.time()
bpy.ops.object.duplicate(); l=bpy.context.object; l.name='Low'; l.data.name='Low'
r=bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=2000,use_mesh_symmetry=False); print('QF',r,time.time()-T)
l=bpy.context.object
while l.data.color_attributes: l.data.color_attributes.remove(l.data.color_attributes[0])
m=l.modifiers.new('sw','SHRINKWRAP'); m.target=o; bpy.ops.object.modifier_apply(modifier='sw'); bpy.ops.object.shade_smooth()
import bmesh
bm=bmesh.new(); bm.from_mesh(l.data)
print('LOW',len(bm.faces),'quads',sum(len(f.verts)==4 for f in bm.faces),'nonmanifold',sum(not e.is_manifold for e in bm.edges),'islands euler',len(bm.verts)-len(bm.edges)+len(bm.faces))
bpy.ops.wm.save_as_mainfile(filepath=W+'/scene.blend')
