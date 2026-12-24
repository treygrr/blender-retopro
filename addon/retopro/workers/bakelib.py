# SPDX-License-Identifier: GPL-3.0-or-later
"""Cage, bake passes and image files for bake_worker.py. Runs in a child Blender and may change everything there.

Images are (height, width[, channels]) arrays with row 0 at v = 0, as in core/raster.py.
"""
from __future__ import annotations

import os

import bpy
import numpy as np
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

from retopro.core import mesh_bridge, raster
from retopro.core.constants import ATTR_GENERATED

CAGE_SAMPLES = 20000
PNG_LEVEL = 3                   # of 9
DEPTHS = {'PNG8': ('png', 'uint8'), 'PNG16': ('png', 'uint16'), 'EXR32': ('openexr', 'float')}

# What a node must be called to have its colour read directly: node type -> identifier of its colour input.
_READABLE = {'BSDF_PRINCIPLED': 'Base Color', 'BSDF_DIFFUSE': 'Color', 'EMISSION': 'Color'}
_NO_COLOR = (0.8, 0.8, 0.8, 1.0)
_GENERATED = ATTR_GENERATED             # attribute with the generated texture coordinates
# Textures that use generated coordinates when nothing is connected to their Vector input.
_PROCEDURAL = {'TEX_NOISE', 'TEX_VORONOI', 'TEX_WAVE', 'TEX_MAGIC', 'TEX_GRADIENT', 'TEX_CHECKER', 'TEX_BRICK',
               'TEX_GABOR'}


# ------------------------------------------------------------------------------------------- objects

def _read(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width) if width > 1 else values


def _transform(me, matrix: Matrix) -> None:
    """Apply `matrix` to a mesh. Unlike `Mesh.transform` it keeps custom normals right and faces pointing outward."""
    mirrored = matrix.determinant() < 0.0

    def corners():
        return _read(me.loops, 'vertex_index', 1, np.int32)

    faces = np.repeat(np.arange(len(me.polygons)), _read(me.polygons, 'loop_total', 1, np.int32))
    custom = None
    if me.has_custom_normals:
        inverse = np.linalg.inv(np.array(matrix.to_3x3(), np.float64))
        custom = raster.normalize(_read(me.corner_normals, 'vector', 3).astype(np.float64) @ inverse)
        before = corners()
    me.transform(matrix)
    if mirrored:
        me.flip_normals()
    if custom is not None:
        after = corners()               # flipping reorders the corners of a face
        ordered = np.empty_like(custom)
        ordered[np.lexsort((after, faces))] = custom[np.lexsort((before, faces))]
        me.normals_split_custom_set(ordered.tolist())
    me.update()


def rebuild(context, obj, name: str):
    """A plain new object that looks like `obj`: evaluated mesh, no modifiers, parents, animation or visibility
    settings, and scale 1, so that lengths in its space are world lengths. The caller removes the old one."""
    me = mesh_bridge.flatten(context, obj, name)
    for i, slot in enumerate(obj.material_slots):       # materials that hang on the object instead of on the mesh
        if slot.link == 'OBJECT':
            while len(me.materials) <= i:
                me.materials.append(None)
            me.materials[i] = slot.material
    matrix = obj.matrix_world.copy()
    rigid = mesh_bridge.rigid_matrix(obj)
    rest = rigid.inverted() @ matrix
    if max(abs(rest[r][c] - (r == c)) for r in range(4) for c in range(4)) > 1e-6:
        _transform(me, rest)
    new = bpy.data.objects.new(name, me)
    new.matrix_world = rigid
    mesh_bridge.carry_object_values(new, obj)           # one material can be tinted by the colour of each object
    context.scene.collection.objects.link(new)
    context.view_layer.update()
    return new


class Surface:
    """Triangles of an object in world space."""

    def __init__(self, obj, uv_layer: str = '') -> None:
        me = obj.data
        me.calc_loop_triangles()
        matrix = np.array(obj.matrix_world, np.float64)
        co = _read(me.vertices, 'co', 3).astype(np.float64)
        self.co = co @ matrix[:3, :3].T + matrix[:3, 3]
        self.tris = _read(me.loop_triangles, 'vertices', 3, np.int32)
        self.used = np.zeros(len(co), bool)             # without loose vertices, which rays cannot hit
        self.used[self.tris] = True
        box = self.co[self.used]
        self.diagonal = float(np.linalg.norm(np.ptp(box, axis=0)))
        if uv_layer:
            loops = _read(me.loop_triangles, 'loops', 3, np.int32)
            self.faces = _read(me.loop_triangles, 'polygon_index', 1, np.int32)
            self.uv = _read(me.uv_layers[uv_layer].uv, 'vector', 2).astype(np.float64)[loops]
            normals = _read(me.corner_normals, 'vector', 3).astype(np.float64) @ matrix[:3, :3].T
            self.normals = normals[loops]


def prepare_low(low, uv_layer: str):
    """Select the UV map and give the low-res one material. Returns the image node that receives the bakes."""
    me = low.data
    layer = me.uv_layers[uv_layer]
    me.uv_layers.active = layer
    layer.active_render = True
    material = bpy.data.materials.new("bake target")
    if material.node_tree is None:
        material.use_nodes = True
    node = material.node_tree.nodes.new('ShaderNodeTexImage')
    material.node_tree.nodes.active = node
    me.materials.clear()
    me.materials.append(material)
    me.polygons.foreach_set('material_index', np.zeros(len(me.polygons), np.int32))
    return node


# ---------------------------------------------------------------------------------------------- cage

def auto_cage(low: Surface, high: Surface, seed: int = 0) -> dict:
    """Ray start and length that reach every part of the high-res, from its distances to the low-res."""
    tree = BVHTree.FromPolygons(low.co.tolist(), low.tris.tolist(), all_triangles=True)
    points = high.co[high.used]
    if len(points) > CAGE_SAMPLES:
        points = points[np.random.default_rng(seed).choice(len(points), CAGE_SAMPLES, replace=False)]
    distance = np.zeros(len(points))
    for i, point in enumerate(points.tolist()):
        near, normal, _index, d = tree.find_nearest(point)
        side = sum((p - q) * n for p, q, n in zip(point, near, normal))
        distance[i] = d if side >= 0.0 else -d
    outward, inward = max(float(distance.max()), 0.0), max(float(-distance.min()), 0.0)
    pad = 0.002 * high.diagonal
    extrusion = 1.2 * outward + pad
    return {'mode': 'AUTO', 'extrusion': extrusion, 'ray_distance': extrusion + 1.5 * inward + pad,
            'max_outward': outward, 'max_inward': inward, 'diagonal': high.diagonal}


# ------------------------------------------------------------------------------------------------ UV

def check_uv(low: Surface, resolution: int) -> tuple[np.ndarray, dict]:
    """The texels inside UV faces, (resolution, resolution) bool, and what is wrong with the UV map."""
    a, b, c = low.uv[:, 0], low.uv[:, 1], low.uv[:, 2]
    area = ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])) / 2
    flipped = len(np.unique(low.faces[area < -1e-12]))
    count = raster.coverage_count(low.uv, resolution)
    covered = count > 0
    overlap = float((count > 1).sum() / max(covered.sum(), 1))
    # A face with a corner outside the image is baked in part or not at all: only the tile 0 to 1 is written.
    beyond = ((low.uv < -1e-5) | (low.uv > 1.0 + 1e-5)).any(axis=(1, 2))
    outside = len(np.unique(low.faces[beyond]))
    return covered, {'flipped': flipped, 'overlap_ratio': overlap, 'out_of_bounds': outside}


# --------------------------------------------------------------------------------------------- baking

def setup_cycles(context, ao_distance: float) -> None:
    """Cycles on the CPU: the first bake on a Metal GPU took over 100 seconds."""
    scene = context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.world = bpy.data.worlds.new("bake")           # an empty scene has none, and the AO distance lives there
    scene.world.light_settings.distance = ao_distance


def bake(context, low, high, node, kind: str, resolution: int, cage: dict, samples: int,
         pass_filter: set[str] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """One selected-to-active bake. Returns the image (h, w, 3) float32 and which texels have a value.

    Those are the texels whose ray has hit the high-res, except for NORMAL, which gives a flat normal for a miss.
    """
    # `is_data` gives the image the data space of the OpenColorIO configuration in use. No name is set: a studio
    # configuration (the OCIO variable, which the worker inherits) need not have one called 'Non-Color'.
    image = bpy.data.images.new("bake", resolution, resolution, alpha=True, float_buffer=True, is_data=True)
    try:
        node.image = image
        context.scene.cycles.samples = samples
        for obj in context.selected_objects:
            obj.select_set(False)
        high.select_set(True)
        low.select_set(True)
        context.view_layer.objects.active = low
        options = {} if pass_filter is None else {'pass_filter': pass_filter}
        # The extrusion is in the low-res's own units and the ray distance in world units. Scale 1 makes them equal.
        # No margin: `Margin` adds it, because it also has to fill texels that no ray has reached.
        result = bpy.ops.object.bake(
            type=kind, use_selected_to_active=True, use_cage=False, cage_extrusion=cage['extrusion'],
            max_ray_distance=cage['ray_distance'], margin=0, margin_type='EXTEND', use_clear=True,
            target='IMAGE_TEXTURES', save_mode='INTERNAL', **options)
        if result != {'FINISHED'}:
            raise RuntimeError("Blender did not finish the bake")
        pixels = np.empty(resolution * resolution * 4, np.float32)
        image.pixels.foreach_get(pixels)
    finally:
        node.image = None
        bpy.data.images.remove(image)
    pixels = pixels.reshape(resolution, resolution, 4)
    hit = pixels[..., 3] > 0.5
    rgb = pixels[..., :3].copy()
    bad = ~np.isfinite(rgb).all(2)
    if bad.any():
        hit &= ~bad
        rgb[bad] = 0.0
    return rgb, hit


class Margin:
    """Extends images beyond the valid texels, also into gaps between them.

    Gives what `raster.dilate` gives, but the way outward is worked out only once for all maps, which is most of the
    work at 4K and above.
    """

    def __init__(self, valid: np.ndarray, pixels: int) -> None:
        self.valid = valid
        height, width = valid.shape
        w = width + 2                                   # with a border, so that every texel has eight neighbours
        inside = np.zeros((height + 2, w), bool)
        inside[1:-1, 1:-1] = True
        inside = inside.ravel()
        known = np.pad(valid, 1).ravel()
        around = np.array([1, -1, w, -w, w + 1, w - 1, 1 - w, -w - 1])

        def index(padded):
            return (padded // w - 1) * width + padded % w - 1

        self.rings: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []    # texels, their neighbours, weights
        # The texels just outside the valid ones, found by shifting the mask: far fewer than all valid ones.
        v = np.pad(valid, 1)
        wide = v.copy()
        wide[1:] |= v[:-1]
        wide[:-1] |= v[1:]
        rows = wide.copy()
        wide[:, 1:] |= rows[:, :-1]
        wide[:, :-1] |= rows[:, 1:]
        new = np.flatnonzero(wide.ravel() & inside & ~known) if valid.any() else np.empty(0, np.int64)
        for _ in range(pixels):
            if not len(new):
                break
            near = new[:, None] + around
            weight = known[near].astype(np.float32)
            weight /= weight.sum(1, keepdims=True)
            self.rings.append((index(new), np.where(weight > 0.0, index(near), 0), weight))
            known[new] = True
            near = near.ravel()
            new = np.unique(near[inside[near] & ~known[near]])
        self.rest = ~known.reshape(height + 2, w)[1:-1, 1:-1]

    def apply(self, image: np.ndarray, empty) -> np.ndarray:
        """Fill the margin of `image`, set everything beyond it to `empty`, in place, and return it."""
        flat = image.reshape(self.valid.size, -1)       # a view: images are contiguous here
        for texels, near, weight in self.rings:
            flat[texels] = np.einsum('ijk,ij->ik', flat[near], weight)
        image[self.rest] = empty
        return image


def encode_normals(rgb: np.ndarray, margin: Margin, convention: str) -> np.ndarray:
    """Baked tangent normals as colours 0..1, unit length also where samples were averaged."""
    rgb *= 2.0
    rgb -= 1.0
    margin.apply(rgb, (0.0, 0.0, 1.0))
    length = np.linalg.norm(rgb, axis=2, keepdims=True)
    rgb /= np.maximum(length, 1e-6)
    rgb[length[..., 0] < 1e-6] = (0.0, 0.0, 1.0)
    if convention == 'DIRECTX':
        rgb[..., 1] *= -1.0
    rgb *= 0.5
    rgb += 0.5
    return rgb


def height_from_position(low: Surface, position: np.ndarray, hit: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Signed distance (h, w) of the baked world positions from the low-res along its interpolated normals."""
    size = hit.shape[0]
    height = np.zeros(size * size, np.float32)
    valid = np.zeros(size * size, bool)
    position, hit = position.reshape(-1, 3), hit.ravel()
    corners = low.co[low.tris]
    # In portions, so that an 8K map does not need many gigabytes. The boxes give an upper limit for the texels.
    texels = np.cumsum(np.prod(np.ptp(np.clip(low.uv, 0.0, 1.0), axis=1) * size + 1.0, axis=1))
    part = (texels // 16_000_000).astype(np.int64)
    # Where UV faces lie on top of each other (stacked or mirrored islands, which Use My UVs allows), Blender's bake
    # keeps the position of the LAST triangle that covers a texel. The height must be measured from that same triangle,
    # or it is the distance between two different parts of the model. `rasterize` gives a texel to the first triangle
    # of its input, so the triangles go in backwards, and the portions are taken from the last to the first.
    for start in np.unique(part, return_index=True)[1][::-1]:
        count = int((part == part[start]).sum())
        those = slice(start, start + count)
        texel, tri, bary = raster.rasterize(low.uv[those][::-1], size, size)
        tri = count - 1 - tri
        keep = hit[texel] & ~valid[texel]
        texel, tri, bary = texel[keep], tri[keep], bary[keep]
        normal = raster.normalize(raster.lerp(low.normals[those], tri, bary))
        offset = position[texel].astype(np.float64) - raster.lerp(corners[those], tri, bary)
        height[texel] = np.einsum('ij,ij->i', offset, normal)
        valid[texel] = True
    return height.reshape(size, size), valid.reshape(size, size)


# -------------------------------------------------------------------------------------------- colour

def _feeding(socket):
    """The output socket that feeds `socket`, looking through reroutes, or None when it is not connected."""
    while True:
        link = next((link for link in socket.links if not link.is_muted), None)
        if link is None:
            return None
        if link.from_node.type != 'REROUTE':
            return link.from_socket
        socket = link.from_node.inputs[0]


def _color_input(material):
    """(output node, colour input) of a material whose colour can be read directly, else None."""
    tree = material.node_tree
    output = tree.get_output_node('CYCLES')
    shader = _feeding(output.inputs['Surface']) if output is not None else None
    if shader is None or shader.node.mute or shader.node.type not in _READABLE:
        return None
    return output, shader.node.inputs[_READABLE[shader.node.type]]


def _plain_material(name: str, shader: str, color, attribute: str = ''):
    """A material that shows one colour, or a colour attribute."""
    material = bpy.data.materials.new(name)
    if material.node_tree is None:
        material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    node, output = tree.nodes.new(shader), tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(node.outputs[0], output.inputs['Surface'])
    node.inputs['Color'].default_value = color
    if attribute:
        source = tree.nodes.new('ShaderNodeVertexColor')
        source.layer_name = attribute
        tree.links.new(source.outputs['Color'], node.inputs['Color'])
    return material


def _trees(tree, seen: set):
    if tree is None or tree in seen:
        return
    seen.add(tree)
    yield tree
    for node in tree.nodes:
        if node.type == 'GROUP':
            yield from _trees(node.node_tree, seen)


def _coordinate_nodes(materials) -> list:
    """(node tree, node) of everything that reads object or generated coordinates."""
    seen: set = set()
    return [(tree, node) for material in materials for tree in _trees(material.node_tree if material else None, seen)
            for node in tree.nodes if node.type == 'TEX_COORD' or node.type in _PROCEDURAL]


def store_generated_coordinates(obj) -> None:
    """Put the generated coordinates of the original high-res into an attribute, before `rebuild`. They belong to the
    mesh without modifiers and mirroring, so the new object would get other ones."""
    if not _coordinate_nodes(slot.material for slot in obj.material_slots):
        return
    me = obj.data
    if _GENERATED in me.attributes:                     # the addon has stored them, from the mesh before its modifiers
        return
    if me.library is not None:                          # the attribute cannot be added to linked data
        me = obj.data = me.copy()
    size = np.array(me.texspace_size, np.float64)
    size[np.abs(size) < 1e-12] = 1.0
    values = (_read(me.vertices, 'co', 3) - np.array(me.texspace_location, np.float64)) / (2.0 * size) + 0.5
    me.attributes.new(_GENERATED, 'FLOAT_VECTOR', 'POINT').data.foreach_set('vector', values.astype(np.float32).ravel())


def keep_coordinates(context, high, matrix: Matrix) -> None:
    """Procedural textures keep their place although `rebuild` has applied the modifiers and moved the scale into the
    mesh. `matrix` is the world matrix of the original."""
    anchor = None
    stored = _GENERATED in high.data.attributes         # some modifiers, such as Remesh, drop attributes
    readers: dict = {}                                  # node tree -> socket with the stored coordinates
    for tree, node in _coordinate_nodes(high.data.materials):
        if stored:
            if node.type == 'TEX_COORD':
                targets = [link.to_socket for link in node.outputs['Generated'].links]
            else:
                targets = [] if node.inputs['Vector'].is_linked else [node.inputs['Vector']]
            for target in targets:
                if tree not in readers:
                    reader = tree.nodes.new('ShaderNodeAttribute')
                    reader.attribute_name = _GENERATED
                    readers[tree] = reader.outputs['Vector']
                tree.links.new(readers[tree], target)
        if node.type == 'TEX_COORD' and node.object is None:
            if anchor is None:
                anchor = bpy.data.objects.new("object coordinates", None)
                context.scene.collection.objects.link(anchor)
                anchor.matrix_world = matrix
                context.view_layer.update()
            node.object = anchor


def object_readers(materials) -> list[str]:
    """Names of the materials that read something of the object that the bake cannot give them: its random number,
    its location, or values of an instancer or the view layer. The baked object is a new one, made from the source."""
    seen: set = set()
    names = []
    for material in materials:
        for tree in _trees(material.node_tree if material else None, seen):
            for node in tree.nodes:
                lost = (node.type == 'OBJECT_INFO' and any(node.outputs[name].is_linked for name in
                                                           ('Random', 'Location') if name in node.outputs))
                lost = lost or (node.type == 'ATTRIBUTE' and node.attribute_type in ('INSTANCER', 'VIEW_LAYER')
                                and any(output.is_linked for output in node.outputs))
                if lost and material.name not in names:
                    names.append(material.name)
    return names


def _no_metal(material) -> None:
    """Set Metallic to 0 on every Principled BSDF of a material, also inside its groups: the colour pass of `DIFFUSE`
    is black for metal."""
    for tree in _trees(material.node_tree, set()):
        for node in tree.nodes:
            if node.type == 'BSDF_PRINCIPLED':
                metallic = node.inputs['Metallic']
                for link in list(metallic.links):
                    tree.links.remove(link)
                metallic.default_value = 0.0


def _paint_unused(me, inputs: dict) -> bool:
    """True when the mesh has a colour attribute, but every material shows one plain colour and none reads an
    attribute: the paint is then not in the map, and nothing else would say so."""
    if not len(me.color_attributes):
        return False
    if any(found is None or _feeding(found[1]) is not None for found in inputs.values()):
        return False                                    # a texture or a node tree decides the colour
    seen: set = set()
    return not any(node.type in ('VERTEX_COLOR', 'ATTRIBUTE') for material in inputs
                   for tree in _trees(material.node_tree, seen) for node in tree.nodes)


def prepare_color(high) -> tuple[str, str]:
    """Change the materials of the high-res so that a bake gives its base colour.

    Returns the bake type and a warning code, '' when all is well. Emission carries the colour unchanged. The colour
    pass of `DIFFUSE` is black for metal and a few percent too dark, so it is only the way out when a material cannot
    be read. Then every material is prepared for that pass by itself: a readable one gets a Diffuse BSDF with its
    colour, and the others lose their Metallic value, so that one mixed material does not turn all metal black.
    """
    me = high.data
    used = [material for material in me.materials if material is not None]
    if not used:
        colors = me.color_attributes
        index = colors.render_color_index
        name = colors[index].name if 0 <= index < len(colors) else (colors[0].name if len(colors) else '')
        me.materials.clear()
        me.materials.append(_plain_material("bake colour", 'ShaderNodeEmission', _NO_COLOR, name))
        return 'EMIT', '' if name else 'no_color_source'

    for material in used:
        if material.node_tree is None:                  # an old material without nodes
            color = (*material.diffuse_color[:3], 1.0)
            material.use_nodes = True
            node = next((n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
            if node is not None:
                node.inputs['Base Color'].default_value = color
    inputs = {material: _color_input(material) for material in used}
    readable = all(inputs.values())
    if readable:
        for material, (output, socket) in inputs.items():
            tree = material.node_tree
            emission = tree.nodes.new('ShaderNodeEmission')
            emission.inputs['Strength'].default_value = 1.0
            feed = _feeding(socket)
            if feed is not None:
                tree.links.new(feed, emission.inputs['Color'])
            else:
                emission.inputs['Color'].default_value = socket.default_value
            tree.links.new(emission.outputs[0], output.inputs['Surface'])
    else:
        for material, found in inputs.items():
            if found is None:
                _no_metal(material)
                continue
            output, socket = found
            tree = material.node_tree
            diffuse = tree.nodes.new('ShaderNodeBsdfDiffuse')
            feed = _feeding(socket)
            if feed is not None:
                tree.links.new(feed, diffuse.inputs['Color'])
            else:
                diffuse.inputs['Color'].default_value = socket.default_value
            tree.links.new(diffuse.outputs[0], output.inputs['Surface'])
    unused = readable and _paint_unused(me, inputs)
    if len(used) < len(me.materials):
        grey = _plain_material("bake grey", 'ShaderNodeEmission' if readable else 'ShaderNodeBsdfDiffuse', _NO_COLOR)
        for i, material in enumerate(me.materials):
            if material is None:
                me.materials[i] = grey
    if not readable:
        return 'DIFFUSE', 'color_approximate'
    return 'EMIT', 'paint_unused' if unused else ''


def linear_to_srgb(image: np.ndarray) -> np.ndarray:
    image = np.clip(image, 0.0, 1.0)
    return np.where(image <= 0.0031308, 12.92 * image, 1.055 * np.power(image, 1.0 / 2.4) - 0.055).astype(np.float32)


# --------------------------------------------------------------------------------------------- files

def write_image(path: str, image: np.ndarray, form: str, srgb: bool = False) -> None:
    """Write through `<path>.part`, so that a file with the final name is always complete."""
    import OpenImageIO as oiio
    file_format, depth = DEPTHS[form]
    pixels = np.ascontiguousarray(np.flipud(image.reshape(*image.shape[:2], -1)))
    spec = oiio.ImageSpec(pixels.shape[1], pixels.shape[0], pixels.shape[2], depth)
    if file_format == 'openexr':
        spec.attribute('compression', 'zip')
    else:
        spec.attribute('png:compressionLevel', PNG_LEVEL)
        # Without this, data maps are tagged as sRGB too, and some programs would convert their values.
        spec.attribute('oiio:ColorSpace', 'sRGB' if srgb else 'raw')
    part = path + ".part"
    out = oiio.ImageOutput.create(file_format)
    if out is None:
        raise OSError(f"Cannot write {file_format} files: {oiio.geterror()}")
    opened = out.open(part, spec)
    written = opened and out.write_image(pixels)
    reason = out.geterror()
    closed = out.close() if opened else False
    if not (written and closed):
        raise OSError(f"Cannot write {os.path.basename(path)}: {reason or out.geterror() or 'unknown reason'}")
    os.replace(part, path)
