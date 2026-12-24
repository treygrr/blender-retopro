import sys,os,traceback; W0=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,W0)
from bakelib import *
import OpenImageIO as oiio
from mathutils import Matrix
def load():
    global low,high,node,ext,ray,tr
    bpy.ops.wm.open_mainfile(filepath=W0+'/uv.blend'); low=bpy.data.objects['Low']; high=bpy.data.objects['High']
    l=low.data.uv_layers[u]; low.data.uv_layers.active=l; l.active_render=True; ext,ray,_=auto_cage(low,high); node=target_mat(low); cycles_setup(False,1)
u='grow65_ANGL'; load(); fm=lambda d:' '.join(f'{k}={v:.3g}' for k,v in d.items()); R=2048
def sec(f):
    high.hide_render=low.hide_render=False
    print('=====',f.__name__,flush=True)
    try: f()
    except Exception: traceback.print_exc()
def height(R):
    P=new_float('P',R); s2a(low,high,node,P,'POSITION',ext,ray,0); a=pixels(P); h,m,n,_=height_from_position(low,a[...,:3],a[...,3]>.5,u); dilate(h,m,16); return h,m
def set_img(name,h):
    im=new_float(name,h.shape[1]); a=np.ones(h.shape+(4,),'f4'); a[...,:3]=h[...,None] if h.ndim==2 else h; im.pixels.foreach_set(a.ravel()); im.update(); return im
def emit():
    tr=Truth(low,high,u,ext,ray); m=bpy.data.materials.new('emitpos'); m.use_nodes=True; nt=m.node_tree; nt.nodes.clear(); o=nt.nodes.new('ShaderNodeOutputMaterial'); e=nt.nodes.new('ShaderNodeEmission'); g=nt.nodes.new('ShaderNodeNewGeometry'); nt.links.new(g.outputs['Position'],e.inputs[0]); nt.links.new(e.outputs[0],o.inputs[0])
    high.data.materials.append(m)
    for s in (1,4,16):
        cycles_setup(False,s); P=new_float('E',R); t=time.time(); s2a(low,high,node,P,'EMIT',ext,ray,0); t=time.time()-t; a=pixels(P); h,mm,n,_=height_from_position(low,a[...,:3],a[...,3]>.5,u); dilate(h,mm,16); print('EMIT spp',s,'%.2fs'%t,'min',a[...,:3].min(),fm(tr.height(h)))
    high.data.materials.clear(); cycles_setup(False,1)
def transformed():
    M=Matrix.Translation((3,-2,1))@Matrix.Rotation(.7,4,(1,2,3))@Matrix.Scale(2.5,4); global ext,ray
    sv=(ext,ray); low.matrix_world=M; high.matrix_world=M; bpy.context.view_layer.update(); ext,ray,_=auto_cage(low,high); print('ext/ray world',ext,ray,'unscaled was',sv)
    tr=Truth(low,high,u,ext,ray); h,m=height(1024); print('height(obj units)',fm(tr.height(h)))
    im=new_float('N',1024); s2a(low,high,node,im,'NORMAL',ext,ray,16); print('normal',fm(tr.normal(pixels(im))))
    low.matrix_world=Matrix(); high.matrix_world=Matrix(); bpy.context.view_layer.update(); ext,ray=sv
def files():
    h,m=height(R); np.save(W0+'/h.npy',h); S=float(abs(h[m]).max()); print('S',S)
    im=new_float('Nrm',R); cycles_setup(False,4); s2a(low,high,node,im,'NORMAL',ext,ray,16); cycles_setup(False,1); N=pixels(im)[...,:3]; tr=Truth(low,high,u,ext,ray)
    def wr(path,a,fmt):
        t=time.time(); a=np.flipud(a if a.ndim==3 else a[...,None]).copy(); sp=oiio.ImageSpec(a.shape[1],a.shape[0],a.shape[2],fmt); sp.attribute('compression','zip' if path.endswith('exr') else 'zip:4'); o=oiio.ImageOutput.create(path); assert o,oiio.geterror(); assert o.open(path,sp),o.geterror(); assert o.write_image(a),o.geterror(); o.close(); return time.time()-t
    enc=np.clip(.5+h/(2*S),0,1).astype('f4')
    for p,a,f,dec in (('h32.exr',h,'float',lambda q:q),('h16f.exr',h,'half',lambda q:q),('h16.png',enc,'uint16',lambda q:(q-.5)*2*S),('h8.png',enc,'uint8',lambda q:(q-.5)*2*S)):
        t=wr(W0+'/'+p,a,f); b=bpy.data.images.load(W0+'/'+p); b.colorspace_settings.name='Non-Color'; q=dec(pixels(b)[...,0]); print(p,'write %.2fs'%t,'%.1fMB'%(os.path.getsize(W0+'/'+p)/1e6),'depth',b.depth,'float',b.is_float,'max roundtrip err',abs(q-h)[m].max(),fm(tr.height(q)))
    for p,f in (('n16.png','uint16'),('n8.png','uint8')):
        t=wr(W0+'/'+p,N,f); b=bpy.data.images.load(W0+'/'+p); b.colorspace_settings.name='Non-Color'; print(p,'write %.2fs'%t,'%.1fMB'%(os.path.getsize(W0+'/'+p)/1e6),fm(tr.normal(pixels(b))))
    for fmt,e in (('PNG','png'),('OPEN_EXR','exr')):
        im.file_format=fmt; t=time.time(); im.save(filepath=W0+'/bsave.'+e); t=time.time()-t; i=oiio.ImageInput.open(W0+'/bsave.'+e); s=i.spec(); a=i.read_image('float'); i.close(); print('image.save()',fmt,'%.2fs'%t,s.format,s.nchannels,'maxdiff',abs(np.flipud(np.array(a))[...,:3]-N).max())
def grid(lv):
    o=low.copy(); o.data=low.data.copy(); bpy.context.collection.objects.link(o); bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o; return o
def dist(co,bv,n=60000):
    q=co[np.random.default_rng(0).choice(len(co),n)]; d=np.array([bv.find_nearest(x)[3] for x in q.tolist()]); return 'dist-to-high mean=%.3g p95=%.3g p99=%.3g max=%.3g'%(d.mean(),np.percentile(d,95),np.percentile(d,99),d.max())
def recon():
    h=np.load(W0+'/h.npy'); S=float(abs(h).max()); bv=BVHTree.FromObject(high,bpy.context.evaluated_depsgraph_get()); L=LowTris(low.data,u); rng=np.random.default_rng(2)
    a=np.linalg.norm(np.cross(L.P[:,1]-L.P[:,0],L.P[:,2]-L.P[:,0]),axis=1); t=rng.choice(len(a),60000,p=a/a.sum()); r=rng.random((60000,2)); f=r.sum(1)>1; r[f]=1-r[f]; b=np.stack([1-r.sum(1),r],1) if 0 else np.column_stack([1-r.sum(1),r])
    p=lerp(L.P,t,b); n=norm(lerp(L.N,t,b)); print('low undisplaced',dist(p,bv)); print('ideal (interp normals)',dist(p+n*bilinear(h,lerp(L.UV,t,b))[:,None],bv))
    enc=set_img('henc',.5+h/(2*S)); 
    for typ,lv in (('SIMPLE',5),('CATMULL_CLARK',5)):
        o=grid(5); m=o.modifiers.new('s','SUBSURF'); m.subdivision_type=typ; m.levels=m.render_levels=lv; t=bpy.data.textures.new('h','IMAGE'); t.image=enc; t.extension='EXTEND'
        d=o.modifiers.new('d','DISPLACE'); d.texture=t; d.texture_coords='UV'; d.uv_layer=u; d.mid_level=.5; d.strength=2*S; t0=time.time()
        e=o.evaluated_get(bpy.context.evaluated_depsgraph_get()); co=fget(e.data.vertices,'co',3); print('Displace modifier',typ,len(co),'%.2fs'%(time.time()-t0),dist(co,bv)); bpy.data.objects.remove(o)
def build_material(o,nimg,himg,mid,scale):
    m=bpy.data.materials.new('RetoPro_Preview'); m.use_nodes=True; nt=m.node_tree; N=nt.nodes; L=nt.links
    bs=next(n for n in N if n.type=='BSDF_PRINCIPLED'); out=next(n for n in N if n.type=='OUTPUT_MATERIAL')
    if nimg:
        a=N.new('ShaderNodeTexImage'); a.image=nimg; k=N.new('ShaderNodeNormalMap'); k.space='TANGENT'; k.uv_map=u; L.new(a.outputs['Color'],k.inputs['Color']); L.new(k.outputs['Normal'],bs.inputs['Normal'])
    b=N.new('ShaderNodeTexImage'); b.image=himg; b.interpolation='Linear'; d=N.new('ShaderNodeDisplacement'); d.space='OBJECT'; d.inputs['Midlevel'].default_value=mid; d.inputs['Scale'].default_value=scale; L.new(b.outputs['Color'],d.inputs['Height']); L.new(d.outputs['Displacement'],out.inputs['Displacement'])
    m.displacement_method='DISPLACEMENT'; o.data.materials.clear(); o.data.materials.append(m); return m
def cyclesdisp():
    h=np.load(W0+'/h.npy'); S=float(abs(h).max()); bv=BVHTree.FromObject(high,bpy.context.evaluated_depsgraph_get()); high.hide_render=True; low.hide_render=True
    for nm,mid,sc,im in (('none',0,0,set_img('raw0',h)),('EXR raw mid0 scale1',0,1,set_img('raw',h)),('PNG .5/2S',.5,2*S,set_img('henc',.5+h/(2*S)))):
        o=grid(5); o.hide_render=False; m=o.modifiers.new('s','SUBSURF'); m.subdivision_type='SIMPLE'; m.levels=m.render_levels=5; mt=build_material(o,None,im,mid,sc)
        n=mt.node_tree.nodes.new('ShaderNodeTexImage'); T=new_float('T',1024); n.image=T; mt.node_tree.nodes.active=n; r=bpy.ops.object.bake(type='POSITION',margin=0,use_clear=True); a=pixels(T); print('Cycles Displacement node',nm,r,dist(a[a[...,3]>.5][:,:3],bv)); bpy.data.objects.remove(o)
    high.hide_render=False; low.hide_render=False
def extras():
    m=bpy.data.materials.new('col'); m.use_nodes=True; nt=m.node_tree; b=next(n for n in nt.nodes if n.type=='BSDF_PRINCIPLED'); c=nt.nodes.new('ShaderNodeVertexColor'); c.layer_name='Col'; nt.links.new(c.outputs[0],b.inputs['Base Color']); high.data.materials.append(m)
    for gpu,s in ((False,4),(True,4)):
        cycles_setup(gpu,s); im=new_float('C',R); t=time.time(); s2a(low,high,node,im,'DIFFUSE',ext,ray,16,pass_filter={'COLOR'}); a=pixels(im); print('BASECOL gpu',gpu,'%.2fs'%(time.time()-t),'min/max/mean',a[...,:3].min(),a[...,:3].max(),a[...,:3].mean())
        for s in (16,64): cycles_setup(gpu,s); im=new_float('AO',R); t=time.time(); s2a(low,high,node,im,'AO',ext,ray,16); a=pixels(im); print('AO gpu',gpu,'spp',s,'%.2fs'%(time.time()-t),'min/max/mean',a[...,0].min(),a[...,0].max(),a[...,0].mean(),flush=True)
    cycles_setup(False,1); high.data.materials.clear()
def multires():
    bv=BVHTree.FromObject(high,bpy.context.evaluated_depsgraph_get()); t=time.time(); o=grid(0); m=o.modifiers.new('Multires','MULTIRES')
    for _ in range(4): bpy.ops.object.multires_subdivide(modifier='Multires',mode='SIMPLE')
    t1=time.time(); c=o.copy(); c.data=o.data.copy(); bpy.context.collection.objects.link(c); c.modifiers.clear(); s=c.modifiers.new('s','SUBSURF'); s.subdivision_type='CATMULL_CLARK'; s.levels=4
    w=c.modifiers.new('w','SHRINKWRAP'); w.target=high; w.wrap_method='PROJECT'; w.use_negative_direction=w.use_positive_direction=True; w.project_limit=ray
    bpy.context.view_layer.update(); c.select_set(True); o.select_set(True); bpy.context.view_layer.objects.active=o; m.levels=m.sculpt_levels=m.render_levels=4
    print('reshape',bpy.ops.object.multires_reshape(modifier='Multires')); t2=time.time(); e=o.evaluated_get(bpy.context.evaluated_depsgraph_get()); co=fget(e.data.vertices,'co',3); print('multires surface',len(co),dist(co,bv),'subd %.2f reshape %.2f'%(t1-t,t2-t1))
    bpy.data.objects.remove(c); o.select_set(True); bpy.context.view_layer.objects.active=o; m.levels=0; b=bpy.context.scene.render.bake; b.use_multires=True; b.type='DISPLACEMENT'; b.margin=16; tr=Truth(low,high,u,ext,ray)
    for lo in (False,True):
        b.use_lores_mesh=lo; im=new_float('MR',R); node.image=im; t=time.time(); r=bpy.ops.object.bake_image(); t=time.time()-t; a=pixels(im)[...,0]; x=bilinear(a,tr.uv)[tr.ok]-.5; y=tr.h[tr.ok]; k=(x@y)/(x@x); e=abs(x*k-y); print('multires bake lores',lo,r,'%.2fs'%t,'range',a.min(),a.max(),'fitted 2S %.4f'%k,'err mean %.3g p95 %.3g p99 %.3g max %.3g'%(e.mean(),np.percentile(e,95),np.percentile(e,99),e.max()),flush=True)
    b.use_multires=False; bpy.data.objects.remove(o)
def invoke():
    log=[]; H=bpy.app.handlers; H.object_bake_pre.append(lambda *a:log.append('pre')); H.object_bake_complete.append(lambda *a:log.append('complete')); H.object_bake_cancel.append(lambda *a:log.append('cancel'))
    for x in bpy.context.selected_objects:x.select_set(False)
    high.select_set(True); low.select_set(True); bpy.context.view_layer.objects.active=low; im=new_float('I',1024); node.image=im
    r=bpy.ops.object.bake('INVOKE_DEFAULT',type='NORMAL',use_selected_to_active=True,cage_extrusion=ext,max_ray_distance=ray); print('invoke',r,'running',bpy.app.is_job_running('OBJECT_BAKE'),log,[w for w in bpy.context.window_manager.windows]); time.sleep(3); print('after',log,bpy.app.is_job_running('OBJECT_BAKE'),pixels(im).max()); 

def margins():
    import bakelib as B
    tr=Truth(low,high,u,ext,ray,n=200000)
    cycles_setup(False,4)
    for mt in ('EXTEND','ADJACENT_FACES'):
        for mg in (0,2,16):
            B.MARGIN_TYPE=mt; im=new_float('mm',1024); t=time.time(); s2a(low,high,node,im,'NORMAL',ext,ray,mg); t=time.time()-t; N=pixels(im)[...,:3]
            # mip level 3: average 8x8, resample
            k=N.reshape(128,8,128,8,3).mean((1,3)); print('margin',mt,mg,'%.2fs'%t,'full',fm(tr.normal(N)),'| mip3',fm(tr.normal(k)))
    B.MARGIN_TYPE='EXTEND'
def renders():
    q=bpy.types.ShaderNodeNormalMap.bl_rna.properties; print('NormalMap props','')
    h=np.load(W0+'/h.npy'); S=float(abs(h).max()); cycles_setup(False,4); N=new_float('Nr',R); s2a(low,high,node,N,'NORMAL',ext,ray,16); H=set_img('Hr',h)
    sc=bpy.context.scene; cam=bpy.data.objects.new('c',bpy.data.cameras.new('c')); sc.collection.objects.link(cam); cam.location=(1.5,-5,1); 
    from mathutils import Vector
    cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler(); sc.camera=cam; cam.data.lens=60
    s=bpy.data.objects.new('s',bpy.data.lights.new('s','SUN')); s.data.energy=3; s.rotation_euler=(.9,.6,.3); sc.collection.objects.link(s); sc.world=bpy.data.worlds.new('w'); sc.view_settings.view_transform='Raw'
    sc.render.resolution_x=sc.render.resolution_y=600; cycles_setup(False,64)
    def ren(n):
        sc.render.image_settings.file_format='PNG'; sc.render.filepath=W0+f'/r_{n}.png'; t=time.time(); bpy.ops.render.render(write_still=True); b=bpy.data.images.load(sc.render.filepath); a=pixels(b)[...,0].copy(); return a,time.time()-t
    gm=bpy.data.materials.new('g'); high.data.materials.clear(); high.data.materials.append(gm); low.hide_render=True; ref,_=ren('high'); high.hide_render=True; low.hide_render=False; low.data.materials.clear(); low.data.materials.append(gm); a,_=ren('low'); print('low plain rmse',((a-ref)**2).mean()**.5)
    kd={}
    for p in bpy.types.ShaderNodeNormalMap.bl_rna.properties:
        if p.identifier in('convention','base'): print(p.identifier,'default',p.default)
    print('new node',(lambda n:(n.convention,n.base))(bpy.data.materials['g'].node_tree.nodes.new('ShaderNodeNormalMap')))
    for conv in ('OPENGL','DIRECTX'):
      for base in ('ORIGINAL','DISPLACED'):
        for sub in (0,5):
            o=grid(5); o.hide_render=False; low.hide_render=True
            if sub: m=o.modifiers.new('s','SUBSURF'); m.subdivision_type='SIMPLE'; m.levels=m.render_levels=sub
            m=build_material(o,N,H,0,1); k=next(n for n in m.node_tree.nodes if n.type=='NORMAL_MAP'); k.convention=conv; k.base=base
            if not sub: out=next(n for n in m.node_tree.nodes if n.type=='OUTPUT_MATERIAL'); m.node_tree.links.remove(out.inputs['Displacement'].links[0])
            a,t=ren(f'v_{conv}_{base}_{sub}'); d=abs(a-ref); print(conv,base,'disp+sub' if sub else 'nodisp','rmse %.4f median|d| %.4f'%(((a-ref)**2).mean()**.5,np.median(d[ref>.1])),flush=True); bpy.data.objects.remove(o)
    return
    for name,nm,sub,meth in (('normal',N,0,'BUMP'),('normal_dispnode_bump',N,0,'BUMP+'),('normal_dispnode_DISPLACEMENT_nosub',N,0,'DISPLACEMENT'),('disp_sub5',None,5,'DISPLACEMENT'),('disp_sub5_normal',N,5,'DISPLACEMENT')):
        o=grid(5); o.hide_render=False; low.hide_render=True
        if sub: m=o.modifiers.new('s','SUBSURF'); m.subdivision_type='SIMPLE'; m.levels=m.render_levels=sub
        m=build_material(o,nm,H,0,1); m.displacement_method='BUMP' if meth[0]=='B' else meth
        if meth=='BUMP': out=next(n for n in m.node_tree.nodes if n.type=='OUTPUT_MATERIAL'); m.node_tree.links.remove(out.inputs['Displacement'].links[0])
        a,t=ren(name); print(name,'%.1fs'%t,'rmse vs high %.4f'%((a-ref)**2).mean()**.5,flush=True); bpy.data.objects.remove(o)
for f in (renders,): sec(f)
