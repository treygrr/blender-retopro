import sys; W=sys.argv[-1]; sys.path.insert(0,W)
import bpy
bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
ob=G.find_guides(bpy.data.objects["hi"])
def dump(d,i=1):
    for a in d.attributes:
        v=a.data[min(i,len(a.data)-1)]; print("AT  ",a.name,a.data_type,a.domain,getattr(v,'value',None) if hasattr(v,'value') else getattr(v,'vector',None) if hasattr(v,'vector') else getattr(v,'color',None))
print("AT ours"); dump(ob.data.layers["Flow"].frames[0].drawing)
bpy.ops.object.grease_pencil_add(type='STROKE'); s=bpy.context.object; print("AT builtin"); dump(s.data.layers[0].frames[0].drawing) if len(s.data.layers[0].frames[0].drawing.strokes) else dump(s.data.layers[1].frames[0].drawing)
for m in list(ob.data.materials)+list(s.data.materials):
    g=m.grease_pencil; print("AT mat",m.name,"show",g.show_stroke,"fill",g.show_fill,"visible",g.is_stroke_visible,"hide",g.hide,tuple(g.color))
b=bpy.data.brushes["RetoPro Marker"]; print("AT brush",b.gpencil_settings.stroke_type,b.gpencil_settings.brush_draw_mode,b.unprojected_size,b.size,b.use_locked_size)
d=bpy.types.GreasePencilDrawing; print("AT strokeprops",[p for p in dir(ob.data.layers["Flow"].frames[0].drawing.strokes[0]) if not p.startswith('_')])
