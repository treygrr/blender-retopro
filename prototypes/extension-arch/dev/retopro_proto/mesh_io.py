"""Mesh hand-off. Array functions need only numpy; *_blender functions need bpy."""
import numpy as np

MAGIC = b"RPMESH01"   # little endian; header = magic + 4 x uint32 (verts, corners, faces, flags)


def write_rpm(path, co, corners, offsets):
    co = np.ascontiguousarray(co, np.float32); corners = np.ascontiguousarray(corners, np.int32)
    offsets = np.ascontiguousarray(offsets, np.int32)
    with open(path, "wb") as fh:
        fh.write(MAGIC)
        fh.write(np.array([co.size // 3, corners.size, offsets.size - 1, 0], np.uint32).tobytes())
        for a in (co, corners, offsets):
            fh.write(memoryview(a).cast("B"))


def read_rpm(path):
    with open(path, "rb") as fh:
        if fh.read(8) != MAGIC:
            raise ValueError("not an RPMESH01 file")
        nv, nc, nf, _ = (int(x) for x in np.fromfile(fh, np.uint32, 4))
        co = np.fromfile(fh, np.float32, nv * 3)
        corners = np.fromfile(fh, np.int32, nc)
        offsets = np.fromfile(fh, np.int32, nf + 1)
    if co.size != nv * 3 or corners.size != nc or offsets.size != nf + 1:
        raise ValueError("truncated mesh file")
    if nc and (corners.min() < 0 or corners.max() >= nv or offsets[0] != 0 or offsets[-1] != nc
               or np.any(np.diff(offsets) < 3)):
        raise ValueError("corrupt mesh indices")
    return co.reshape(-1, 3), corners, offsets


def _apply(matrix, co):
    m = np.array(matrix, np.float64)
    return (co.astype(np.float64) @ m[:3, :3].T + m[:3, 3]).astype(np.float32)


def read_object_triangles(obj, depsgraph):
    """World-space verts (n,3) and triangles (m,3) of the evaluated object. Requires Object mode."""
    ob_eval = obj.evaluated_get(depsgraph)
    me = ob_eval.to_mesh()
    try:
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        me.calc_loop_triangles()
        tris = np.empty(len(me.loop_triangles) * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
    finally:
        ob_eval.to_mesh_clear()
    tris = tris.reshape(-1, 3)
    if obj.matrix_world.determinant() < 0.0:
        tris = tris[:, ::-1]          # mirrored object: keep normals pointing outward
    return _apply(obj.matrix_world, co.reshape(-1, 3)), tris


def build_mesh(name, co, corners, offsets, matrix_world=None):
    """New Mesh datablock from flat arrays; world-space input is moved into matrix_world's space."""
    import bpy
    if matrix_world is not None:
        co = _apply(matrix_world.inverted(), co)   # raises ValueError on a singular matrix
        if matrix_world.determinant() < 0.0:
            face = np.repeat(np.arange(offsets.size - 1), np.diff(offsets))
            idx = offsets[face] + offsets[face + 1] - 1 - np.arange(corners.size)
            corners = corners[idx]
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co)); me.loops.add(len(corners)); me.polygons.add(len(offsets) - 1)
    me.vertices.foreach_set("co", np.ascontiguousarray(co, np.float32).ravel())
    me.loops.foreach_set("vertex_index", np.ascontiguousarray(corners, np.int32))
    me.polygons.foreach_set("loop_start", np.ascontiguousarray(offsets[:-1], np.int32))
    me.update(calc_edges=True)
    if me.validate(verbose=False):
        print("RetoPro: result mesh needed repair")
    return me
