import bpy,sys,math
from mathutils import Vector
a=sys.argv[sys.argv.index('--')+1:]  # out view(x,y,z) scale strokefile tag...
out,view,scale,sf=a[0],[float(x) for x in a[1].split(',')],float(a[2]),a[3]; tags=a[4:]
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/'
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
S=bpy.context.scene
def mat(n,c):
    m=bpy.data.materials.new(n);m.diffuse_color=(*c,1);return m
mb,mw,ms=mat('b',(.75,.77,.8)),mat('w',(.05,.05,.08)),mat('s',(1,.05,.05))
def strokes(fn):
    L=open(fn).read().split('\n');i=0;R=[]
    while i<len(L) and L[i].startswith('S'):
        p=L[i].split();n=int(p[5]);R.append((int(p[4]),[[float(x) for x in q.split()] for q in L[i+1:i+1+n]]));i+=1+n
    return R
v=Vector(view).normalized(); right=Vector((0,0,1)).cross(v) if abs(v.z)<.99 else Vector((1,0,0)); right.normalize()
for k,t in enumerate(tags):
    V=[];F=[]
    for l in open(W+'out/'+t+'_quad.obj'):
        if l[:2]=='v ':V.append([float(x) for x in l.split()[1:4]])
        elif l[:2]=='f ':F.append([int(x)-1 for x in l.split()[1:]])
    off=right*(k*scale)
    m=bpy.data.meshes.new(t);m.from_pydata(V,[],F);m.update();o=bpy.data.objects.new(t,m);S.collection.objects.link(o);o.location=off;m.materials.append(mb)
    w=bpy.data.objects.new(t+'w',m.copy());S.collection.objects.link(w);w.location=off;w.data.materials.clear();w.data.materials.append(mw)
    md=w.modifiers.new('w','WIREFRAME');md.thickness=scale*.0035;md.offset=0;md.use_even_offset=False
    for c,p in strokes(sf):
        cu=bpy.data.curves.new('s','CURVE');cu.dimensions='3D';cu.bevel_depth=scale*.0045;sp=cu.splines.new('POLY');sp.points.add(len(p)-1)
        for q,x in zip(sp.points,p): q.co=(*x,1)
        sp.use_cyclic_u=bool(c);cu.materials.append(ms);oo=bpy.data.objects.new('s',cu);S.collection.objects.link(oo);oo.location=off
n=len(tags);cam=bpy.data.cameras.new('c');cam.type='ORTHO';cam.ortho_scale=scale*max(n,1);co=bpy.data.objects.new('c',cam);S.collection.objects.link(co)
c=right*((n-1)*scale/2);co.location=c+v*10;co.rotation_euler=v.to_track_quat('Z','Y').to_euler();S.camera=co
S.render.engine='BLENDER_WORKBENCH';S.display.shading.light='STUDIO';S.display.shading.color_type='MATERIAL';S.display.shading.show_shadows=False;S.display.render_aa='8'
S.render.resolution_x=700*n;S.render.resolution_y=700;S.render.film_transparent=False;S.world=bpy.data.worlds.new('w');S.render.filepath=W+'img/'+out+'.png';S.view_settings.view_transform='Standard'
bpy.ops.render.render(write_still=True)
