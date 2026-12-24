"""Runs Blender's own QuadriFlow in a second, headless Blender: same contract as the native engine."""
import json, os, sys, importlib.util
import bpy


def ev(kind, progress, message):
    print(json.dumps({"event": kind, "progress": progress, "message": message}), flush=True)


src, dst, faces, seed = sys.argv[sys.argv.index("--") + 1:]
spec = importlib.util.spec_from_file_location(
    "mesh_io", os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "mesh_io.py"))
mesh_io = importlib.util.module_from_spec(spec); spec.loader.exec_module(mesh_io)
import numpy as np

ev("progress", 0.05, "Loading mesh")
me = mesh_io.build_mesh("in", *mesh_io.read_rpm(src))
ob = bpy.data.objects.new("in", me)
bpy.context.collection.objects.link(ob)
bpy.context.view_layer.objects.active = ob
ob.select_set(True)
ev("progress", 0.1, "QuadriFlow solving")
try:
    res = bpy.ops.object.quadriflow_remesh(mode='FACES', target_faces=int(faces), seed=int(seed),
                                          use_mesh_symmetry=False)
except RuntimeError as ex:
    ev("error", 0, str(ex).replace("Error: ", "").strip()); sys.exit(3)
if res != {'FINISHED'}:
    ev("error", 0, "QuadriFlow could not remesh this surface"); sys.exit(3)
me = ob.data
co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
corners = np.empty(len(me.loops), np.int32); me.loops.foreach_get("vertex_index", corners)
starts = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get("loop_start", starts)
mesh_io.write_rpm(dst, co, corners, np.append(starts, len(corners)))
ev("done", 1, "OK")
