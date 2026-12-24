# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake: the maps themselves against ray casts and known colours, the job, the manifest and the screen."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest.mock

import bpy
import numpy as np
from mathutils import Euler, Matrix
from mathutils.bvhtree import BVHTree

import assets
from harness import RetoProTest, addon_module, screen_text, texts

SIZE = 1024             # the smallest resolution that the settings offer


# -- images and meshes as arrays -------------------------------------------------------------------------------------

def read_image(path: str):
    """(h, w, channels) float32 with row 0 at v = 0, and the pixel type of the file."""
    import OpenImageIO as oiio
    source = oiio.ImageInput.open(path)
    assert source is not None, f'{path}: {oiio.geterror()}'
    pixels, depth = source.read_image('float'), str(source.spec().format)
    source.close()
    return np.flipud(pixels.reshape(pixels.shape[0], pixels.shape[1], -1)), depth


def get(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width)


def bilinear(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    size = np.array([image.shape[1], image.shape[0]])
    p = np.clip(uv * size - .5, 0, size - 1.001)
    i = p.astype(int)
    f = p - i
    x, y, fx, fy = i[:, 0], i[:, 1], f[:, :1], f[:, 1:]
    return ((image[y, x] * (1 - fx) + image[y, x + 1] * fx) * (1 - fy)
            + (image[y + 1, x] * (1 - fx) + image[y + 1, x + 1] * fx) * fy)


class Samples:
    """Random points on the low-res in world space, and the source surface that a ray along the normal finds there."""

    def __init__(self, low, source, cage: dict, layer: str = 'RetoProUV', count: int = 20000):
        me = low.data
        me.calc_loop_triangles()
        me.calc_tangents(uvmap=layer)
        verts = get(me.loop_triangles, 'vertices', 3, np.int32)
        loops = get(me.loop_triangles, 'loops', 3, np.int32)
        m = np.array(low.matrix_world, float)
        co = (get(me.vertices, 'co', 3).astype(float) @ m[:3, :3].T + m[:3, 3])[verts]
        rng = np.random.default_rng(1)
        area = np.linalg.norm(np.cross(co[:, 1] - co[:, 0], co[:, 2] - co[:, 0]), axis=1)
        tri = rng.choice(len(area), count, p=area / area.sum())
        r = rng.random((count, 2))
        r[r.sum(1) > 1] = 1 - r[r.sum(1) > 1]
        bary = np.stack([1 - r.sum(1), r[:, 0], r[:, 1]], 1)

        def lerp(corner_values):
            return np.einsum('ij,ijk->ik', bary, corner_values[tri])

        def unit(v):
            return v / np.linalg.norm(v, axis=1, keepdims=True)
        rotation = m[:3, :3].T
        self.point = lerp(co)
        self.normal = unit(lerp(get(me.corner_normals, 'vector', 3).astype(float)[loops]) @ rotation)
        self.uv = lerp(get(me.uv_layers[layer].uv, 'vector', 2).astype(float)[loops])
        self.tangent = lerp(get(me.loops, 'tangent', 3).astype(float)[loops]) @ rotation
        self.sign = get(me.loops, 'bitangent_sign', 1).astype(float)[loops[tri, 0]]
        me.free_tangents()

        world, tris = addon_module('core.mesh_bridge').world_triangles(bpy.context, source)
        tree = BVHTree.FromPolygons(world.tolist(), tris.tolist(), all_triangles=True)
        start = self.point + self.normal * cage['extrusion']
        self.height, self.hit = np.full(count, np.nan), np.zeros((count, 3))
        face = np.zeros(count, int)
        for i, (a, d) in enumerate(zip(start.tolist(), (-self.normal).tolist())):
            where, _normal, index, distance = tree.ray_cast(a, d, cage['ray_distance'])
            if where is not None:
                self.height[i], self.hit[i], face[i] = cage['extrusion'] - distance, where, index
        self.ok = np.isfinite(self.height)
        corners = world[tris].astype(float)
        flat = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        smooth = np.zeros_like(world, float)
        for k in range(3):
            np.add.at(smooth, tris[:, k], flat)
        weight = 1 / np.maximum(np.linalg.norm(corners[face] - self.hit[:, None], axis=2), 1e-9) ** 2
        self.source_normal = unit(np.einsum('ij,ijk->ik', weight, unit(smooth)[tris[face]]))

    def height_error(self, image: np.ndarray, midlevel: float = 0.0, scale: float = 1.0) -> np.ndarray:
        return np.abs((bilinear(image, self.uv)[:, 0] - midlevel) * scale - self.height)[self.ok]

    def normal_error(self, image: np.ndarray | None) -> np.ndarray:
        """Degrees between the shaded and the true source normal; None is the plain low-res."""
        n = self.normal
        if image is not None:
            c = bilinear(image, self.uv)[:, :3] * 2 - 1
            n = (c[:, :1] * self.tangent + c[:, 1:2] * self.sign * np.cross(self.normal, self.tangent)
                 + c[:, 2:3] * self.normal)
            n /= np.linalg.norm(n, axis=1, keepdims=True)
        return np.degrees(np.arccos(np.clip((n * self.source_normal).sum(1), -1, 1)))[self.ok]


def material(name: str, color=None, metallic: float = 0.0):
    """A Principled material and its Principled node."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    node = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    if color is not None:
        node.inputs['Base Color'].default_value = (*color, 1)
    node.inputs['Metallic'].default_value = metallic
    return mat, node


def to_srgb(c):
    c = np.asarray(c, float)
    return np.where(c <= .0031308, 12.92 * c, 1.055 * np.maximum(c, 0) ** (1 / 2.4) - .055)


class BakeCase(RetoProTest):
    def setUp(self):
        super().setUp()
        self.api, self.ops = addon_module('bake.api'), addon_module('bake.ops')
        self.step = addon_module('bake.step').STEP

    @property
    def props(self):
        return self.settings.bake

    def choose(self, *maps, **values):
        """Settings for a quick bake of these maps into self.tmp('out')."""
        for name in ('normal', 'height', 'ao', 'color'):
            setattr(self.props, f'use_{name}', name.upper() in maps)
        self.props.resolution = str(SIZE)
        self.props.output_dir = self.tmp('out')
        for name, value in values.items():
            setattr(self.props, name, value)

    def bake(self, *maps, **values) -> dict:
        self.choose(*maps, **values)
        self.assertEqual(bpy.ops.retopro.bake(), {'FINISHED'})
        return self.api.last_bake(self.ctx)

    def image(self, kind: str) -> np.ndarray:
        return read_image(self.api.map_info(self.ctx, kind)['file'])[0]

    def used(self, low, layer: str = 'RetoProUV') -> np.ndarray:
        """Texels inside UV faces."""
        me = low.data
        me.calc_loop_triangles()
        uv = get(me.uv_layers[layer].uv, 'vector', 2)[get(me.loop_triangles, 'loops', 3, np.int32)]
        return addon_module('core.raster').coverage_count(uv, SIZE) > 0

    def codes(self, manifest: dict) -> set:
        return {w['code'] for w in manifest['warnings']}


class MapTest(BakeCase):
    """What is in the images."""

    def check_geometry(self, source, low):
        manifest = self.bake('NORMAL', 'HEIGHT')
        cage = manifest['maps']['HEIGHT']['cage']
        truth = Samples(low, source, cage)
        self.assertGreater(truth.ok.mean(), .98)
        diagonal = cage['diagonal']
        error = truth.height_error(self.image('HEIGHT')) / diagonal
        normal, plain = truth.normal_error(self.image('NORMAL')), truth.normal_error(None)
        print(f'\n  {source.name}: height error / diagonal mean {error.mean():.1e} p99 {np.percentile(error, 99):.1e}, '
              f'range {np.nanmin(truth.height) / diagonal:.4f} to {np.nanmax(truth.height) / diagonal:.4f}; normal '
              f'{normal.mean():.2f} deg, without map {plain.mean():.2f}')
        self.assertLess(error.mean(), 1e-4)
        self.assertLess(np.percentile(error, 99), 1e-3)
        self.assertGreater(np.abs(truth.height[truth.ok]).max() / diagonal, 3e-3, 'there must be something to measure')
        self.assertLess(normal.mean(), .2 * plain.mean())
        self.assertLess(manifest['maps']['NORMAL']['miss_ratio'], .001)
        self.assertEqual(self.codes(manifest) - {'overlapping_uvs'}, set())

    def test_height_and_normal_against_ray_casts(self):
        source = assets.sculpt_object('Sculpt', 80000)
        low = self.make_low(source, 2000)
        with self.assert_source_untouched(source):
            self.check_geometry(source, low)

    def test_scaled_turned_and_mirrored_source(self):
        source = assets.sculpt_object('Scaled', 80000)
        source.data.shade_smooth()
        source.matrix_world = Matrix.LocRotScale((5, -3, 2), Euler((.4, 1.1, -.7)), (-1.5, .8, 2.5))
        low = self.make_low(source, 2000)
        self.assertEqual(tuple(round(s, 5) for s in low.matrix_world.to_scale()), (1, 1, 1))
        with self.assert_source_untouched(source):
            self.check_geometry(source, low)

    def capsules(self, name: str, nu: int, nz: int, bump: float):
        """Two upright fingers of radius 0.5 with a gap of 0.06 between them."""
        t = np.linspace(0, np.pi, nz + 1)[1:-1]
        ph = 2 * np.pi * np.arange(nu) / nu
        rings = np.stack([np.outer(np.sin(t), np.cos(ph)), np.outer(np.sin(t), np.sin(ph)),
                          np.repeat(np.cos(t)[:, None], nu, 1)], 2).reshape(-1, 3)
        unit = np.vstack([rings, [(0, 0, 1), (0, 0, -1)]])
        co = unit * (.5 + bump * np.sin(23 * unit[:, :1]) * np.cos(19 * unit[:, 2:]))
        co[:, 2] += np.sign(np.round(unit[:, 2], 6))        # pull the halves apart: a capsule
        i, j = (x.ravel() for x in np.meshgrid(np.arange(nz - 2), np.arange(nu), indexing='ij'))
        k = (j + 1) % nu
        a, b, c, d = i * nu + j, (i + 1) * nu + j, (i + 1) * nu + k, i * nu + k
        n, last, j, k = len(rings), (nz - 2) * nu, np.arange(nu), (np.arange(nu) + 1) % nu
        tris = np.vstack([np.stack([a, b, c], 1), np.stack([a, c, d], 1), np.stack([np.full(nu, n), j, k], 1),
                          np.stack([np.full(nu, n + 1), last + k, last + j], 1)])
        obj = assets.to_object(name, np.vstack([co - (.53, 0, 0), co + (.53, 0, 0)]), np.vstack([tris, tris + len(co)]))
        obj.data.shade_smooth()
        return obj

    def test_narrow_gap(self):
        source, low = self.capsules('Fingers', 256, 201, .008), self.capsules('Fingers_retopo', 24, 25, 0)
        self.pick_source(source)
        low.retopro.role, low.retopro.source = 'LOW', source
        addon_module('core.scene').set_link(self.ctx, source, low=low)
        self._smart_uv(low)
        manifest = self.bake('HEIGHT')
        height, used = self.image('HEIGHT')[..., 0], self.used(low)
        self.assertLess(manifest['maps']['HEIGHT']['miss_ratio'], .001)
        self.assertLess(np.abs(height[used]).max(), .03, 'a ray has hit the other finger')
        self.assertGreater(np.abs(height[used]).max(), .005)
        # The scene can tell the difference: a cage that is wider than the gap does hit the other finger.
        self.bake('HEIGHT', cage_mode='MANUAL', cage_extrusion=.2, cage_ray_distance=.4)
        self.assertGreater((np.abs(self.image('HEIGHT')[..., 0][used]) > .03).mean(), .005)

    def test_normal_conventions_and_formats(self):
        source = assets.sculpt_object('Sculpt', 20000)
        low = self.make_low(source, 1000)
        entry = self.bake('NORMAL')['maps']['NORMAL']
        self.assertEqual((entry['convention'], entry['colorspace'], entry['format']), ('OPENGL', 'Non-Color', 'PNG16'))
        path = self.api.map_info(self.ctx, 'NORMAL')['file']
        opengl, depth = read_image(path)
        self.assertEqual((depth, opengl.shape), ('uint16', (SIZE, SIZE, 3)))
        entry = self.bake('NORMAL', normal_convention='DIRECTX')['maps']['NORMAL']
        directx = self.image('NORMAL')
        self.assertEqual(entry['convention'], 'DIRECTX')
        np.testing.assert_allclose(directx[..., [0, 2]], opengl[..., [0, 2]], atol=1e-4)
        np.testing.assert_allclose(directx[..., 1], 1 - opengl[..., 1], atol=1e-4)
        self.assertGreater(opengl[..., 1].std(), .02)
        length = np.linalg.norm(opengl[self.used(low)] * 2 - 1, axis=1)
        self.assertLess(np.abs(length - 1).max(), 1e-3)
        np.testing.assert_allclose(np.unique(opengl.reshape(-1, 3), axis=0, return_counts=True)[0].max(), 1, atol=.01)
        corner = opengl[~self.used(low)]
        self.assertGreater((np.abs(corner - (.5, .5, 1)).max(1) < 1e-4).mean(), .1, 'the rest is a flat normal')

        self.bake('NORMAL', normal_convention='OPENGL', normal_format='EXR32')
        info = self.api.map_info(self.ctx, 'NORMAL')
        exact, depth = read_image(info['file'])
        self.assertEqual((depth, info['file'][-4:]), ('float', '.exr'))
        np.testing.assert_allclose(exact, opengl, atol=1e-4)
        self.bake('NORMAL', normal_format='PNG8')
        self.assertEqual(read_image(path)[1], 'uint8')

    def test_height_scale(self):
        source = assets.sculpt_object('Sculpt', 20000)
        low = self.make_low(source, 1000)
        exr = self.bake('HEIGHT')['maps']['HEIGHT']
        exact, depth = read_image(self.api.map_info(self.ctx, 'HEIGHT')['file'])
        self.assertEqual((exr['midlevel'], exr['scale'], depth, exact.shape), (0, 1, 'float', (SIZE, SIZE, 1)))
        used = self.used(low)
        self.assertAlmostEqual(exr['max'], float(exact[used].max()), 5)
        self.assertAlmostEqual(exr['min'], float(exact[used].min()), 5)
        png = self.bake('HEIGHT', height_format='PNG16')['maps']['HEIGHT']
        coded, depth = read_image(self.api.map_info(self.ctx, 'HEIGHT')['file'])
        self.assertEqual((png['midlevel'], depth), (.5, 'uint16'))
        self.assertAlmostEqual(png['scale'], 2 * max(abs(png['min']), abs(png['max'])), 6)
        self.assertLess(np.abs((coded - png['midlevel']) * png['scale'] - exact).max(), png['scale'] / 60000)

    def test_margin(self):
        low = self.make_low(assets.sculpt_object('Sculpt', 20000), 500)
        inside = self.used(low)
        self.bake('HEIGHT', margin=0)
        bare = np.abs(self.image('HEIGHT')[..., 0]) > 0
        self.bake('HEIGHT', margin=6)
        wide = np.abs(self.image('HEIGHT')[..., 0]) > 0
        self.assertLess((bare & ~inside).mean(), .02)
        self.assertGreater((wide & ~inside).sum(), 3 * (bare & ~inside).sum())

    # -- colour --

    def check_color(self, expected, tolerance: float = 1.0) -> dict:
        """`expected` linear RGB everywhere inside the islands, in steps of 8 bits."""
        manifest = self.bake('COLOR')
        info = self.api.map_info(self.ctx, 'COLOR')
        image, depth = read_image(info['file'])
        self.assertEqual((depth, info['colorspace'], image.shape), ('uint8', 'sRGB', (SIZE, SIZE, 3)))
        low = addon_module('core.scene').find_low(self.ctx)
        error = np.abs(image[self.used(low)] - to_srgb(expected)).max() * 255
        self.assertLessEqual(error, tolerance + 1e-3)
        return manifest

    def test_flat_base_color(self):
        source = assets.to_object('Ball', *assets.sphere(4))
        self.make_low(source, 200)
        mat, node = material('Skin', (.8, .4, .2))
        source.data.materials.append(mat)
        for metallic in (0, 1):
            node.inputs['Metallic'].default_value = metallic
            with self.assert_source_untouched(source):
                self.assertEqual(self.codes(self.check_color((.8, .4, .2))), set())

    def test_mixed_shader_is_approximate(self):
        source = assets.to_object('Ball', *assets.sphere(4))
        self.make_low(source, 200)
        mat, node = material('Mixed', (.8, .4, .2))
        source.data.materials.append(mat)
        tree = mat.node_tree
        mix = tree.nodes.new('ShaderNodeMixShader')
        glossy = tree.nodes.new('ShaderNodeBsdfGlossy')
        tree.links.new(node.outputs[0], mix.inputs[1])
        tree.links.new(glossy.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.get_output_node('ALL').inputs['Surface'])
        mix.inputs[0].default_value = 0
        self.assertEqual(self.codes(self.check_color((.77, .385, .193), 4)), {'color_approximate'})

    def test_object_slot_and_empty_slot(self):
        source = assets.to_object('Ball', *assets.sphere(4))
        self.make_low(source, 200)
        source.data.materials.append(material('On mesh', (1, 0, 0))[0])
        source.material_slots[0].link = 'OBJECT'
        source.material_slots[0].material = material('On object', (.1, .5, .9))[0]
        self.check_color((.1, .5, .9))
        source.data.materials.append(None)
        source.data.polygons.foreach_set('material_index', np.ones(len(source.data.polygons), np.int32))
        self.check_color((.8, .8, .8))

    def check_color_at_hits(self, source, low, color, tolerance: float = 1.0) -> None:
        """`color` gives linear RGB for source positions in local space."""
        manifest = self.bake('COLOR')
        self.assertEqual(self.codes(manifest) - {'overlapping_uvs'}, set())
        truth = Samples(low, source, manifest['maps']['COLOR']['cage'])
        inverse = np.array(source.matrix_world.inverted())
        local = truth.hit @ inverse[:3, :3].T + inverse[:3, 3]
        error = np.abs(bilinear(self.image('COLOR'), truth.uv) - to_srgb(color(local)))[truth.ok] * 255
        print(f'\n  {source.name}: colour error in 1/255 mean {error.mean():.2f} p99 {np.percentile(error, 99):.2f}')
        self.assertLess(error.mean(), tolerance)

    def test_color_attribute(self):
        source = assets.sculpt_object('Painted', 80000)
        with self.assert_source_untouched(source):
            self.check_color_at_hits(source, self.make_low(source, 1000), assets.sculpt_color)

    def test_procedural_texture_keeps_its_place(self):
        """Object coordinates of a scaled source, inside a node group: the worker moves the scale into the mesh."""
        source = assets.to_object('Procedural', *assets.blob(5))
        source.matrix_world = Matrix.LocRotScale((3, 1, 0), Euler((.3, .5, 1)), (1, 2, .5))
        low = self.make_low(source, 1000)
        mat, node = material('Coordinates')
        group = bpy.data.node_groups.new('Coordinates', 'ShaderNodeTree')
        group.interface.new_socket('Vector', in_out='OUTPUT', socket_type='NodeSocketVector')
        coordinate, output = group.nodes.new('ShaderNodeTexCoord'), group.nodes.new('NodeGroupOutput')
        group.links.new(coordinate.outputs['Object'], output.inputs[0])
        tree = mat.node_tree
        inner, scale = tree.nodes.new('ShaderNodeGroup'), tree.nodes.new('ShaderNodeVectorMath')
        inner.node_tree = group
        scale.operation = 'MULTIPLY_ADD'
        scale.inputs[1].default_value, scale.inputs[2].default_value = (.3, .3, .3), (.5, .5, .5)
        tree.links.new(inner.outputs[0], scale.inputs[0])
        tree.links.new(scale.outputs[0], node.inputs['Base Color'])
        source.data.materials.append(mat)
        self.check_color_at_hits(source, low, lambda p: .5 + .3 * p)

    def test_unsaved_image(self):
        source = assets.to_object('Ball', *assets.sphere(4))
        self.make_low(source, 200)
        mat, node = material('Textured')
        source.data.materials.append(mat)
        image = bpy.data.images.new('Painted', 8, 8)
        texture = mat.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        mat.node_tree.links.new(texture.outputs['Color'], node.inputs['Base Color'])
        image.pixels[:] = [.5, .5, .5, 1] * 64
        self.assertTrue(image.is_dirty)
        warnings = self.bake('COLOR')['warnings']
        self.assertEqual([w['code'] for w in warnings], ['unsaved_images'])
        self.assertIn('Painted', warnings[0]['message'])
        image.filepath_raw, image.file_format = self.tmp('painted.png'), 'PNG'
        image.save()
        source.data.uv_layers.new(name='UVMap')
        self.assertEqual(self.codes(self.check_color(tuple(np.full(3, .2140)))), set())

    # -- ambient occlusion --

    def test_ao(self):
        ball = assets.to_object('Ball', *assets.sphere(5))
        self.make_low(ball, 500)
        entry = self.bake('AO', ao_samples=8)['maps']['AO']
        image, depth = read_image(self.api.map_info(self.ctx, 'AO')['file'])
        self.assertEqual((depth, image.shape, entry['colorspace']), ('uint8', (SIZE, SIZE, 1), 'Non-Color'))
        self.assertGreaterEqual(image.min(), 254 / 255, 'nothing shades a convex sphere')

        source = assets.sculpt_object('Sculpt', 80000)
        self.settings.source.object = source
        low = self.make_low(source, 1000)
        self.bake('AO', ao_samples=8)
        inside = self.image('AO')[self.used(low)]
        self.assertGreater(inside.std(), .02)
        self.assertGreater(inside.mean(), .6)
        self.assertLess(inside.min(), .7)

    # -- what may differ from the usual case --

    def test_modifiers_of_the_retopo_are_ignored(self):
        source = assets.sculpt_object('Sculpt', 20000)
        low = self.make_low(source, 1000)
        self.bake('HEIGHT')
        before = self.image('HEIGHT')
        name = addon_module('core.constants').PREVIEW_MODIFIER_NAME
        low.modifiers.new(name, 'SUBSURF')
        self.assertEqual(self.codes(self.bake('HEIGHT')), set())
        self.assertEqual(len(low.modifiers), 0, 'our own preview modifier goes')
        low.modifiers.new('Mine', 'SUBSURF').levels = 2
        self.assertEqual(self.codes(self.bake('HEIGHT')), {'modifiers_ignored'})
        self.assertEqual([m.name for m in low.modifiers], ['Mine'])
        np.testing.assert_allclose(self.image('HEIGHT'), before, atol=1e-5)

    def test_source_with_modifier_parent_and_animation(self):
        """The child Blender sees the source as it is at the current frame."""
        source = assets.to_object('Moving', *assets.sphere(5))
        source.shape_key_add(name='Basis')
        key = source.shape_key_add(name='Bigger')
        co = get(source.data.vertices, 'co', 3)
        key.data.foreach_set('co', (co * 1.02).ravel())
        for frame, value in ((1, 0), (11, 1)):
            key.value = value
            key.keyframe_insert('value', frame=frame)
        parent = bpy.data.objects.new('Parent', None)
        self.ctx.scene.collection.objects.link(parent)
        source.parent, parent.location = parent, (4, 0, 0)
        self.ctx.scene.frame_set(1)
        low = self.make_low(source, 1000)
        self.ctx.scene.frame_set(11)
        self.bake('HEIGHT')
        height = self.image('HEIGHT')[self.used(low)]
        self.assertAlmostEqual(float(np.median(height)), .02, delta=.004)
        self.assertGreater(height.min(), .015)

    def test_large_cage_and_misses(self):
        """A part that the retopo lacks: the bake says so."""
        a, f = assets.sphere(5)
        b, g = assets.sphere(3)
        part = assets.to_object('Body', a, f)
        low = self.make_low(part, 500)
        source = assets.to_object('Whole', np.vstack([a, b * .2 + (1.8, 0, 0)]), np.vstack([f, g + len(a)]))
        self.settings.source.object = source
        low.retopro.source = source
        addon_module('core.scene').set_link(self.ctx, source, low=low)
        self.assertIn('large_cage', self.codes(self.bake('NORMAL')))
        manifest = self.bake('NORMAL', cage_mode='MANUAL', cage_extrusion=.001, cage_ray_distance=.0015)
        self.assertIn('high_miss', self.codes(manifest))
        self.assertGreater(manifest['maps']['NORMAL']['miss_ratio'], .02)
        self.assertGreater(self.image('NORMAL')[..., 2].min(), .4, 'gaps are filled, not black')
        with self.assertRaisesRegex(RuntimeError, "No ray reached the source"):
            source.location.x = 10
            self.bake('NORMAL')


class ManifestTest(BakeCase):
    def setUp(self):
        super().setUp()
        self.source = assets.to_object('Head', *assets.blob(4))
        self.source.data.materials.append(material('Skin', (.6, .4, .3))[0])
        self.low = self.make_low(self.source, 200)

    def test_all_maps_in_modal_form(self):
        """invoke() and modal() with fake timer events, which is as close to a window as background mode gets."""
        self.choose('NORMAL', 'HEIGHT', 'AO', 'COLOR', ao_samples=2)
        seen = []

        def watch(op):
            seen.append((op._job.progress, op._job.message))
            return op._job.state != 'RUNNING'
        with self.assert_source_untouched(self.source), self.assert_preferences_untouched():
            self.assertEqual(self.run_modal('retopro.bake', [watch]), {'FINISHED'})
        out = self.tmp('out')
        self.assertEqual(sorted(os.listdir(out)), ['Head_retopo_ao.png', 'Head_retopo_bake.json',
                                                   'Head_retopo_color.png', 'Head_retopo_height.exr',
                                                   'Head_retopo_normal.png'])
        messages = {m for _, m in seen}
        for text in ("Baking normal map", "Baking height map", "Baking ambient occlusion", "Baking colour map"):
            self.assertIn(text, messages)
        self.assertEqual([p for p, _ in seen], sorted(p for p, _ in seen))
        manifest = self.api.last_bake(self.ctx)
        self.assertEqual(list(manifest['maps']), ['NORMAL', 'HEIGHT', 'AO', 'COLOR'])
        with open(os.path.join(out, 'Head_retopo_bake.json'), encoding='utf-8') as fh:
            self.assertEqual(json.load(fh), manifest)
        self.assertEqual((manifest['schema'], manifest['uv_layer'], manifest['failed']), (1, 'RetoProUV', []))
        for kind, entry in manifest['maps'].items():
            image = bpy.data.images[entry['image']]
            self.assertEqual(tuple(image.size), (SIZE, SIZE))
            self.assertEqual(entry['image'], os.path.splitext(os.path.basename(entry['file']))[0])
            self.assertEqual(image.colorspace_settings.name, entry['colorspace'])
            self.assertEqual((entry['resolution'], entry['ok']), (SIZE, True))
            self.assertGreater(entry['cage']['extrusion'], 0)
            self.assertGreater(np.ptp(self.image(kind)), 0)
            stored = self.image(kind)
            shown = np.array(image.pixels).reshape(SIZE, SIZE, -1)[..., :stored.shape[2]]
            np.testing.assert_allclose(shown, stored, atol=1e-4, err_msg='Blender must read what was written')
        self.assertEqual(self.runtime.message[0], 'INFO')
        self.assertEqual(self.api.missing_files(self.ctx), [])

    def test_cancel_leaves_nothing(self):
        self.choose('NORMAL', 'AO', ao_samples=1024)
        result = self.run_modal('retopro.bake', [lambda op: op._job.message == "Baking ambient occlusion", 'ESC'])
        self.assertEqual(result, {'CANCELLED'})
        self.assertFalse(os.path.exists(self.tmp('out')), 'the first map was finished, but nothing may be saved')
        self.assertIsNone(self.api.last_bake(self.ctx))
        self.assertIn('cancelled', self.runtime.message[1])

    def test_failing_map_gives_a_partial_result(self):
        original = self.ops.map_jobs

        def broken(*args):
            jobs = original(*args)
            for job in jobs:
                if job['type'] in self.broken:
                    job['file'] = os.path.join(os.path.dirname(job['file']), 'missing', 'x.png')
            return jobs
        with unittest.mock.patch.object(self.ops, 'map_jobs', broken):
            self.broken = ('AO',)
            self.assertEqual(self.step.blocker(self.ctx), "Bake at least one map")
            manifest = self.bake('NORMAL', 'AO', ao_samples=1)
            self.assertEqual(set(manifest['maps']), {'NORMAL'})
            self.assertEqual([f['type'] for f in manifest['failed']], ['AO'])
            self.assertTrue(manifest['failed'][0]['message'])
            self.assertEqual(self.step.blocker(self.ctx), "")
            self.assertEqual(self.runtime.message[0], 'ERROR')
            self.assertIn("Ambient occlusion failed", self.runtime.message[1])
            self.settings.wizard.step = 'BAKE'
            items = self.draw_wizard()
            self.assertIn("Ambient occlusion failed", screen_text(items))

            self.broken = ('NORMAL', 'AO')              # nothing at all: a failure, and the earlier result stays
            with self.assertRaisesRegex(RuntimeError, "No map could be baked"):
                self.bake('NORMAL', 'AO', ao_samples=1)
            self.assertEqual(self.api.last_bake(self.ctx), manifest)

            self.broken = ('NORMAL',)                   # a map that failed keeps its earlier entry
            manifest = self.bake('NORMAL', 'AO', ao_samples=1)
            self.assertEqual((set(manifest['maps']), manifest['failed'][0]['type']), ({'NORMAL', 'AO'}, 'NORMAL'))

    def test_merging(self):
        self.bake('NORMAL')
        self.assertEqual(set(self.bake('AO', ao_samples=1)['maps']), {'NORMAL', 'AO'})
        self.assertEqual(self.step.stale(self.ctx), "")
        layer = self.low.data.uv_layers['RetoProUV']
        uv = get(layer.uv, 'vector', 2) * .9
        layer.uv.foreach_set('vector', uv.ravel())
        self.assertIn("changed since this bake", self.step.stale(self.ctx))
        self.assertEqual(set(self.bake('AO')['maps']), {'AO'})
        self.assertEqual(self.step.stale(self.ctx), "")

        self.source.data.vertices[0].co.z += .01
        self.assertEqual(self.step.stale(self.ctx), "", 'the source key is refreshed by the Generate step')
        addon_module('source.api').source_key(self.ctx, refresh=True)
        self.assertIn("changed since this bake", self.step.stale(self.ctx))
        self.assertEqual(set(self.bake('NORMAL')['maps']), {'NORMAL'})

        self.low.data.vertices[0].co.z += .01
        self.assertIn("changed since this bake", self.step.stale(self.ctx))
        self.bake('NORMAL')
        self.low.data.uv_layers.new(name='Mine')
        self.low.retopro.uv_layer = 'Mine'
        self.assertIn("changed since this bake", self.step.stale(self.ctx), 'another UV map is in use')

    def test_images_are_reused(self):
        first = bpy.data.images[self.bake('NORMAL')['maps']['NORMAL']['image']]
        pixels = np.array(first.pixels)
        name, count = first.name, len(bpy.data.images)
        first.pack()
        self.bake('NORMAL', normal_convention='DIRECTX')
        self.assertEqual(len(bpy.data.images), count)
        self.assertIsNone(first.packed_file)
        self.assertGreater(np.abs(np.array(first.pixels) - pixels).max(), .1, 'the image shows the new file')
        entry = self.bake('NORMAL', normal_format='EXR32')['maps']['NORMAL']
        self.assertEqual((entry['image'], len(bpy.data.images)), (name, count))
        self.assertTrue(first.filepath.endswith('.exr'))
        self.assertTrue(first.is_float)

    def test_relative_folder(self):
        self.choose('NORMAL', output_dir='//retopro_maps/')
        self.assertFalse(bpy.ops.retopro.bake.poll())
        self.settings.wizard.step = 'BAKE'
        self.assertIn("Save the file or choose a folder", screen_text(self.draw_wizard()))
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        self.assertTrue(bpy.ops.retopro.bake.poll())
        bpy.ops.retopro.bake()
        entry = self.api.last_bake(self.ctx)['maps']['NORMAL']
        self.assertEqual(entry['file'], '//retopro_maps/Head_retopo_normal.png')
        self.assertEqual(bpy.data.images[entry['image']].filepath, entry['file'])
        path = self.api.map_info(self.ctx, 'NORMAL')['file']
        self.assertTrue(os.path.samefile(path, self.tmp('retopro_maps/Head_retopo_normal.png')))
        for folder, wanted in (('//', '//x.png'), ('//a/b', '//a/b/x.png'), ('//../a/', '//../a/x.png')):
            self.assertEqual(self.ops._shown_path(folder, '', 'x.png'), wanted)
        # The manifest survives saving and loading, also when the project folder moves.
        bpy.ops.wm.save_mainfile()
        os.mkdir(self.tmp('moved'))
        for name in ('scene.blend', 'retopro_maps'):
            os.rename(self.tmp(name), self.tmp('moved/' + name))
        bpy.ops.wm.open_mainfile(filepath=self.tmp('moved/scene.blend'))
        self.assertEqual(self.api.missing_files(self.ctx), [])

    def test_missing_file(self):
        self.bake('NORMAL', 'HEIGHT')
        self.settings.wizard.furthest = 4
        os.remove(self.api.map_info(self.ctx, 'NORMAL')['file'])
        self.step.enter(self.ctx)
        self.assertEqual(self.runtime.message, ('WARNING', "Normal map file is missing"))
        for name in os.listdir(self.tmp('out')):
            os.remove(self.tmp('out/' + name))
        os.rmdir(self.tmp('out'))
        self.step.enter(self.ctx)
        self.assertEqual(self.runtime.message, ('WARNING', "Normal and height map files are missing"))
        self.settings.wizard.step = 'BAKE'
        self.assertEqual(self.step.blocker(self.ctx), "")
        self.assertIn("Normal, 1024 px", texts(self.draw_wizard()))

    def test_target_problems(self):
        self.choose('NORMAL')
        with open(self.tmp('file'), 'w'):
            pass
        self.props.output_dir = self.tmp('file/maps')
        with self.assertRaisesRegex(RuntimeError, "is not a folder"):
            bpy.ops.retopro.bake()
        os.mkdir(self.tmp('locked'), 0o500)
        self.props.output_dir = self.tmp('locked/maps')
        with self.assertRaisesRegex(RuntimeError, "may not write"):
            bpy.ops.retopro.bake()
        self.props.output_dir = 'maps'
        self.assertFalse(bpy.ops.retopro.bake.poll())

    def test_linked_source(self):
        """An object of another .blend cannot be written into the job's library."""
        bpy.data.libraries.write(self.tmp('library.blend'), {self.source})
        with bpy.data.libraries.load(self.tmp('library.blend'), link=True) as (_, into):
            into.objects = ['Head']
        linked = into.objects[0]
        self.ctx.scene.collection.objects.link(linked)
        self.pick_source(linked)
        addon_module('core.scene').set_link(self.ctx, linked, low=self.low)
        with self.assertRaisesRegex(RuntimeError, "'Head' is linked from another file"):
            self.bake('NORMAL')

    def test_two_models_with_the_same_file_names(self):
        self.source.name, self.low.name = '\u5934', '\u5934_retopo'
        self.bake('NORMAL')
        self.assertTrue(os.path.isfile(self.tmp('out/__retopo_normal.png')))
        other = assets.to_object('\u8138', *assets.blob(3))
        self.pick_source(other)
        self.make_low(other, 200)
        with self.assertRaisesRegex(RuntimeError, "same file names"):
            self.bake('NORMAL')
        self.bake('NORMAL', output_dir=self.tmp('other'))

    def test_objects_deleted_during_the_bake(self):
        for obj, word in ((self.low, 'retopo'), (self.source, 'source')):
            self.choose('NORMAL')
            self.assertEqual(self.run_modal('retopro.bake', [lambda op: self.delete_like_user(obj)]), {'CANCELLED'})
            self.assertIn(f"The {word} was deleted", self.reports)
            self.assertFalse(os.path.exists(self.tmp('out')))
            if obj is self.low:
                self.low = self.make_low(self.source, 200)

    def test_uv_map_outside_the_image(self):
        layer = self.low.data.uv_layers['RetoProUV']
        layer.uv.foreach_set('vector', (get(layer.uv, 'vector', 2) + 3).ravel())
        with self.assertRaisesRegex(RuntimeError, "outside the image"):
            self.bake('NORMAL')

    def test_uv_problems_are_reported(self):
        layer = self.low.data.uv_layers['RetoProUV']
        uv = get(layer.uv, 'vector', 2)
        n = 4 * (len(uv) // 8)
        uv[:n], uv[n:2 * n] = uv[n:2 * n], uv[n:2 * n]      # half of the faces lie on the other half
        layer.uv.foreach_set('vector', uv.ravel())
        self.assertIn('overlapping_uvs', self.codes(self.bake('NORMAL')))
        uv[:, 0] = 1 - uv[:, 0]
        layer.uv.foreach_set('vector', uv.ravel())
        self.assertIn('flipped_uvs', self.codes(self.bake('NORMAL')))


class ScreenTest(BakeCase):
    def setUp(self):
        super().setUp()
        self.source = assets.to_object('Head', *assets.blob(3))

    def test_blockers(self):
        self.props.output_dir = self.tmp('out')
        poll = bpy.ops.retopro.bake.poll
        block = addon_module('bake.maps').blocker
        self.assertEqual(block(self.ctx), "Pick a high-res mesh")
        self.pick_source(self.source)
        self.assertEqual(block(self.ctx), "Generate a retopology first")
        low = self.make_low(self.source, 200, uv=False)
        self.assertEqual(block(self.ctx), "The retopo mesh needs UVs")
        self.assertFalse(poll())
        self._smart_uv(low)
        self.assertTrue(poll())
        self.choose('COLOR')
        self.assertEqual(block(self.ctx), "Choose at least one map", 'the source has no colour')
        self.source.data.color_attributes.new('Col', 'FLOAT_COLOR', 'POINT')
        self.assertTrue(poll())
        self.choose()
        self.assertFalse(poll())

    def test_screen(self):
        low = self.make_low(self.source, 200)
        self.settings.wizard.step = 'BAKE'
        self.step.enter(self.ctx)
        self.assertFalse(self.source.hide_get() or low.hide_get())
        self.assertEqual(low.display_type, 'WIRE')
        self.choose('NORMAL', 'HEIGHT', 'AO')
        items = self.draw_wizard()
        self.assertIn("UV map: RetoProUV", texts(items))
        self.assertIn("no material and no colour attribute", screen_text(items))
        self.assertFalse(next(i for i in items if i.what == 'use_color').enabled)
        shown = {i.what for i in items if i.call == 'prop'}
        self.assertTrue({'resolution', 'margin', 'cage_mode', 'normal_format', 'normal_convention', 'height_format',
                         'ao_samples', 'output_dir'} <= shown)
        self.assertNotIn('cage_extrusion', shown)
        self.source.data.materials.append(material('Skin')[0])
        self.choose('COLOR', cage_mode='MANUAL')
        self.props.cage_extrusion = 0
        items = self.draw_wizard()
        self.assertTrue(next(i for i in items if i.what == 'use_color').enabled)
        self.assertIn("Cage distance is 0: outer detail will be missed", screen_text(items))
        self.assertNotIn('normal_format', {i.what for i in items})

    def test_manual_cage_starts_from_automatic_values(self):
        low = self.make_low(self.source, 200)
        diagonal = addon_module('core.scene').world_diagonal(self.source)
        self.props.cage_mode = 'MANUAL'
        self.assertAlmostEqual(self.props.cage_extrusion, .02 * diagonal, 5)
        self.assertAlmostEqual(self.props.cage_ray_distance, .04 * diagonal, 5)
        self.props.cage_mode, self.props.cage_extrusion, self.props.cage_ray_distance = 'AUTO', 0, 0
        cage = self.bake('HEIGHT')['maps']['HEIGHT']['cage']
        automatic = self.image('HEIGHT')
        self.props.cage_mode = 'MANUAL'
        self.assertAlmostEqual(self.props.cage_extrusion, cage['extrusion'], 5)
        self.assertAlmostEqual(self.props.cage_ray_distance, cage['ray_distance'], 5)
        self.assertEqual(bpy.ops.retopro.bake(), {'FINISHED'})
        self.assertEqual(self.api.last_bake(self.ctx)['maps']['HEIGHT']['cage']['mode'], 'MANUAL')
        np.testing.assert_allclose(self.image('HEIGHT'), automatic, atol=1e-4)
        self.props.cage_extrusion = .5
        self.props.cage_mode = 'AUTO'
        self.props.cage_mode = 'MANUAL'
        self.assertAlmostEqual(self.props.cage_extrusion, .5, 5, 'values of the user stay')
        self.assertIsNotNone(low)

    def test_broken_manifest(self):
        low = self.make_low(self.source, 200)
        for text in ('', '{', '[]', '{"maps": {}}', '{"maps": {"NORMAL": 3}}', '{"maps": {"NORMAL": {}}}'):
            low.retopro.bake_json = text
            self.assertIsNone(self.api.last_bake(self.ctx))
            self.assertEqual((self.api.missing_files(self.ctx), self.step.stale(self.ctx)), ([], ""))
            self.assertIsNone(self.api.map_info(self.ctx, 'NORMAL'))
        self.make_bake(low, ('NORMAL', 'HEIGHT'))
        self.assertEqual(set(self.api.last_bake(self.ctx)['maps']), {'NORMAL', 'HEIGHT'})
        self.assertTrue(os.path.isabs(self.api.map_info(self.ctx, 'HEIGHT')['file']))


class WorkerTest(BakeCase):
    """The worker as a process, without the addon around it."""

    def work(self, job: dict):
        client = addon_module('core.engine_client')
        path = self.tmp('job.json')
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(job, fh)
        done = subprocess.run(client.worker_argv('bake_worker.py', path), env=client.child_env(self.tmp('work')),
                              capture_output=True, timeout=120)
        events = [json.loads(line) for line in done.stdout.decode().splitlines() if line.startswith('{"event"')]
        self.assertEqual(events[0]['event'], 'start')
        return done.returncode, events[-1]

    def test_custom_normals_survive_the_transform(self):
        folder = os.path.join(assets.addon_dir(), 'workers')
        with unittest.mock.patch.object(sys, 'path', [folder, *sys.path]):
            import _bootstrap  # noqa: F401
            import bakelib
        for name in ('_bootstrap', 'bakelib'):
            self.addCleanup(sys.modules.pop, name, None)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8)
        me = self.ctx.object.data
        me.shade_smooth()

        def corners():
            return get(me.loops, 'vertex_index', 1, np.int32)[:, 0]
        wanted = np.random.default_rng(0).normal(size=(len(me.vertices), 3)) * .2 + get(me.vertices, 'co', 3)
        wanted /= np.linalg.norm(wanted, axis=1, keepdims=True)
        me.normals_split_custom_set(wanted[corners()].tolist())
        bakelib._transform(me, Matrix.Diagonal((-1, 2, .5, 1)))
        wanted = wanted / (-1, 2, .5)
        wanted /= np.linalg.norm(wanted, axis=1, keepdims=True)
        angle = np.degrees(np.arccos(np.clip((get(me.corner_normals, 'vector', 3) * wanted[corners()]).sum(1), -1, 1)))
        # Blender stores custom normals in 2 x 16 bits. How the worst corner is rounded differs between processes: 0.05
        # to 0.4 degrees, partly before the transform. A wrong transform is tens of degrees off.
        self.assertLess(np.median(angle), .02)
        self.assertLess(angle.max(), 1)
        centres, normals = get(me.polygons, 'center', 3), get(me.polygons, 'normal', 3)
        self.assertGreater((centres * normals).sum(1).min(), 0, 'faces still point outward')

    def test_bad_jobs(self):
        source = assets.to_object('Ball', *assets.sphere(3))
        low = self.make_low(source, 100)
        library = self.tmp('pair.blend')
        bpy.data.libraries.write(library, {low, source})
        good = {'schema': 1, 'kind': 'bake', 'report': self.tmp('report.json'), 'library': library, 'low': low.name,
                'high': source.name, 'uv_layer': 'RetoProUV', 'resolution': 64, 'margin': 2,
                'cage': {'mode': 'AUTO', 'extrusion': 0, 'ray_distance': 0},
                'maps': [{'type': 'HEIGHT', 'file': self.tmp('h.exr'), 'format': 'EXR32'}]}
        code, last = self.work(good)
        self.assertEqual((code, last['event'], last['status']), (0, 'done', 'ok'))
        with open(good['report'], encoding='utf-8') as fh:
            report = json.load(fh)
        self.assertEqual((report['tool'], report['maps'][0]['width'], report['uv']['flipped']), ('bake-worker', 64, 0))
        self.assertLess(report['miss_ratio'], .001)
        for change, exit_code, error in (
                ({'maps': []}, 2, 'usage'), ({'maps': [{'type': 'HEIGHT'}]}, 2, 'usage'),
                ({'maps': [{'type': 'HEIGHT', 'file': 'x', 'format': 'PNG8'}]}, 2, 'usage'),
                ({'low': 'Nobody'}, 2, 'usage'), ({'uv_layer': 'None'}, 2, 'usage'), ({'cage': None}, 2, 'usage'),
                ({'library': self.tmp('no.blend')}, 4, 'read_failed')):
            with self.subTest(change=change):
                code, last = self.work({**good, **change})
                self.assertEqual((code, last['event'], last['code']), (exit_code, 'error', error))


class RealSourceTest(BakeCase):
    """Sources as they come from artists: textures, several materials, Multires, linked data, odd transforms."""

    check_color_at_hits = MapTest.check_color_at_hits

    def ball(self, name: str = 'Ball', level: int = 5):
        source = assets.to_object(name, *assets.sphere(level))
        return source, self.make_low(source, 400)

    def texture(self, source, name: str = 'Atlas', noise_uv: str = ''):
        """A smooth image on a UV map that is the plain (x, y) of the source; returns image, node and formula."""
        size = 256
        axis = (np.arange(size) + .5) / size
        pixels = np.ones((size, size, 4), np.float32)
        pixels[..., 0], pixels[..., 1], pixels[..., 2] = .1 + .8 * axis[None], .1 + .8 * axis[:, None], .3
        image = bpy.data.images.new(name, size, size)
        image.pixels.foreach_set(pixels.ravel())
        me = source.data
        co = get(me.vertices, 'co', 3)[get(me.loops, 'vertex_index', 1, np.int32)[:, 0]]
        me.uv_layers.new(name='Wrong')              # first, selected, but not the one that renders
        layer = me.uv_layers.new(name='Right')
        layer.uv.foreach_set('vector', (.5 + .45 * co[:, :2]).ravel())
        layer.active_render = True
        me.uv_layers.active_index = 0
        mat, node = material('Textured')
        texture = mat.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        mat.node_tree.links.new(texture.outputs['Color'], node.inputs['Base Color'])
        me.materials.append(mat)

        def formula(local):
            uv = .5 + .45 * local[:, :2]
            coded = np.stack([.1 + .8 * uv[:, 0], .1 + .8 * uv[:, 1], np.full(len(uv), .3)], 1)
            return np.where(coded <= .04045, coded / 12.92, ((coded + .055) / 1.055) ** 2.4)
        return image, formula

    def test_image_texture(self):
        """From a file with a // path and packed, through the UV map that renders."""
        source, low = self.ball()
        source.matrix_world = Matrix.LocRotScale((2, 0, 1), Euler((.2, .9, 0)), (1, 1, 1))
        low.matrix_world = source.matrix_world
        image, formula = self.texture(source)
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        image.filepath_raw, image.file_format = '//atlas.png', 'PNG'
        image.save()
        with self.assert_source_untouched(source):
            self.check_color_at_hits(source, low, formula)
        self.assertEqual(image.filepath, '//atlas.png', 'the path in the user\'s file stays relative')
        image.pack()
        os.remove(self.tmp('atlas.png'))
        self.check_color_at_hits(source, low, formula)

    def test_two_materials(self):
        source, low = self.ball()
        for color in ((.9, .1, .1), (.1, .2, .9)):
            source.data.materials.append(material('Part', color)[0])
        z = get(source.data.polygons, 'center', 3)[:, 2]
        source.data.polygons.foreach_set('material_index', (z > 0).astype(np.int32))
        manifest = self.bake('COLOR')
        truth = Samples(low, source, manifest['maps']['COLOR']['cage'])
        away = truth.ok & (np.abs(truth.hit[:, 2]) > .1)
        wanted = np.where(truth.hit[:, 2:] > 0, (.1, .2, .9), (.9, .1, .1))
        found = bilinear(self.image('COLOR'), truth.uv)
        error = np.abs(found - to_srgb(wanted)).max(1)[away] * 255
        self.assertLess(np.percentile(error, 95), 1.01)

    def test_byte_corner_color_attribute(self):
        """What vertex paint makes. The attribute that renders is used, not the first one."""
        source, low = self.ball()
        me = source.data
        me.color_attributes.new('First', 'BYTE_COLOR', 'CORNER')
        layer = me.color_attributes.new('Second', 'BYTE_COLOR', 'CORNER')
        co = get(me.vertices, 'co', 3)[get(me.loops, 'vertex_index', 1, np.int32)[:, 0]]
        layer.data.foreach_set('color', np.hstack([.5 + .4 * co, np.ones((len(co), 1))]).astype(np.float32).ravel())
        me.color_attributes.render_color_index = 1
        me.color_attributes.active_color_index = 0
        self.check_color_at_hits(source, low, lambda p: .5 + .4 * p, 1.5)

    def generated(self, source):
        mat, node = material('Generated')
        coordinate = mat.node_tree.nodes.new('ShaderNodeTexCoord')
        mat.node_tree.links.new(coordinate.outputs['Generated'], node.inputs['Base Color'])
        source.data.materials.append(mat)

    def test_generated_coordinates(self):
        source = assets.to_object('Egg', *assets.sphere(5))
        source.matrix_world = Matrix.LocRotScale((0, 1, 0), Euler((.2, .5, .1)), (1.2, 1, .8))
        self.generated(source)
        self.check_color_at_hits(source, self.make_low(source, 400), lambda p: .5 + .5 * p)

    def test_generated_coordinates_mirrored(self):
        source = assets.to_object('Egg', *assets.sphere(5))
        source.matrix_world = Matrix.LocRotScale((0, 1, 0), Euler((.2, .5, .1)), (-1.2, 1, .8))
        self.generated(source)
        self.check_color_at_hits(source, self.make_low(source, 400), lambda p: .5 + .5 * p)

    def test_generated_coordinates_with_modifier(self):
        """They come from the mesh before its modifiers, also where a texture node has no vector input."""
        source = assets.to_object('Egg', *assets.sphere(5))
        source.scale = (-1, 1, 1)
        x = get(source.data.vertices, 'co', 3)[:, 0]
        group = source.vertex_groups.new(name='Weight')
        for i, weight in enumerate(((x + 1) / 2) ** 2):
            group.add([i], float(weight), 'REPLACE')
        swell = source.modifiers.new('Swell', 'DISPLACE')
        swell.direction, swell.strength, swell.mid_level, swell.vertex_group = 'X', .5, 0, 'Weight'
        self.generated(source)
        before = np.linspace(-1, 1, 2001)

        def unmoved(p):
            return np.stack([np.interp(p[:, 0], before + .5 * ((before + 1) / 2) ** 2, before), p[:, 1], p[:, 2]], 1)
        low = self.make_low(source, 400)
        with self.assert_source_untouched(source):
            self.check_color_at_hits(source, low, lambda p: .5 + .5 * unmoved(p), 1.5)
        tree = source.data.materials[0].node_tree
        node = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        gradient = tree.nodes.new('ShaderNodeTexGradient')         # grey by generated x
        tree.links.new(gradient.outputs[0], node.inputs['Base Color'])
        self.check_color_at_hits(source, low, lambda p: np.repeat(.5 + .5 * unmoved(p)[:, :1], 3, 1), 1.5)

    def test_multires(self):
        """All sculpted levels are baked, not only the one shown in the viewport."""
        source = assets.to_object('Sculpted', *assets.sphere(3))
        self.ctx.view_layer.objects.active = source
        modifier = source.modifiers.new('Multires', 'MULTIRES')
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier='Multires', mode='SIMPLE')
        shape = source.copy()
        shape.data = source.data.copy()
        self.ctx.scene.collection.objects.link(shape)
        shape.modifiers.clear()
        subdivide = shape.modifiers.new('Fine', 'SUBSURF')
        subdivide.subdivision_type, subdivide.levels = 'SIMPLE', 2
        with self.ctx.temp_override(object=shape, active_object=shape):
            bpy.ops.object.modifier_apply(modifier='Fine')
        co = get(shape.data.vertices, 'co', 3)
        co *= 1 + .03 * np.sin(20 * co[:, :1])
        shape.data.vertices.foreach_set('co', co.ravel())
        shape.data.update()
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        shape.select_set(True)
        source.select_set(True)
        self.assertEqual(bpy.ops.object.multires_reshape(modifier='Multires'), {'FINISHED'})
        bpy.data.objects.remove(shape)
        modifier.levels = 0
        low = self.make_low(source, 1000)
        with self.assert_source_untouched(source):
            manifest = self.bake('HEIGHT')
        truth = Samples(low, source, manifest['maps']['HEIGHT']['cage'])       # reads all levels
        self.assertGreater(np.ptp(truth.height[truth.ok]), .04)
        self.assertLess(np.percentile(truth.height_error(self.image('HEIGHT')), 99), .004)

    def test_linked_mesh_data(self):
        """A local object whose mesh lives in another file, as a library override has it."""
        source, low = self.ball()
        self.choose('HEIGHT')
        name = source.data.name
        bpy.data.libraries.write(self.tmp('library.blend'), {source.data}, fake_user=True)
        with bpy.data.libraries.load(self.tmp('library.blend'), link=True) as (_, into):
            into.meshes = [name]
        source.data = into.meshes[0]
        self.assertIsNotNone(source.data.library)
        self.assertEqual(bpy.ops.retopro.bake(), {'FINISHED'})
        self.assertLess(self.api.last_bake(self.ctx)['maps']['HEIGHT']['miss_ratio'], .001)

    def test_library_override(self):
        source, low = self.ball()
        self.generated(source)                      # the worker has to change this material, which is linked too
        name = source.name
        bpy.data.libraries.write(self.tmp('library.blend'), {source})
        with bpy.data.libraries.load(self.tmp('library.blend'), link=True) as (_, into):
            into.objects = [name]
        linked = into.objects[0]
        self.ctx.scene.collection.objects.link(linked)
        own = linked.override_create(remap_local_usages=True)
        self.assertIsNone(own.library)
        self.pick_source(own)
        addon_module('core.scene').set_link(self.ctx, own, low=low)
        self.check_color_at_hits(own, low, lambda p: .5 + .5 * p)

    def test_sources_that_cannot_be_baked(self):
        """The user reads what is wrong, not the name of an exception."""
        source, low = self.ball()
        source.scale.x = 0
        with self.assertRaisesRegex(RuntimeError, "scale of zero"):
            self.bake('NORMAL')
        source.scale.x = 1
        source.modifiers.new('Hide', 'MASK').vertex_group = source.vertex_groups.new(name='Empty').name
        with self.assertRaisesRegex(RuntimeError, "has no faces"):
            self.bake('NORMAL')
        self.assertNotIn('Internal error', self.runtime.message[1])

    def test_source_hidden_in_viewports(self):
        source, low = self.ball()
        self.bake('HEIGHT')
        before = self.image('HEIGHT')
        source.hide_viewport = source.hide_render = True
        low.hide_render = True
        self.bake('HEIGHT')
        np.testing.assert_allclose(self.image('HEIGHT'), before, atol=1e-5)


class ReceiveTest(BakeCase):
    """The moment at which the finished maps reach the user's folder."""

    def setUp(self):
        super().setUp()
        self.source = assets.to_object('Head', *assets.sphere(4))
        self.low = self.make_low(self.source, 200)

    def test_change_during_the_bake_makes_the_result_stale(self):
        self.choose('NORMAL')

        def edit(_op):
            self.low.data.vertices[0].co.z += .01
        self.assertEqual(self.run_modal('retopro.bake', [edit]), {'FINISHED'})
        self.assertIn("changed since this bake", self.step.stale(self.ctx))

    def test_a_full_disk_changes_nothing(self):
        """All maps or none: a failure while saving leaves the earlier maps as they were."""
        manifest = self.bake('NORMAL', 'HEIGHT')
        before = {}
        for name in os.listdir(self.tmp('out')):
            with open(self.tmp('out/' + name), 'rb') as fh:
                before[name] = fh.read()
        original, count = self.ops.shutil.copyfile, []

        def full(source, target):
            count.append(target)
            if len(count) == 2:
                raise OSError(28, 'No space left on device')
            return original(source, target)
        with unittest.mock.patch.object(self.ops.shutil, 'copyfile', full):
            with self.assertRaisesRegex(RuntimeError, "No space left on device"):
                self.bake('NORMAL', 'HEIGHT', normal_convention='DIRECTX')
        self.assertEqual(self.api.last_bake(self.ctx), manifest)
        self.assertEqual(sorted(os.listdir(self.tmp('out'))), sorted(before), 'no .part file is left')
        for name, content in before.items():
            with open(self.tmp('out/' + name), 'rb') as fh:
                self.assertEqual(fh.read(), content, name)

    def test_names_that_differ_only_in_case(self):
        """macOS and Windows keep only one of Head.png and head.png."""
        self.bake('NORMAL')
        other = assets.to_object('head', *assets.sphere(3))
        self.pick_source(other)
        self.make_low(other, 200)
        with self.assertRaisesRegex(RuntimeError, "same file names"):
            self.bake('NORMAL')

    def test_draw_is_fast_on_a_big_sculpt(self):
        """Under 2 ms per redraw: with the fake layout, so without Blender's own part."""
        import time
        big = assets.sculpt_object('Big', 600000)
        self.pick_source(big)
        self.make_bake(self.make_low(big, 2000))
        layout = unittest.mock.MagicMock()
        self.step.draw(layout, self.ctx)
        times = []
        for _ in range(30):
            begin = time.perf_counter()
            self.step.draw(layout, self.ctx)
            self.step.blocker(self.ctx)
            times.append(time.perf_counter() - begin)
        print(f'\n  one redraw: {np.median(times) * 1000:.3f} ms')
        self.assertLess(np.median(times), .002)
