import sys; W=sys.argv[-1]; sys.path.insert(0,W)
import bpy
bpy.ops.wm.open_mainfile(filepath=W+"/t.blend",load_ui=True)
import retopro_guides as G
C=bpy.context; hi=bpy.data.objects["hi"]; ob=G.find_guides(hi); m=ob.modifiers[0]
print("M",[(p.identifier,str(getattr(m,p.identifier))[:40]) for p in m.bl_rna.properties])
m.show_viewport=True
def cnt(t): 
    C.view_layer.update(); e=ob.evaluated_get(C.evaluated_depsgraph_get()).data; print("M",t,[(l.name,[(len(l.current_frame().drawing.strokes),[round(s.points[0].position.x,2) for s in l.current_frame().drawing.strokes])] if l.current_frame() else None) for l in e.layers])
cnt("key -100000"); 
for l in ob.data.layers: l.frames.copy(l.frames[0].frame_number,1)
cnt("key 1"); m.object=None; cnt("no object"); 
