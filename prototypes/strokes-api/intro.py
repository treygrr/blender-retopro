import bpy,sys
print(bpy.app.version_string)
def dump(t,flt=None):
    print("==",t.__name__ if hasattr(t,'__name__') else t)
    for p in t.bl_rna.properties:
        if flt and not any(f in p.identifier for f in flt): continue
        s=p.identifier+":"+p.type
        if p.type=='ENUM': s+=str([e.identifier for e in p.enum_items])
        if p.type=='POINTER' or p.type=='COLLECTION': s+="->"+p.fixed_type.identifier
        print("  ",s, "|",p.description[:90])
    for f in t.bl_rna.functions: print("   fn",f.identifier,[(a.identifier,a.type) for a in f.parameters])
T=bpy.types
for n in ['GreasePencil','GreasePencilLayers','GreasePencilLayer','GreasePencilFrames','GreasePencilFrame','GreasePencilDrawing','CurvePaintSettings','Annotation','AnnotationLayer','AnnotationFrame','AnnotationStroke','AnnotationStrokes','AnnotationStrokePoint','GPencilSculptSettings','MaterialGPencilStyle','Curves']:
    t=getattr(T,n,None); 
    if t is None: print("MISSING",n)
    else: dump(t)
print([x for x in dir(T) if 'reasePencil' in x or 'nnotation' in x or 'GPencil' in x])
dump(T.ToolSettings,['pencil','annotation','snap','curve_paint','mirror','symm'])
dump(T.View3DOverlay,['gpencil','annot'])
dump(T.Brush,['stroke_type','gpencil'])
dump(T.Object,['use_grease','mirror','symm','use_mesh','in_front'])
dump(T.Mesh,['mirror'])
for o in ['grease_pencil','gpencil','curves','sculpt_curves','paint']:
    print(o,dir(getattr(bpy.ops,o)))
print([x for x in dir(bpy.ops.object) if 'grease' in x or 'mode' in x or 'pencil' in x])
print('curve.draw' , 'draw' in dir(bpy.ops.curve))
for op in [bpy.ops.object.grease_pencil_add,bpy.ops.object.mode_set,bpy.ops.grease_pencil.brush_stroke,bpy.ops.grease_pencil.erase_box if hasattr(bpy.ops.grease_pencil,'erase_box') else bpy.ops.grease_pencil.erase_lasso,bpy.ops.gpencil.annotate,bpy.ops.curve.draw]:
    try:
        r=op.get_rna_type(); print(r.identifier,[(p.identifier,[e.identifier for e in p.enum_items] if p.type=='ENUM' else p.type) for p in r.properties])
    except Exception as e: print(op,e)
