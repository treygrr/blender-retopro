import sys,os; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
bpy.ops.wm.open_mainfile(filepath=W0+'/uv.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
u='grow65_ANGL'
for ex in (.125,.3,.5,1.0):
    h,m,*_=height_raycast(low,high,512,u,ex,0 or 2*ex); print('raycast ext',ex,'max|h|',abs(h[m]).max(),'min/max',h[m].min(),h[m].max(),'bad>0.12',(abs(h[m])>.12).mean())
sc=bpy.context.scene; cycles_setup(False,16); high.location.x=-1.5; low.location.x=1.5
w=low.modifiers.new('w','WIREFRAME'); w.thickness=.008; w.use_replace=False
cam=bpy.data.objects.new('c',bpy.data.cameras.new('c')); sc.collection.objects.link(cam); cam.location=(0,-8,1); cam.rotation_euler=(1.45,0,0); sc.camera=cam; cam.data.lens=45
sun=bpy.data.objects.new('s',bpy.data.lights.new('s','SUN')); sun.data.energy=4; sun.rotation_euler=(.9,.5,.3); sc.collection.objects.link(sun)
if not sc.world: sc.world=bpy.data.worlds.new('w')
sc.render.resolution_x=1200; sc.render.resolution_y=600; sc.render.filepath=W0+'/look.png'; bpy.ops.render.render(write_still=True)
