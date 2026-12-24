# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent specification tests of the bake step, written from the documents alone.

    tools/run-tests.sh --own bake,workers/bake_worker.py,workers/bakelib.py addon/bake_spec

PLAN = docs/PLAN.md, ARCH = docs/ARCHITECTURE.md, CONTRACT = docs/ENGINE_CONTRACT.md. Each docstring names the place
that is checked. "AMBIGUOUS:" marks a reading that the documents leave open.

Three ways to bake are used:
- the operator with a stand-in worker (`use_fake_worker`), which follows CONTRACT 13.3 and records what it was given;
- the real worker started with a job file, without the operator (`run_worker`);
- the operator with the real worker (`FullBakeTest`, `RealModalTest`).
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from unittest import mock

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import assets
from harness import RetoProTest, addon_module, screen_text

LAYER = 'RetoProUV'
KINDS = ('NORMAL', 'HEIGHT', 'AO', 'COLOR')
SWITCH = {'NORMAL': 'use_normal', 'HEIGHT': 'use_height', 'AO': 'use_ao', 'COLOR': 'use_color'}
FILES = {'NORMAL': 'Head_retopo_normal.png', 'HEIGHT': 'Head_retopo_height.exr', 'AO': 'Head_retopo_ao.png',
         'COLOR': 'Head_retopo_color.png'}
LABELS = {'NORMAL': r'\bnormal\b', 'HEIGHT': r'\bheight\b', 'AO': r'\b(ao|ambient occlusion)\b',
          'COLOR': r'\bcolou?r\b'}
NEEDS_UVS = "The retopo mesh needs UVs"
NEEDS_BAKE = "Bake at least one map"
NEEDS_FOLDER = "Save the file or choose a folder"
STALE = "The retopo, its UVs or the source changed since this bake. Bake again"
ZERO_CAGE = "Cage distance is 0: outer detail will be missed"

# Stands in for workers/bake_worker.py. Speaks CONTRACT 6.2 and 13.3 and bakes nothing. `plan.json` beside it says
# what to do; `seen.json` and `pair.blend` beside it keep what the addon handed over.
FAKE_WORKER = r'''
import json, os, shutil, sys, time
import numpy as np
import OpenImageIO as oiio
HERE = os.path.dirname(os.path.realpath(__file__))
with open(os.path.join(HERE, 'plan.json'), encoding='utf-8') as fh:
    plan = json.load(fh)

def emit(event, **fields):
    sys.stdout.buffer.write(('\n' + json.dumps({'event': event, **fields}) + '\n').encode())
    sys.stdout.buffer.flush()

emit('start', protocol=1, tool='bake-worker', version='0', pid=os.getpid(), capabilities=[])
path = sys.argv[-1]
with open(path, encoding='utf-8') as fh:
    job = json.load(fh)
shutil.copyfile(job['library'], os.path.join(HERE, 'pair.blend'))
with open(os.path.join(HERE, 'seen.part'), 'w', encoding='utf-8') as fh:
    json.dump({'argv': sys.argv, 'job': job, 'job_path': path,
               'env': {k: v for k, v in os.environ.items() if k.startswith(('BLENDER_USER', 'VECLIB'))}}, fh)
os.replace(os.path.join(HERE, 'seen.part'), os.path.join(HERE, 'seen.json'))
emit('progress', progress=.1, message='Pretending')
if plan['mode'] == 'slow':
    end = time.monotonic() + 60
    while not os.path.exists(os.path.join(HERE, 'go')) and time.monotonic() < end:
        emit('progress', progress=.2, message='Waiting')
        time.sleep(.05)
if plan['mode'] == 'error':
    emit('error', code='internal', exit=6, message='The stand-in failed on purpose')
    os._exit(6)
if plan['mode'] == 'silent':
    os._exit(3)
cage = {'mode': job['cage']['mode'], 'extrusion': .0123, 'ray_distance': .0456, 'max_outward': .01, 'max_inward': .01,
        'diagonal': 3.4}
entries, warnings, res = [], list(plan['warnings']), job['resolution']
for i, item in enumerate(job['maps']):
    kind = item['type']
    if kind in plan['fail']:
        entries.append({'type': kind, 'file': None, 'format': item['format'], 'ok': False, 'seconds': 0.0,
                        'message': kind + ' failed on purpose'})
        warnings.append({'code': 'map_failed', 'message': kind + ' failed on purpose'})
        continue
    ramp = np.linspace(plan['shade'], plan['shade'] + .3, res, dtype=np.float32)
    pixels = np.repeat(np.broadcast_to(ramp, (res, res))[..., None], 1 if kind in ('HEIGHT', 'AO') else 3, 2).copy()
    depth = {'PNG8': 'uint8', 'PNG16': 'uint16', 'EXR32': 'float'}[item['format']]
    out = oiio.ImageOutput.create(item['file'])
    assert out.open(item['file'], oiio.ImageSpec(res, res, pixels.shape[2], depth)) and out.write_image(pixels)
    out.close()
    entry = {'type': kind, 'file': item['file'], 'format': item['format'], 'width': res, 'height': res,
             'colorspace': 'sRGB' if kind == 'COLOR' else 'Non-Color', 'seconds': .1, 'ok': True}
    if kind == 'NORMAL':
        entry['convention'] = item['convention']
    if kind == 'HEIGHT':
        entry.update(midlevel=0.0, scale=1.0, min=-.07, max=.06)
        if item['format'] == 'PNG16':
            entry.update(midlevel=.5, scale=.14)
    entries.append(entry)
    emit('progress', progress=.2 + .7 * (i + 1) / len(job['maps']), message='Pretending ' + kind)
good = sum(e['ok'] for e in entries)
if not good:
    emit('error', code='empty_result', exit=1, message='No map could be baked, on purpose')
    os._exit(1)
status = 'ok' if good == len(entries) else 'incomplete'
with open(job['report'], 'w', encoding='utf-8') as fh:
    json.dump({'schema': 1, 'tool': 'bake-worker', 'version': '0', 'status': status, 'warnings': warnings,
               'seconds': .2, 'maps': entries, 'cage': cage, 'miss_ratio': .0002,
               'uv': {'flipped': 0, 'overlap_ratio': 0.0}}, fh)
emit('done', progress=1.0, message='Done', status=status)
os._exit(0 if status == 'ok' else 5)
'''


# -- images and geometry, independent of the package -----------------------------------------------------------------

def read_image(path: str) -> tuple[np.ndarray, str]:
    """(height, width, channels) float32 with row 0 at v = 0, and the depth of the file."""
    import OpenImageIO as oiio
    source = oiio.ImageInput.open(path)
    if source is None:
        raise AssertionError(f'{path} cannot be read: {oiio.geterror()}')
    spec = source.spec()
    pixels = np.asarray(source.read_image('float'), np.float32).reshape(spec.height, spec.width, spec.nchannels)
    depth = str(spec.format)
    source.close()
    return np.flipud(pixels).copy(), depth


def srgb(linear) -> np.ndarray:
    x = np.clip(np.asarray(linear, np.float64), 0, 1)
    return np.where(x <= .0031308, x * 12.92, 1.055 * np.maximum(x, 1e-12) ** (1 / 2.4) - .055)


def get(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    out = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, out)
    return out.reshape(-1, width)


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-20)


class Texels:
    """The points of the low-res surface under the texels of a map, in world space."""

    def __init__(self, low, layer: str, res: int):
        raster = addon_module('core.raster')
        me = low.data
        me.calc_loop_triangles()
        loops = get(me.loop_triangles, 'loops', 3, np.int32)
        verts = get(me.loop_triangles, 'vertices', 3, np.int32)
        matrix = np.array(low.matrix_world, np.float64)
        co = get(me.vertices, 'co', 3).astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3]
        self.normals = unit(get(me.corner_normals, 'vector', 3).astype(np.float64) @ np.linalg.inv(matrix[:3, :3]))
        uv = get(me.uv_layers[layer].uv, 'vector', 2).astype(np.float64)
        self.loops, self.raster = loops, raster
        self.index, self.tri, self.bary = raster.rasterize(uv[loops], res, res)
        self.co = raster.lerp(co[verts], self.tri, self.bary)
        self.normal = unit(raster.lerp(self.normals[loops], self.tri, self.bary))
        mask = np.zeros(res * res, bool)
        mask[self.index] = True
        self.mask = mask.reshape(res, res)
        inner = np.pad(self.mask, 1)
        inner = np.logical_and.reduce([np.roll(inner, (y, x), (0, 1)) for y in (-1, 0, 1) for x in (-1, 0, 1)])
        self.inner = inner[1:-1, 1:-1].ravel()[self.index]         # not at the border of an island

    def pick(self, count: int = 3000) -> np.ndarray:
        """Random positions in `index`, `co`, ... away from island borders."""
        inside = np.flatnonzero(self.inner)
        return np.random.default_rng(7).choice(inside, min(count, len(inside)), replace=False)

    def values(self, image: np.ndarray, picked) -> np.ndarray:
        return image.reshape(-1, image.shape[2])[self.index[picked]]


def cast(high_co, high_tris, co, normal, far: float) -> tuple[np.ndarray, np.ndarray]:
    """Signed distance along `normal` to the nearest front-facing hit in either direction, and the triangle hit."""
    tree = BVHTree.FromPolygons(high_co.tolist(), high_tris.tolist(), all_triangles=True)
    height, face = np.full(len(co), np.nan), np.full(len(co), -1)
    for i, (p, n) in enumerate(zip(co, normal)):
        p, n = Vector(p), Vector(n)
        for sign in (1.0, -1.0):
            _hit, hit_normal, index, distance = tree.ray_cast(p, n * sign, far)
            if index is not None and hit_normal.dot(n) > 0 and not abs(height[i]) <= distance:
                height[i], face[i] = sign * distance, index
    return height, face


def quad_shell(parts, n: int):
    """Ellipsoids from quads and a UV atlas of 6 squares each: co, faces (m, 4), uv (m, 4, 2), side of each face."""
    a, b = (x.ravel() for x in np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij'))
    i, j = (x.ravel() for x in np.meshgrid(np.arange(n), np.arange(n), indexing='ij'))
    columns = math.ceil(math.sqrt(6 * len(parts)))
    points, faces, uvs, sides, start = [], [], [], [], 0
    for number, (centre, radii) in enumerate(parts):
        keys = []
        for axis in range(3):
            for end in (0, n):
                keys.append(np.stack([np.full_like(a, end), a, b], 1)[:, np.argsort([axis, (axis + 1) % 3,
                                                                                     (axis + 2) % 3])])
        unique, index = np.unique(np.concatenate(keys), axis=0, return_inverse=True)
        points.append(np.array(centre) + unit(np.tan((unique * 2 / n - 1) * np.pi / 4)) * np.array(radii))
        for side in range(6):
            q = i * (n + 1) + j
            quad = np.stack([q, q + n + 1, q + n + 2, q + 1], 1)
            uv = np.stack([a, b], 1) / n
            if side % 2 == 0:                  # the side towards the negative axis is seen from behind
                quad = quad[:, ::-1]
                uv[:, 0] = 1 - uv[:, 0]
            cell = divmod(number * 6 + side, columns)
            uvs.append((uv[quad] * .84 + .08 + (cell[1], cell[0])) / columns)
            faces.append(index.ravel()[quad + side * a.size] + start)
            sides.append(np.full(len(quad), number * 6 + side))
        start += len(unique)
    return np.concatenate(points), np.concatenate(faces), np.concatenate(uvs), np.concatenate(sides)


# -- base class ------------------------------------------------------------------------------------------------------

class BakeCase(RetoProTest):

    # -- lookups --

    @property
    def props(self):
        return self.settings.bake

    @property
    def api(self):
        return addon_module('bake.api')

    @property
    def step(self):
        return addon_module('bake.step').STEP

    def manifest(self, low) -> dict:
        self.assertTrue(low.retopro.bake_json, 'the bake left no manifest')
        return json.loads(low.retopro.bake_json)

    # -- scenes --

    def scene(self, quads: int = 150):
        """A sphere of radius 1 as `Head`, its retopo with UVs, and an output folder."""
        source = assets.to_object('Head', *assets.sphere(4))
        low = self.make_low(source, quads)
        self.props.output_dir = self.tmp('out')
        self.props.resolution = '1024'
        return source, low

    def add_low(self, source, parts, n: int = 12, uv_edit=None):
        """A retopo of `source` made of ellipsoids `(centre, radii)` in world space, linked like Generate does."""
        bridge, scene = addon_module('core.mesh_bridge'), addon_module('core.scene')
        self.ctx.view_layer.update()
        if self.settings.source.object is None:
            self.pick_source(source)
        co, faces, uv, side = quad_shell(parts, n)
        if uv_edit is not None:
            uv_edit(uv, side)
        matrix = bridge.rigid_matrix(source)
        me = bridge.build_mesh(source.name + '_retopo', co.astype(np.float32), faces.ravel().astype(np.int32),
                               np.arange(0, faces.size + 1, 4, dtype=np.int32), matrix)
        me.shade_smooth()
        layer = me.uv_layers.new(name=LAYER)
        layer.uv.foreach_set('vector', uv.astype(np.float32).ravel())
        low = bpy.data.objects.new(me.name, me)
        scene.link_beside(self.ctx, low, source)
        low.matrix_world = matrix
        low.retopro.role, low.retopro.source = 'LOW', source
        low.retopro.uv_layer, low.retopro.uv_origin = LAYER, 'AUTO'
        scene.set_link(self.ctx, source, low=low)
        self.ctx.view_layer.update()
        return low

    @staticmethod
    def add_material(obj, *, base=(.8, .4, .2), metallic=0.0, attribute='', mixed=False, image=None):
        material = bpy.data.materials.new('Paint')
        if material.node_tree is None:
            material.use_nodes = True
        tree = material.node_tree
        shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        shader.inputs['Base Color'].default_value = (*base, 1)
        shader.inputs['Metallic'].default_value = metallic
        if attribute:
            node = tree.nodes.new('ShaderNodeAttribute')
            node.attribute_name = attribute
            tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
        if image is not None:
            node = tree.nodes.new('ShaderNodeTexImage')
            node.image = image
            tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
        if mixed:
            output = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL')
            mix, other = tree.nodes.new('ShaderNodeMixShader'), tree.nodes.new('ShaderNodeBsdfDiffuse')
            tree.links.new(shader.outputs[0], mix.inputs[1])
            tree.links.new(other.outputs[0], mix.inputs[2])
            tree.links.new(mix.outputs[0], output.inputs['Surface'])
        obj.data.materials.append(material)
        return material

    def choose(self, *kinds) -> None:
        for kind, name in SWITCH.items():
            setattr(self.props, name, kind in kinds)

    def move_uv(self, low) -> None:
        uv = low.data.uv_layers[LAYER].uv
        uv[0].vector = uv[0].vector + Vector((.01, 0))
        low.data.update()

    @staticmethod
    def move_vertex(obj) -> None:
        obj.data.vertices[0].co *= 1.01
        obj.data.update()

    def refresh_source_key(self) -> None:
        """ARCH 6.8: the stale function of GENERATE refreshes the key before the one of BAKE is asked."""
        addon_module('source.api').source_key(self.ctx, refresh=True)

    # -- the operator --

    def bake(self) -> tuple[set, str]:
        """Blocking bake: the result and what the user was told."""
        try:
            result = bpy.ops.retopro.bake()
        except RuntimeError as ex:             # poll failed or an error was reported
            return {'CANCELLED'}, str(ex)
        return result, self.runtime.message[1]

    def bake_ok(self, *kinds) -> str:
        if kinds:
            self.choose(*kinds)
        result, text = self.bake()
        self.assertEqual(result, {'FINISHED'}, f'the bake did not finish: {text}')
        return text

    def bake_refused(self, text: str = '') -> str:
        """The bake must fail with `text`, without a traceback and without a running job."""
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result, told = self.bake()
        self.assertEqual(result, {'CANCELLED'})
        self.assertIn(text, told)
        self.assertTrue(told.strip(), 'the user was not told why nothing was baked')
        self.assertNotIn('Internal error', told)
        self.assertNotIn('Traceback', errors.getvalue())
        self.assertIsNone(self.runtime.active)
        return told

    def bake_modal(self, events=(), **options) -> set:
        cls = bpy.types.RETOPRO_OT_bake
        for name in ('invoke', 'modal', 'execute', 'cancel'):
            self.assertTrue(hasattr(cls, name), f'retopro.bake has no {name}(), so it is no job operator (ARCH 6.5)')
        return self.run_modal('retopro.bake', events, **options)

    # -- the stand-in worker --

    def use_fake_worker(self, mode: str = 'ok', *, fail=(), shade: float = .2, warnings=()) -> None:
        """Let `engine_client.worker_argv` find the stand-in. Modes: ok, slow (until `release`), error, silent."""
        client = addon_module('core.engine_client')
        self.assertTrue(hasattr(client, 'ROOT'), 'core/engine_client.py is frozen and has ROOT')
        folder = self.tmp('stand-in/workers')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'bake_worker.py'), 'w', encoding='utf-8') as fh:
            fh.write(FAKE_WORKER)
        with open(os.path.join(folder, 'plan.json'), 'w', encoding='utf-8') as fh:
            json.dump({'mode': mode, 'fail': list(fail), 'shade': shade, 'warnings': list(warnings)}, fh)
        for name in ('go', 'seen.json', 'pair.blend'):
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(folder, name))
        if client.ROOT != os.path.dirname(folder):
            patch = mock.patch.object(client, 'ROOT', os.path.dirname(folder))
            patch.start()
            self.addCleanup(patch.stop)

    def seen(self) -> dict:
        path = self.tmp('stand-in/workers/seen.json')
        self.assertTrue(os.path.isfile(path), 'no bake worker was started through engine_client.worker_argv')
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)

    def release(self, _op=None) -> None:
        with open(self.tmp('stand-in/workers/go'), 'w', encoding='utf-8'):
            pass

    def working(self, _op) -> bool:
        """Event function: wait until the child has reported progress."""
        active = self.runtime.active
        return active is not None and active.job.progress > .05

    def handed_over(self, look):
        """`look(low, high)` on the objects in the library that the worker was given."""
        job, path = self.seen()['job'], self.tmp('stand-in/workers/pair.blend')
        before = set(bpy.data.objects)
        with bpy.data.libraries.load(path) as (_there, here):
            here.objects = [job['low'], job['high']]
        try:
            low, high = here.objects
            self.assertIsNotNone(low, 'the low-res is not in the library')
            self.assertIsNotNone(high, 'the source is not in the library')
            return look(low, high)
        finally:
            bpy.data.batch_remove(set(bpy.data.objects) - before)

    def out(self, name: str = '') -> str:
        return os.path.join(self.tmp('out'), name) if name else self.tmp('out')

    def out_files(self) -> list[str]:
        return sorted(os.listdir(self.out())) if os.path.isdir(self.out()) else []

    # -- the real worker --

    def run_worker(self, low, high, kinds, *, res: int = 512, margin: int = 4, cage=None, formats=None,
                   convention: str = 'OPENGL', files=None, **changes):
        """Start the real worker as CONTRACT 13 says and return the ended `Job`."""
        client, jobs = addon_module('core.engine_client'), addon_module('core.job')
        self._jobs = getattr(self, '_jobs', 0) + 1
        folder = self.tmp(f'job {self._jobs}')
        os.makedirs(os.path.join(folder, 'maps'))
        library, path = os.path.join(folder, 'pair.blend'), os.path.join(folder, 'job.json')
        self.ctx.view_layer.update()
        bpy.data.libraries.write(library, {low, high}, path_remap='ABSOLUTE', fake_user=False)
        defaults = {'NORMAL': 'PNG16', 'HEIGHT': 'EXR32', 'AO': 'PNG8', 'COLOR': 'PNG8', **(formats or {})}
        maps = []
        for kind in kinds:
            suffix = kind.lower() + ('.exr' if defaults[kind] == 'EXR32' else '.png')
            item = {'type': kind, 'file': os.path.join(folder, 'maps', 'Head_retopo_' + suffix),
                    'format': defaults[kind]}
            if kind == 'NORMAL':
                item.update(samples=4, convention=convention)
            if kind == 'AO':
                item['samples'] = 32
            item['file'] = (files or {}).get(kind, item['file'])
            maps.append(item)
        job = {'schema': 1, 'kind': 'bake', 'report': os.path.join(folder, 'report.json'), 'library': library,
               'low': low.name, 'high': high.name, 'uv_layer': low.retopro.uv_layer or LAYER, 'resolution': res,
               'margin': margin, 'cage': cage or {'mode': 'AUTO', 'extrusion': 0.0, 'ray_distance': 0.0}, 'maps': maps,
               **changes}
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(job, fh)
        running = jobs.Job(jobs.JobSpec(argv=client.worker_argv('bake_worker.py', path), report=job['report'],
                                        output=None, env=client.child_env(folder)))
        try:
            running.wait(240)
        finally:
            running.cancel()
        return running

    def worker_ok(self, *args, **options) -> dict[str, dict]:
        """The report entries by type. Every requested map must be good."""
        job = self.run_worker(*args, **options)
        self.assertEqual(job.state, 'DONE', f'the worker failed: {job.error}\n{job.log[-1500:]}')
        self.assertFalse(job.partial, job.report)
        self.last_report = job.report
        entries = {e['type']: e for e in job.report['maps']}
        self.assertEqual(sorted(entries), sorted(args[2]))
        self.assertTrue(all(e['ok'] for e in entries.values()), entries)
        return entries

    def codes(self) -> set[str]:
        return {w['code'] for w in self.last_report['warnings']}

    def warned(self, code: str) -> None:
        self.assertIn(code, self.codes())

    def height_error(self, low, high, entry, res: int, far: float) -> np.ndarray:
        """|baked height - ray-cast truth| in world units at random texels."""
        texels = Texels(low, LAYER, res)
        picked = texels.pick()
        co, tris = addon_module('core.mesh_bridge').world_triangles(self.ctx, high)
        truth, _face = cast(co, tris, texels.co[picked], texels.normal[picked], far)
        image, _depth = read_image(entry['file'])
        height = (texels.values(image, picked)[:, 0] - entry['midlevel']) * entry['scale']
        known = ~np.isnan(truth)
        self.assertGreater(known.mean(), .98, 'the test scene is wrong: the reference rays miss')
        return np.abs(height - truth)[known]


@contextlib.contextmanager
def recorded_disk_access():
    """Names of the file functions that were called inside the block."""
    calls: list[str] = []

    def watch(owner, name):
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            calls.append(f'{name}({args[0] if args else ""!r})')
            return original(*args, **kwargs)
        return mock.patch.object(owner, name, wrapper)
    with contextlib.ExitStack() as stack:
        for owner, name in ((builtins, 'open'), (os, 'stat'), (os, 'lstat'), (os, 'access'), (os, 'listdir'),
                            (os, 'scandir'), (os, 'mkdir'), (os, 'makedirs')):
            stack.enter_context(watch(owner, name))
        yield calls


# -- names, properties, api ------------------------------------------------------------------------------------------

class InterfaceTest(BakeCase):

    def test_settings(self):
        """ARCH 5.1, table `.bake`: names, types, defaults and limits."""
        rna = self.props.bl_rna.properties
        for name, default in (('use_normal', True), ('use_height', True), ('use_ao', False), ('use_color', False)):
            self.assertEqual((name, rna[name].type, rna[name].default), (name, 'BOOLEAN', default))
        for name, default, items in (
                ('resolution', '2048', {'1024', '2048', '4096', '8192'}), ('cage_mode', 'AUTO', {'AUTO', 'MANUAL'}),
                ('normal_format', 'PNG16', {'PNG16', 'PNG8', 'EXR32'}),
                ('normal_convention', 'OPENGL', {'OPENGL', 'DIRECTX'}), ('height_format', 'EXR32', {'EXR32', 'PNG16'})):
            self.assertEqual((name, rna[name].default, {i.identifier for i in rna[name].enum_items}),
                             (name, default, items))
        for name, default, low, high in (('margin', 16, 0, 128), ('ao_samples', 32, 1, 1024)):
            self.assertEqual((name, rna[name].type, rna[name].default, rna[name].hard_min, rna[name].hard_max),
                             (name, 'INT', default, low, high))
        for name in ('cage_extrusion', 'cage_ray_distance'):
            self.assertEqual((name, rna[name].type, rna[name].default, rna[name].hard_min, rna[name].subtype),
                             (name, 'FLOAT', 0.0, 0.0, 'DISTANCE'))
        self.assertEqual((rna['output_dir'].default, rna['output_dir'].subtype), ('//retopro_maps/', 'DIR_PATH'))
        self.assertIs(addon_module('bake.props').SettingsPG, type(self.props))

    def test_step(self):
        """ARCH 6.8 and 9: bake/step.py has STEP, a StepDef that core.steps lists as the fifth step."""
        steps = addon_module('core.steps')
        self.assertIsInstance(self.step, steps.StepDef)
        self.assertEqual((self.step.id, steps.index('BAKE')), ('BAKE', 4))
        self.assertIs(steps.steps()[4], self.step)
        self.assertTrue(self.step.label and self.step.title and self.step.hint and self.step.icon)

    def test_operator(self):
        """ARCH 7.3, 6.5 and 4: `retopro.bake`, a job operator of kind 'bake' with UNDO and without REGISTER."""
        cls = bpy.types.RETOPRO_OT_bake
        self.assertEqual(cls.bl_idname.lower().replace('_ot_', '.'), 'retopro.bake')
        self.assertIn('UNDO', cls.bl_options)
        self.assertNotIn('REGISTER', cls.bl_options)
        self.assertTrue(issubclass(cls, addon_module('core.job_operator').JobOperator))
        self.assertEqual(cls.job_kind, 'bake')
        self.assertTrue(cls.job_label)

    def test_last_bake(self):
        """ARCH 9.5: the manifest from bake_json; None without a retopo, without a bake and without a finished map."""
        self.assertIsNone(self.api.last_bake(self.ctx))
        _source, low = self.scene()
        self.assertIsNone(self.api.last_bake(self.ctx))
        manifest = self.make_bake(low, ('NORMAL', 'AO'))
        self.assertEqual(self.api.last_bake(self.ctx), manifest)
        for text in (json.dumps({**manifest, 'maps': {}, 'failed': [{'type': 'AO', 'message': 'x'}]}), '{broken', ''):
            low.retopro.bake_json = text
            self.assertIsNone(self.api.last_bake(self.ctx), text)

    def test_last_bake_of_deleted_retopo(self):
        """ARCH 5.3: an object that was deleted with X counts as gone, although pointers still return it."""
        _source, low = self.scene()
        self.make_bake(low)
        self.delete_like_user(low)
        self.assertIsNone(self.api.last_bake(self.ctx))
        self.assertIsNone(self.api.map_info(self.ctx, 'NORMAL'))
        self.assertEqual(self.api.missing_files(self.ctx), [])
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)

    def test_map_info(self):
        """ARCH 9.5: one entry of the manifest, with `file` absolute also when the manifest has a // path."""
        _source, low = self.scene()
        self.assertIsNone(self.api.map_info(self.ctx, 'NORMAL'))
        manifest = self.make_bake(low, ('NORMAL', 'HEIGHT'))
        info = self.api.map_info(self.ctx, 'HEIGHT')
        self.assertEqual(info, manifest['maps']['HEIGHT'])
        self.assertIsNone(self.api.map_info(self.ctx, 'COLOR'))
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        low = bpy.data.objects['Head_retopo']
        manifest['maps']['NORMAL']['file'] = '//maps/Head_retopo_normal.png'
        low.retopro.bake_json = json.dumps(manifest)
        path = self.api.map_info(self.ctx, 'NORMAL')['file']
        self.assertTrue(os.path.isabs(path))
        self.assertTrue(os.path.samefile(path, self.tmp('maps/Head_retopo_normal.png')))
        self.assertEqual(self.api.last_bake(self.ctx)['maps']['NORMAL']['file'], '//maps/Head_retopo_normal.png')

    def test_missing_files(self):
        """ARCH 9.5: the map types whose file is gone, by looking at the disk."""
        _source, low = self.scene()
        self.assertEqual(self.api.missing_files(self.ctx), [])
        manifest = self.make_bake(low, ('NORMAL', 'HEIGHT', 'AO'))
        self.assertEqual(self.api.missing_files(self.ctx), [])
        os.remove(manifest['maps']['HEIGHT']['file'])
        self.assertEqual(self.api.missing_files(self.ctx), ['HEIGHT'])
        shutil.rmtree(self.tmp('maps'))
        self.assertEqual(sorted(self.api.missing_files(self.ctx)), ['AO', 'HEIGHT', 'NORMAL'])

    def test_two_functions_never_touch_the_disk(self):
        """ARCH 9.5: last_bake and map_info never touch the disk, because draw and blocker use them."""
        _source, low = self.scene()
        self.make_bake(low)
        with recorded_disk_access() as calls:
            self.api.last_bake(self.ctx)
            self.api.map_info(self.ctx, 'NORMAL')
        self.assertEqual(calls, [])


class ManualCageTest(BakeCase):

    def test_from_the_size_of_the_source(self):
        """ARCH 5.1 `cage_mode`: without a bake, MANUAL starts with 2% and 4% of the source's world diagonal."""
        source = assets.to_object('Head', *assets.sphere(3))
        source.scale = (1, 2, 3)
        self.make_low(source, 150)
        diagonal = addon_module('core.scene').world_diagonal(source)
        self.assertAlmostEqual(diagonal, 2 * math.sqrt(14), places=1)
        self.props.cage_mode = 'MANUAL'
        self.assertAlmostEqual(self.props.cage_extrusion, .02 * diagonal, places=5)
        self.assertAlmostEqual(self.props.cage_ray_distance, .04 * diagonal, places=5)

    def test_from_the_last_bake(self):
        """ARCH 5.1 `cage_mode` and A6 Verify: MANUAL starts with the automatic values of the last bake."""
        _source, low = self.scene()
        manifest = self.make_bake(low)
        manifest['maps']['NORMAL']['cage'].update(extrusion=.0321, ray_distance=.0654)
        low.retopro.bake_json = json.dumps(manifest)
        self.props.cage_mode = 'MANUAL'
        self.assertAlmostEqual(self.props.cage_extrusion, .0321, places=6)
        self.assertAlmostEqual(self.props.cage_ray_distance, .0654, places=6)

    def test_own_values_are_kept(self):
        """ARCH 5.1 `cage_mode`: only filled in while both distances are 0."""
        self.scene()
        for extrusion, ray in ((.5, 0.0), (0.0, .7), (.3, .4)):
            self.props.cage_mode = 'AUTO'
            self.props.cage_extrusion, self.props.cage_ray_distance = extrusion, ray
            self.props.cage_mode = 'MANUAL'
            self.assertAlmostEqual(self.props.cage_extrusion, extrusion, places=6)
            self.assertAlmostEqual(self.props.cage_ray_distance, ray, places=6)


# -- the wizard step -------------------------------------------------------------------------------------------------

class StepTest(BakeCase):

    def show(self) -> list:
        """The wizard panel on the BAKE screen."""
        self.settings.wizard.furthest, self.settings.wizard.step = 4, 'BAKE'
        return self.draw_wizard()

    def test_blocker(self):
        """ARCH 7.2 BAKE: "Bake at least one map" while last_bake() is None, then nothing. PLAN 3, screen 5."""
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)
        _source, low = self.scene()
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)
        self.make_bake(low, ('AO',))
        self.assertEqual(self.step.blocker(self.ctx), '')
        low.retopro.bake_json = ''             # what Generate and Unwrap do
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)

    def test_enter_shows_source_and_wire(self):
        """ARCH 7.2 BAKE enter: source and low are visible, guides are not, and the low is drawn as WIRE."""
        source, low = self.scene()
        source.hide_set(True)
        low.hide_set(True)
        low.display_type = 'TEXTURED'
        self.step.enter(self.ctx)
        self.assertFalse(source.hide_get())
        self.assertFalse(low.hide_get())
        self.assertEqual((low.display_type, low.show_in_front, low.show_wire), ('WIRE', True, False))

    def test_enter_reports_a_missing_file(self):
        """ARCH 7.2, 9.5 and A6 Verify: a deleted file is reported on entering and does not lock the step."""
        _source, low = self.scene()
        manifest = self.make_bake(low, ('NORMAL', 'AO'))
        self.step.enter(self.ctx)
        self.assertEqual(self.runtime.message, ('', ''), 'nothing is missing yet')
        os.remove(manifest['maps']['NORMAL']['file'])
        self.step.enter(self.ctx)
        self.assertIn('Normal map file is missing', self.runtime.message[1])
        self.assertIn(self.runtime.message[0], ('WARNING', 'ERROR'))
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertIsNotNone(self.api.last_bake(self.ctx))

    def test_enter_reports_several_missing_files(self):
        """ARCH 7.2: enter reports missing map files."""
        # AMBIGUOUS: 9.5 gives the sentence for one file only. Expected here: every missing map is named.
        _source, low = self.scene()
        self.make_bake(low, ('NORMAL', 'HEIGHT'))
        shutil.rmtree(self.tmp('maps'))
        self.step.enter(self.ctx)
        for kind in ('NORMAL', 'HEIGHT'):
            self.assertRegex(self.runtime.message[1].lower(), LABELS[kind])
        self.assertIn('missing', self.runtime.message[1])

    def test_enter_without_objects(self):
        """ARCH 7.1: an exception in enter must never trap the user, so it copes with an empty scene."""
        self.step.enter(self.ctx)
        self.step.leave(self.ctx)
        self.assertEqual(self.runtime.message, ('', ''))

    def test_leave_does_nothing(self):
        """ARCH 7.2 BAKE leave: nothing."""
        source, low = self.scene()
        self.make_bake(low)
        self.step.enter(self.ctx)
        before = (source.hide_get(), low.hide_get(), low.display_type, low.retopro.bake_json)
        self.step.leave(self.ctx)
        self.assertEqual((source.hide_get(), low.hide_get(), low.display_type, low.retopro.bake_json), before)

    def test_stale(self):
        """ARCH 6.8 notices and 9.5: '' without a result and right after a bake, else the exact notice."""
        self.assertEqual(self.step.stale(self.ctx), '')
        source, low = self.scene()
        self.assertEqual(self.step.stale(self.ctx), '')
        for what, change in (('UVs', lambda: self.move_uv(low)), ('retopo', lambda: self.move_vertex(low)),
                             ('source', lambda: self.move_vertex(source))):
            with self.subTest(changed=what):
                self.make_bake(low)
                self.refresh_source_key()
                self.assertEqual(self.step.stale(self.ctx), '')
                change()
                self.refresh_source_key()
                self.assertEqual(self.step.stale(self.ctx), STALE)
                self.assertEqual(self.step.blocker(self.ctx), '', 'an old result does not lock Next')

    def test_stale_after_choosing_another_uv_map(self):
        """ARCH 6.8: "The retopo, its UVs or the source changed since this bake"."""
        # AMBIGUOUS: `stale` compares low_key, which names one UV layer. Expected here: another map counts as changed.
        _source, low = self.scene()
        self.make_bake(low)
        self.refresh_source_key()
        low.data.uv_layers.new(name='Mine')
        low.retopro.uv_layer, low.retopro.uv_origin = 'Mine', 'USER'
        self.assertEqual(self.step.stale(self.ctx), STALE)

    def test_stale_ignores_moving_the_objects(self):
        """ARCH 6.4: the fingerprint is taken in local space, so moving an object is no change."""
        source, low = self.scene()
        self.make_bake(low)
        source.location.x = low.location.x = 3
        self.ctx.view_layer.update()
        self.refresh_source_key()
        self.assertEqual(self.step.stale(self.ctx), '')

    # -- what the screen shows --

    def test_all_controls(self):
        """PLAN 3, screen 5: maps, resolution, margin, cage, output folder, format, and the button that bakes."""
        source, _low = self.scene()
        self.add_material(source)
        self.choose(*KINDS)
        items = self.show()
        shown = {i.what: i for i in items if i.call.startswith('prop')}
        for name in ('use_normal', 'use_height', 'use_ao', 'use_color', 'resolution', 'margin', 'cage_mode',
                     'output_dir', 'normal_format', 'normal_convention', 'height_format', 'ao_samples'):
            self.assertIn(name, shown)
            self.assertTrue(shown[name].enabled, name)
        self.assertIn('retopro.bake', [i.what for i in items if i.call == 'operator'])

    def test_cage_fields(self):
        """PLAN 3 "cage distance (automatic, with override)"; ARCH 7.2: the warning for a manual extrusion of 0."""
        self.scene()
        text = screen_text(self.show())
        self.assertNotIn(ZERO_CAGE, text)
        self.props.cage_mode = 'MANUAL'
        items = self.show()
        self.assertLessEqual({'cage_extrusion', 'cage_ray_distance'}, {i.what for i in items if i.enabled})
        self.assertNotIn(ZERO_CAGE, screen_text(items))
        self.props.cage_extrusion = 0
        self.assertIn(ZERO_CAGE, screen_text(self.show()))
        self.props.cage_mode = 'AUTO'
        self.assertNotIn(ZERO_CAGE, screen_text(self.show()), 'the manual distances are not used now')

    def test_colour_needs_a_colour_source(self):
        """ARCH 7.2 BAKE: Colour is disabled with a reason without material and colour attribute, else enabled."""
        source, _low = self.scene()

        def colour():
            items = self.show()
            return next(i for i in items if i.what == 'use_color').enabled, screen_text(items)
        enabled, text = colour()
        self.assertFalse(enabled)
        self.assertRegex(text.lower(), r'material|colou?r attribute')
        source.data.color_attributes.new('Col', 'FLOAT_COLOR', 'POINT')
        self.assertTrue(colour()[0], 'a colour attribute is enough')
        source.data.color_attributes.remove(source.data.color_attributes['Col'])
        self.assertFalse(colour()[0])
        self.add_material(source)
        self.assertTrue(colour()[0], 'a material is enough')

    def test_uv_map_name(self):
        """ARCH 7.2 BAKE and 9.3: the name of the UV map that will be used."""
        _source, low = self.scene()
        self.assertIn(LAYER, screen_text(self.show()))
        low.data.uv_layers.new(name='My own map')
        low.retopro.uv_layer, low.retopro.uv_origin = 'My own map', 'USER'
        self.assertIn('My own map', screen_text(self.show()))

    def test_finished_and_failed_maps(self):
        """ARCH 7.2 BAKE: after a bake, the finished maps, and the failed ones with their message."""
        _source, low = self.scene()

        def count(kind):
            return len(re.findall(LABELS[kind], screen_text(self.show()).lower()))      # texts may be wrapped
        before = {kind: count(kind) for kind in KINDS}
        manifest = self.make_bake(low, ('NORMAL', 'HEIGHT'))
        manifest['failed'] = [{'type': 'AO', 'message': 'Ran out of patience in a test'}]
        low.retopro.bake_json = json.dumps(manifest)
        for kind, more in (('NORMAL', True), ('HEIGHT', True), ('AO', True), ('COLOR', False)):
            self.assertEqual(count(kind) > before[kind], more, kind)
        self.assertIn('Ran out of patience in a test', screen_text(self.show()))

    def test_draw_and_blocker_stay_away_from_disk_and_mesh(self):
        """ARCH 7.1 and A6 Verify: draw and blocker work with the output folder removed, without file access and
        fingerprints, and write nothing (`draw_wizard` compares all settings)."""
        source, low = self.scene()
        self.add_material(source)
        self.make_bake(low, KINDS)
        self.choose(*KINDS)
        self.props.cage_mode = 'MANUAL'
        shutil.rmtree(self.tmp('maps'))
        before = low.retopro.bake_json
        layout = self.show()                   # once, so that caches are filled
        bridge = addon_module('core.mesh_bridge')
        with mock.patch.object(bridge, 'fingerprint', side_effect=AssertionError('fingerprint during draw')), \
                recorded_disk_access() as calls:
            self.assertEqual(len(self.show()), len(layout))
            self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertEqual(calls, [])
        self.assertEqual(low.retopro.bake_json, before)

    def test_draws_in_every_state(self):
        """ARCH 13 A1 Done and 7.2: the screen draws without a source, a retopo, UVs, or with a deleted source."""
        self.show()
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        self.show()
        self.make_low(source, 150, uv=False)
        self.show()
        self.delete_like_user(source)
        self.show()


# -- what the operator hands to the worker ---------------------------------------------------------------------------

class HandOverTest(BakeCase):

    def test_job_file(self):
        """CONTRACT 13.3: every field of the bake job for all four maps with the default formats. `high` names the
        object of the library that has the source's shape: since WK2-1 of the second review round that is a copy
        with the modifiers applied, called '<source> baked', not the artist's object with its modifiers."""
        source, low = self.scene()
        self.add_material(source)
        self.props.margin, self.props.ao_samples = 9, 48
        self.use_fake_worker()
        self.bake_ok(*KINDS)
        seen = self.seen()
        job, folder = seen['job'], os.path.dirname(seen['job_path'])
        self.assertEqual({k: job[k] for k in ('schema', 'kind', 'low', 'high', 'uv_layer', 'resolution', 'margin')},
                         {'schema': 1, 'kind': 'bake', 'low': 'Head_retopo', 'high': 'Head baked', 'uv_layer': LAYER,
                          'resolution': 1024, 'margin': 9})
        self.assertEqual(job['cage'], {'mode': 'AUTO', 'extrusion': 0.0, 'ray_distance': 0.0})
        self.assertEqual(job['library'], os.path.join(folder, 'pair.blend'))
        self.assertEqual(job['report'], os.path.join(folder, 'report.json'))
        self.assertTrue(os.path.isabs(folder))
        maps = {m['type']: m for m in job['maps']}
        self.assertEqual(len(job['maps']), 4)
        for kind, form in (('NORMAL', 'PNG16'), ('HEIGHT', 'EXR32'), ('AO', 'PNG8'), ('COLOR', 'PNG8')):
            self.assertEqual((maps[kind]['format'], maps[kind]['file']),
                             (form, os.path.join(folder, 'maps', FILES[kind])))
        self.assertEqual((maps['NORMAL']['samples'], maps['NORMAL']['convention']), (4, 'OPENGL'))
        self.assertEqual(maps['AO']['samples'], 48)

    def test_other_choices(self):
        """ARCH 5.1 and CONTRACT 13.3: only the chosen maps, their formats, the convention and the manual cage."""
        self.scene()
        self.props.normal_format, self.props.normal_convention = 'PNG8', 'DIRECTX'
        self.props.height_format, self.props.resolution = 'PNG16', '2048'
        self.props.cage_mode = 'MANUAL'
        self.props.cage_extrusion, self.props.cage_ray_distance = .125, .25
        self.use_fake_worker()
        self.bake_ok('NORMAL', 'HEIGHT')
        job = self.seen()['job']
        self.assertEqual(job['cage'], {'mode': 'MANUAL', 'extrusion': .125, 'ray_distance': .25})
        self.assertEqual(job['resolution'], 2048)
        maps = {m['type']: m for m in job['maps']}
        self.assertEqual(sorted(maps), ['HEIGHT', 'NORMAL'])
        self.assertEqual((maps['NORMAL']['format'], maps['NORMAL']['convention']), ('PNG8', 'DIRECTX'))
        self.assertEqual((maps['HEIGHT']['format'], os.path.basename(maps['HEIGHT']['file'])),
                         ('PNG16', 'Head_retopo_height.png'))
        self.assertEqual(self.out_files(), ['Head_retopo_bake.json', 'Head_retopo_height.png',
                                            'Head_retopo_normal.png'])

    def test_exr_normal(self):
        """ARCH 5.1 `normal_format` EXR32 and section 4 "Baked files"."""
        # AMBIGUOUS: section 4 lists only `<low>_normal.png`, but EXR32 can be chosen. Expected: the name ends in .exr.
        self.scene()
        self.props.normal_format = 'EXR32'
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual(self.seen()['job']['maps'][0]['format'], 'EXR32')
        self.assertIn('Head_retopo_normal.exr', self.out_files())

    def test_launch(self):
        """CONTRACT 13.1, 12 and 2: the command line, and a user profile inside the job directory."""
        self.scene()
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        seen = self.seen()
        argv, folder = seen['argv'], os.path.dirname(seen['job_path'])
        self.assertEqual(argv[1:6], ['-b', '--factory-startup', '--python-exit-code', '6', '--python'])
        self.assertEqual(argv[7:], ['--', seen['job_path']])
        self.assertRegex(os.path.basename(folder), r'^retopro_bake_')
        self.assertEqual(os.path.realpath(os.path.dirname(folder)), os.path.realpath(bpy.app.tempdir))
        self.assertEqual(seen['env']['VECLIB_MAXIMUM_THREADS'], '1')
        for name in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS'):
            self.assertTrue(seen['env'][f'BLENDER_USER_{name}'].startswith(os.path.join(folder, 'profile')), name)
        self.assertFalse(os.path.exists(folder), 'the job directory is removed when the job ends')

    def test_preview_modifier(self):
        """ARCH 9.4: our preview modifier is removed from the low before the library is written, the user's is kept."""
        _source, low = self.scene()
        low.modifiers.new('RetoPro Preview Subdivision', 'SUBSURF')
        low.modifiers.new('Mine', 'DISPLACE')
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual([m.name for m in low.modifiers], ['Mine'], 'in the user\'s file')
        self.assertEqual(self.handed_over(lambda a, _b: [m.name for m in a.modifiers]), ['Mine'], 'in the library')

    def test_original_is_baked_not_the_fixed_copy(self):
        """ARCH 9.1: maps are baked from the original, also when the engine gets a fixed copy."""
        source, _low = self.scene()
        copy = assets.to_object('Head_retopro_fixed', *assets.sphere(2))
        copy.retopro.role, copy.retopro.source = 'PREPARED', source
        self.refresh_source_key()
        copy['retopro_source_key'] = addon_module('source.api').source_key(self.ctx)
        self.settings.source.prepared = copy
        self.assertEqual(addon_module('source.api').get_engine_input(self.ctx), copy)
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual(self.seen()['job']['high'], 'Head baked')       # the original's shape (WK2-1), see above
        self.assertEqual(self.handed_over(lambda _a, b: len(b.data.vertices)), len(source.data.vertices))

    def test_current_retopo_is_baked_not_a_backup(self):
        """ARCH 4: the scene's link says which retopo is the current one; a copy belongs to the user."""
        _source, low = self.scene()
        backup = low.copy()
        backup.data = low.data.copy()
        self.ctx.scene.collection.objects.link(backup)
        backup.name = 'AAA'
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual(self.seen()['job']['low'], low.name)
        self.assertTrue(low.retopro.bake_json)
        self.assertEqual(backup.retopro.bake_json, '')

    def test_users_own_uv_map(self):
        """PLAN 1 "Existing user UVs are respected"; ARCH 9.3: the recorded or the render-active map is baked."""
        _source, low = self.scene()
        low.data.uv_layers.new(name='Mine')
        low.retopro.uv_layer, low.retopro.uv_origin = 'Mine', 'USER'
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual(self.seen()['job']['uv_layer'], 'Mine')
        self.assertEqual(self.manifest(low)['uv_layer'], 'Mine')

    def test_unsaved_painted_image(self):
        """ARCH 9.4: warn when the source uses an image that was painted but never saved."""
        # AMBIGUOUS: the document does not say where. Accepted: the message, the manifest, the question before the
        # job, or the screen; it must speak of an image.
        source, low = self.scene()
        image = bpy.data.images.new('Hand painted', 8, 8)
        image.pixels[0] = .7
        self.assertTrue(image.is_dirty and not image.filepath)
        self.add_material(source, image=image)
        self.use_fake_worker()
        told = [self.bake_ok('COLOR'), json.dumps(self.manifest(low)['warnings'])]

        def ask(op, _context):                 # the dialog cannot be shown headless: keep its text
            told.append(op.message)
            return {'CANCELLED'}
        with mock.patch.object(bpy.types.RETOPRO_OT_confirm_job, 'execute', ask):
            self.bake_modal()
        told += [self.reports, self.runtime.message[1]]
        self.settings.wizard.furthest, self.settings.wizard.step = 4, 'BAKE'
        told.append(screen_text(self.draw_wizard()))
        self.assertRegex(' '.join(told), r'(?i)\bimages?\b|Hand painted')


# -- what the operator does with the result --------------------------------------------------------------------------

class ResultTest(BakeCase):

    def test_files_manifest_and_images(self):
        """ARCH 9.4 last paragraph, 9.5 and 4: files, <low>_bake.json, the manifest and the loaded images."""
        source, low = self.scene()
        self.add_material(source)
        self.use_fake_worker()
        self.bake_ok(*KINDS)
        self.assertEqual(self.runtime.message[0], 'INFO')
        self.assertEqual(self.out_files(), sorted([*FILES.values(), 'Head_retopo_bake.json']))
        manifest = self.manifest(low)
        with open(self.out('Head_retopo_bake.json'), encoding='utf-8') as fh:
            self.assertEqual(json.load(fh), manifest)
        self.assertEqual((manifest['schema'], manifest['uv_layer'], manifest['failed'], manifest['warnings']),
                         (1, LAYER, [], []))
        bridge = addon_module('core.mesh_bridge')
        self.assertEqual(manifest['low_key'], bridge.fingerprint(self.ctx, low, evaluated=False, uv_layer=LAYER))
        self.assertEqual(manifest['source_key'], addon_module('source.api').source_key(self.ctx, refresh=True))
        self.assertEqual(sorted(manifest['maps']), sorted(KINDS))
        for kind, entry in manifest['maps'].items():
            with self.subTest(map=kind):
                stem = os.path.splitext(FILES[kind])[0]
                self.assertTrue(os.path.samefile(entry['file'], self.out(FILES[kind])))
                self.assertEqual((entry['type'], entry['image'], entry['resolution'], entry['ok']),
                                 (kind, stem, 1024, True))
                self.assertEqual((entry['width'], entry['height'], entry['seconds']), (1024, 1024, .1))
                self.assertAlmostEqual(entry['cage']['extrusion'], .0123)
                self.assertAlmostEqual(entry['cage']['ray_distance'], .0456)
                image = bpy.data.images[stem]
                space = 'sRGB' if kind == 'COLOR' else 'Non-Color'
                self.assertEqual((entry['colorspace'], image.colorspace_settings.name), (space, space))
                self.assertTrue(os.path.samefile(bpy.path.abspath(image.filepath), self.out(FILES[kind])))
                self.assertEqual(tuple(image.size), (1024, 1024))
        self.assertEqual(manifest['maps']['NORMAL']['convention'], 'OPENGL')
        self.assertEqual([manifest['maps']['HEIGHT'][k] for k in ('midlevel', 'scale', 'min', 'max')],
                         [0.0, 1.0, -.07, .06])
        self.assertEqual(self.api.last_bake(self.ctx), manifest)
        self.assertEqual(self.api.missing_files(self.ctx), [])
        self.assertEqual(self.step.blocker(self.ctx), '', 'Next is unlocked')
        self.assertEqual(self.step.stale(self.ctx), '')
        self.assertNotIn('BAKE', self.runtime.stale)

    def test_nothing_else_changes(self):
        """PLAN 6: the source is never modified. CONTRACT 13: the bake scene exists only in the child."""
        source, low = self.scene()
        self.add_material(source)
        source.modifiers.new('Swell', 'DISPLACE').strength = .01
        source.select_set(True)
        self.ctx.view_layer.objects.active = source
        shape = addon_module('core.mesh_bridge').mesh_hash(low)

        def state():
            return ({name: len(getattr(bpy.data, name)) for name in ('objects', 'meshes', 'materials', 'worlds',
                                                                     'scenes', 'libraries', 'collections')},
                    self.ctx.scene.render.engine, [o.name for o in self.ctx.selected_objects],
                    self.ctx.view_layer.objects.active, [m and m.name for m in low.data.materials],
                    source.hide_get(), low.hide_get(), source.hide_render, low.hide_render)
        before = state()
        self.use_fake_worker()
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            self.bake_ok('NORMAL', 'HEIGHT')
        self.assertEqual(state(), before)
        self.assertEqual(addon_module('core.mesh_bridge').mesh_hash(low), shape)

    def test_relative_folder(self):
        """ARCH 9.5 `file`: starts with // when output_dir does, so that the project folder can be moved."""
        self.scene()
        self.props.output_dir = '//my maps/'
        os.makedirs(self.tmp('project'))
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('project/scene.blend'))
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        low = bpy.data.objects['Head_retopo']
        self.assertEqual(self.manifest(low)['maps']['NORMAL']['file'].replace('\\', '/'),
                         '//my maps/Head_retopo_normal.png')
        self.assertTrue(os.path.isfile(self.tmp('project/my maps/Head_retopo_normal.png')))
        bpy.ops.wm.save_mainfile()
        os.rename(self.tmp('project'), self.tmp('moved'))
        bpy.ops.wm.open_mainfile(filepath=self.tmp('moved/scene.blend'))
        self.assertEqual(self.api.missing_files(self.ctx), [])
        self.assertTrue(os.path.samefile(self.api.map_info(self.ctx, 'NORMAL')['file'],
                                         self.tmp('moved/my maps/Head_retopo_normal.png')))

    def test_absolute_folder(self):
        """ARCH 9.5 `file`: absolute when output_dir is absolute, also in a file that was never saved."""
        _source, low = self.scene()
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertTrue(os.path.isabs(self.manifest(low)['maps']['NORMAL']['file']))

    def test_file_names_of_odd_objects(self):
        """ARCH 4: file names replace characters outside [A-Za-z0-9._-] with `_`."""
        _source, low = self.scene()
        low.name = 'Tête 1/2:retopo'
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        self.assertEqual(self.out_files(), ['T_te_1_2_retopo_bake.json', 'T_te_1_2_retopo_normal.png'])
        self.assertEqual(self.manifest(low)['maps']['NORMAL']['image'], 'T_te_1_2_retopo_normal')

    def test_second_bake_replaces_the_first(self):
        """ARCH 9.4 last paragraph and 9.5: files are replaced, the images are reloaded, a new entry wins."""
        _source, low = self.scene()
        self.use_fake_worker(shade=.1)
        self.bake_ok('NORMAL')
        image = bpy.data.images['Head_retopo_normal']
        self.assertAlmostEqual(image.pixels[0], .1, delta=.01)
        count = len(bpy.data.images)
        self.use_fake_worker(shade=.6)
        self.props.normal_convention = 'DIRECTX'
        self.bake_ok('NORMAL')
        self.assertEqual(len(bpy.data.images), count, 'the image is reloaded, not loaded twice')
        self.assertAlmostEqual(bpy.data.images['Head_retopo_normal'].pixels[0], .6, delta=.01)
        self.assertAlmostEqual(float(read_image(self.out(FILES['NORMAL']))[0][0, 0, 0]), .6, delta=.01)
        self.assertEqual(self.manifest(low)['maps']['NORMAL']['convention'], 'DIRECTX')
        self.assertEqual(self.out_files(), ['Head_retopo_bake.json', FILES['NORMAL']], 'no .part file is left')

    def test_report_warnings_are_kept(self):
        """ARCH 9.5 manifest `warnings`; CONTRACT 13.3 warnings."""
        _source, low = self.scene()
        self.use_fake_worker(warnings=[{'code': 'large_cage', 'message': 'The cage is large'}])
        self.bake_ok('NORMAL')
        self.assertIn('large_cage', json.dumps(self.manifest(low)['warnings']))


class MergeTest(BakeCase):

    def setUp(self):
        super().setUp()
        self.source, self.low = self.scene()
        self.use_fake_worker()

    def types(self) -> list[str]:
        manifest = self.manifest(self.low)
        with open(self.out('Head_retopo_bake.json'), encoding='utf-8') as fh:
            self.assertEqual(json.load(fh), manifest, 'the file beside the images says the same')
        return sorted(manifest['maps'])

    def test_unchanged_mesh_keeps_the_other_maps(self):
        """ARCH 9.5 Merging and A6 Verify: Normal, then only AO: both are there."""
        self.bake_ok('NORMAL')
        first = self.manifest(self.low)['maps']['NORMAL']
        self.bake_ok('AO')
        self.assertEqual(self.types(), ['AO', 'NORMAL'])
        self.assertEqual(self.manifest(self.low)['maps']['NORMAL'], first)

    def test_changes_drop_the_other_maps(self):
        """ARCH 9.5 Merging and A6 Verify: after a change of UVs, retopo or source, only the new map remains."""
        for what, change in (('UVs', lambda: self.move_uv(self.low)), ('retopo', lambda: self.move_vertex(self.low)),
                             ('source', lambda: self.move_vertex(self.source))):
            with self.subTest(changed=what):
                self.bake_ok('NORMAL')
                self.assertIn('NORMAL', self.types())
                change()
                self.bake_ok('AO')
                self.assertEqual(self.types(), ['AO'])

    def test_another_uv_map_drops_the_other_maps(self):
        """ARCH 9.5 Merging: `uv_layer` must be unchanged as well."""
        self.bake_ok('NORMAL')
        self.low.data.uv_layers.new(name='Mine')
        self.low.retopro.uv_layer = 'Mine'
        self.bake_ok('AO')
        self.assertEqual(self.types(), ['AO'])

    def test_failed_type_keeps_its_old_entry(self):
        """ARCH 9.5 Merging: a type that failed this time keeps its old entry while nothing has changed."""
        self.bake_ok('NORMAL', 'AO')
        old = self.manifest(self.low)['maps']['AO']
        self.use_fake_worker(fail=['AO'])
        self.bake_ok('NORMAL', 'AO')
        self.assertEqual(self.types(), ['AO', 'NORMAL'])
        self.assertEqual(self.manifest(self.low)['maps']['AO'], old)
        self.assertEqual([f['type'] for f in self.manifest(self.low)['failed']], ['AO'])
        self.assertTrue(os.path.isfile(self.out(FILES['AO'])), 'the old file is still good')

    def test_failed_type_loses_its_old_entry_after_a_change(self):
        """ARCH 9.5 Merging: "under the same condition"."""
        self.bake_ok('NORMAL', 'AO')
        self.move_uv(self.low)
        self.use_fake_worker(fail=['AO'])
        self.bake_ok('NORMAL', 'AO')
        self.assertEqual(self.types(), ['NORMAL'])


class FailureTest(BakeCase):

    def test_needs_uvs(self):
        """ARCH 9.4: blocked without UVs, "The retopo mesh needs UVs". PLAN 1: Bake is locked until there are UVs."""
        source = assets.to_object('Head', *assets.sphere(3))
        self.make_low(source, 150, uv=False)
        self.props.output_dir = self.tmp('out')
        self.assertFalse(bpy.ops.retopro.bake.poll())
        self.bake_refused(NEEDS_UVS)
        self.assertEqual(self.out_files(), [])

    def test_needs_a_retopo(self):
        """ARCH 9.4 and 9.3: uv_layer() is '' without a retopo, so the bake is blocked, also after a deletion."""
        self.assertFalse(bpy.ops.retopro.bake.poll())
        _source, low = self.scene()
        self.delete_like_user(low)
        self.assertFalse(bpy.ops.retopro.bake.poll())

    def test_needs_object_mode(self):
        """ARCH 6.5: the mixin's poll blocks outside Object mode."""
        _source, low = self.scene()
        self.ctx.view_layer.objects.active = low
        bpy.ops.object.mode_set(mode='EDIT')
        self.assertFalse(bpy.ops.retopro.bake.poll())

    def test_relative_folder_needs_a_saved_file(self):
        """ARCH 9.4: a // folder requires a saved .blend: "Save the file or choose a folder"."""
        self.scene()
        self.use_fake_worker()
        self.props.output_dir = '//retopro_maps/'
        self.assertFalse(bpy.data.filepath)
        self.bake_refused(NEEDS_FOLDER)

    def test_no_map_chosen(self):
        """PLAN 3, screen 5: "Choose maps"."""
        # AMBIGUOUS: nothing says what happens when no map is chosen. Expected: refused with a reason, nothing written.
        self.scene()
        self.use_fake_worker()
        self.choose()
        self.bake_refused()
        self.assertEqual(self.out_files(), [])

    def test_folder_cannot_be_made(self):
        """ARCH 1 rule 8 and 6.5 Errors: an unusable folder gives a clear message and changes nothing."""
        _source, low = self.scene()
        with open(self.tmp('a file'), 'w', encoding='utf-8'):
            pass
        self.props.output_dir = self.tmp('a file/maps')
        self.use_fake_worker()
        self.choose('NORMAL')
        self.bake_refused()
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertEqual(low.retopro.bake_json, '')

    def test_failed_worker_keeps_the_old_result(self):
        """CONTRACT 13.3 and 6.2: the event's message is shown, and a failed bake never touches the user's folder."""
        _source, low = self.scene()
        self.use_fake_worker(shade=.1)
        self.bake_ok('NORMAL')
        manifest, files = low.retopro.bake_json, self.out_files()
        content = read_image(self.out(FILES['NORMAL']))[0]
        self.use_fake_worker('error')
        self.choose('NORMAL', 'AO')
        self.bake_refused('The stand-in failed on purpose')
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertEqual((low.retopro.bake_json, self.out_files()), (manifest, files))
        np.testing.assert_array_equal(read_image(self.out(FILES['NORMAL']))[0], content)
        self.assertEqual(self.step.blocker(self.ctx), '')

    def test_worker_that_just_ends(self):
        """CONTRACT 6.2: without an error event the user reads "exited with code N"."""
        _source, low = self.scene()
        self.use_fake_worker('silent')
        self.choose('NORMAL')
        self.bake_refused('exited with code 3')
        self.assertEqual((low.retopro.bake_json, self.out_files()), ('', []))

    def test_partial_result(self):
        """ARCH 9.5, A6 Verify and CONTRACT 8: a failing map gives a partial result that unlocks Next, in red."""
        _source, low = self.scene()
        self.use_fake_worker(fail=['AO'])
        self.bake_ok('NORMAL', 'AO')
        self.assertEqual(self.runtime.message[0], 'ERROR', 'a partial result is never presented as a success')
        manifest = self.manifest(low)
        self.assertEqual(list(manifest['maps']), ['NORMAL'])
        self.assertEqual([(f['type'], f['message']) for f in manifest['failed']], [('AO', 'AO failed on purpose')])
        self.assertEqual(self.out_files(), ['Head_retopo_bake.json', FILES['NORMAL']])
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.settings.wizard.furthest, self.settings.wizard.step = 4, 'BAKE'
        self.assertIn('AO failed on purpose', screen_text(self.draw_wizard()))

    def test_every_map_fails(self):
        """CONTRACT 13.3: no map succeeded: exit 1. Nothing is unlocked and nothing is written."""
        _source, low = self.scene()
        self.use_fake_worker(fail=['NORMAL', 'AO'])
        self.choose('NORMAL', 'AO')
        self.bake_refused('No map could be baked')
        self.assertIsNone(self.api.last_bake(self.ctx))
        self.assertEqual(self.out_files(), [])
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)


class ModalTest(BakeCase):

    def test_runs_in_the_background(self):
        """PLAN 3, screen 5 "Progress per map, cancellable" and ARCH 6.5, 5.3: the job is visible while it runs."""
        _source, low = self.scene()
        self.use_fake_worker('slow')
        self.choose('NORMAL', 'HEIGHT')
        seen = []

        def look(_op):
            active = self.runtime.active
            self.settings.wizard.furthest, self.settings.wizard.step = 4, 'BAKE'
            calls = {i.call for i in self.draw_wizard()}
            seen.append((active.kind, bool(active.label), bpy.ops.retopro.bake.poll(), 'progress' in calls))
            self.assertEqual(self.out_files(), [], 'nothing is in the folder before the end')
        self.assertEqual(self.bake_modal([self.working, 'MOUSEMOVE', look, self.release]), {'FINISHED'})
        self.assertEqual(seen, [('bake', True, False, True)])
        self.assertEqual(sorted(self.manifest(low)['maps']), ['HEIGHT', 'NORMAL'])
        self.assertIsNone(self.runtime.active)

    def test_cancel(self):
        """PLAN 3, screen 5 "cancellable" and A6 Verify: cancel leaves the output folder empty."""
        for how in ('ESC', lambda op: bpy.ops.retopro.cancel_job() and None):
            _source, low = self.scene() if how == 'ESC' else (None, self.low)
            self.low = low
            self.use_fake_worker('slow')
            self.choose('NORMAL', 'HEIGHT')
            self.assertEqual(self.bake_modal([self.working, how]), {'CANCELLED'})
            self.assertEqual(self.out_files(), [])
            self.assertEqual(low.retopro.bake_json, '')
            self.assertIn('cancelled', self.runtime.message[1])
            self.assertIsNone(self.runtime.active)
            self.assertEqual(self.job_dirs(), [])

    def test_cancel_keeps_an_earlier_result(self):
        """CONTRACT 13.3: a cancelled bake never touches the user's folder."""
        _source, low = self.scene()
        self.use_fake_worker()
        self.bake_ok('NORMAL')
        before = (low.retopro.bake_json, self.out_files())
        self.use_fake_worker('slow')
        self.assertEqual(self.bake_modal([self.working, 'ESC']), {'CANCELLED'})
        self.assertEqual((low.retopro.bake_json, self.out_files()), before)

    def test_object_deleted_while_baking(self):
        """ARCH 6.5 Objects: "... was deleted while the job was running", for the retopo and for the source."""
        for which in (0, 1):
            with self.subTest(deleted=('source', 'low')[which]):
                bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
                pair = self.scene()
                self.use_fake_worker('slow')
                self.choose('NORMAL')
                result = self.bake_modal([self.working, lambda op: self.delete_like_user(pair[which]), self.release])
                self.assertEqual(result, {'CANCELLED'})
                self.assertIn('was deleted while the job was running', self.reports)
                self.assertEqual(self.out_files(), [])
                self.assertIsNone(self.runtime.active)

    def test_edit_mode_at_the_end(self):
        """ARCH 6.5 "Waiting for the user": the result is received only after leaving Edit Mode."""
        _source, low = self.scene()
        self.use_fake_worker('slow')
        self.choose('NORMAL')
        waiting = []

        def edit(_op):
            self.ctx.view_layer.objects.active = low
            bpy.ops.object.mode_set(mode='EDIT')
            self.release()

        def told(_op):
            active = self.runtime.active
            if active.job.state != 'DONE' or 'Edit Mode' not in active.job.message:
                return False
            waiting.append((active.job.message, self.out_files()))
            bpy.ops.object.mode_set(mode='OBJECT')
        self.assertEqual(self.bake_modal([self.working, edit, told]), {'FINISHED'})
        self.assertEqual(waiting, [("Leave Edit Mode to receive the result", [])])
        self.assertEqual(list(self.manifest(low)['maps']), ['NORMAL'])

    def test_failure(self):
        """ARCH 6.5 Errors: a failing worker ends the operator with its message and leaves nothing behind."""
        self.scene()
        self.use_fake_worker('error')
        self.choose('NORMAL')
        self.assertEqual(self.bake_modal(), {'CANCELLED'})
        self.assertIn('The stand-in failed on purpose', self.reports)
        self.assertEqual(self.job_dirs(), [])


# -- the real worker, by its contract --------------------------------------------------------------------------------

class WorkerContractTest(BakeCase):

    def spheres(self, inner: float = .95, n: int = 12, level: int = 5, **options):
        """A sphere of radius 1 at the origin as the source and a coarse one inside it."""
        source = assets.to_object('Head', *assets.sphere(level))
        return source, self.add_low(source, [((0, 0, 0), (inner,) * 3)], n, **options)

    def test_report(self):
        """CONTRACT 7.1 and 13.3: envelope, map entries, cage, miss ratio and UV check; 6.2: progress up to 1."""
        source, low = self.spheres()
        entries = self.worker_ok(low, source, ('NORMAL', 'HEIGHT', 'AO'), res=256)
        report = self.last_report
        self.assertEqual((report['schema'], report['tool'], report['status']), (1, 'bake-worker', 'ok'))
        self.assertTrue(report['version'])
        self.assertGreater(report['seconds'], 0)
        for kind, entry in entries.items():
            self.assertEqual((entry['width'], entry['height'], entry['colorspace']), (256, 256, 'Non-Color'), kind)
            self.assertGreaterEqual(entry['seconds'], 0)
            self.assertTrue(os.path.isfile(entry['file']))
            self.assertEqual([n for n in os.listdir(os.path.dirname(entry['file'])) if n.endswith('.part')], [])
        self.assertEqual(entries['NORMAL']['convention'], 'OPENGL')
        self.assertEqual((entries['NORMAL']['format'], entries['HEIGHT']['format'], entries['AO']['format']),
                         ('PNG16', 'EXR32', 'PNG8'))
        cage = report['cage']
        self.assertEqual(cage['mode'], 'AUTO')
        self.assertAlmostEqual(cage['diagonal'], 2 * math.sqrt(3), delta=.05)
        self.assertGreaterEqual(cage['max_outward'], .049, 'the source is 0.05 outside the low')
        self.assertGreater(cage['extrusion'], cage['max_outward'])
        self.assertGreater(cage['ray_distance'], cage['extrusion'] + cage['max_inward'])
        self.assertLess(report['miss_ratio'], .02)
        self.assertEqual((report['uv']['flipped'], report['uv']['overlap_ratio']), (0, 0.0))
        self.assertEqual(self.codes(), set())

    def test_depth_and_size_of_the_files(self):
        """CONTRACT 13.3 `format`: PNG8, PNG16 and EXR32 give 8, 16 and 32 bits per channel."""
        source, low = self.spheres()
        depths = {'PNG8': 'uint8', 'PNG16': 'uint16', 'EXR32': 'float'}
        for formats in ({'NORMAL': 'PNG16', 'HEIGHT': 'EXR32'}, {'NORMAL': 'PNG8', 'HEIGHT': 'PNG16'},
                        {'NORMAL': 'EXR32', 'HEIGHT': 'EXR32'}):
            for kind, entry in self.worker_ok(low, source, ('NORMAL', 'HEIGHT'), res=128, formats=formats).items():
                image, depth = read_image(entry['file'])
                self.assertEqual((kind, entry['format'], depth, image.shape[:2]),
                                 (kind, formats[kind], depths[formats[kind]], (128, 128)))

    def test_bad_jobs(self):
        """CONTRACT 13.1, 6.2, 7.4: unknown schema or kind and a broken job file give `start`, then `usage`, exit 2."""
        client = addon_module('core.engine_client')
        folder = self.tmp('bad')
        os.makedirs(folder)
        path = os.path.join(folder, 'job.json')
        good = {'schema': 1, 'kind': 'bake', 'report': os.path.join(folder, 'report.json')}
        for text in (json.dumps({**good, 'schema': 2}), json.dumps({**good, 'kind': 'quadriflow'}), '{'):
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(text)
            done = subprocess.run(client.worker_argv('bake_worker.py', path), capture_output=True, timeout=120,
                                  env=client.child_env(folder))
            events = [json.loads(line) for line in done.stdout.decode('utf-8', 'replace').splitlines()
                      if line.startswith('{')]
            self.assertEqual(done.returncode, 2, text)
            self.assertEqual([e['event'] for e in events], ['start', 'error'])
            self.assertEqual((events[0]['protocol'], events[0]['tool']), (1, 'bake-worker'))
            self.assertEqual((events[1]['code'], events[1]['exit']), ('usage', 2))
            self.assertFalse(os.path.exists(good['report']))

    def test_missing_library(self):
        """CONTRACT 7.4 and 8: a library that cannot be opened is `read_failed`, and no report is written."""
        source, low = self.spheres()
        job = self.run_worker(low, source, ('NORMAL',), res=64, library=self.tmp('gone.blend'))
        self.assertEqual((job.state, job.error_code), ('FAILED', 'read_failed'), job.error)
        self.assertNotIn('Traceback', job.error)

    def test_failing_map(self):
        """CONTRACT 13.3 and 8: ok false, message, file null, `map_failed`; the others continue; exit 5."""
        # AMBIGUOUS: a map whose file cannot be written could also end the job with `write_failed` (7.4). Expected
        # here: it is a failing map, because "the others continue".
        source, low = self.spheres()
        with open(self.tmp('a file'), 'w', encoding='utf-8'):
            pass
        job = self.run_worker(low, source, ('NORMAL', 'HEIGHT'), res=64,
                              files={'NORMAL': self.tmp('a file/Head_retopo_normal.png')})
        self.assertEqual(job.state, 'DONE', job.error)
        self.assertTrue(job.partial, 'exit code 5')
        self.assertEqual(job.report['status'], 'incomplete')
        entries = {e['type']: e for e in job.report['maps']}
        self.assertEqual((entries['NORMAL']['ok'], entries['NORMAL']['file']), (False, None))
        self.assertTrue(entries['NORMAL']['message'])
        self.assertTrue(entries['HEIGHT']['ok'])
        self.assertTrue(os.path.isfile(entries['HEIGHT']['file']))
        self.assertIn('map_failed', [w['code'] for w in job.report['warnings']])

    def test_no_map_succeeds(self):
        """CONTRACT 13.3: if no map succeeded the worker exits 1 with `empty_result`."""
        source, low = self.spheres()
        with open(self.tmp('a file'), 'w', encoding='utf-8'):
            pass
        job = self.run_worker(low, source, ('NORMAL',), res=64, files={'NORMAL': self.tmp('a file/n.png')})
        self.assertEqual((job.state, job.error_code), ('FAILED', 'empty_result'), job.error)

    def test_manual_cage(self):
        """CONTRACT 13.3 `cage` MANUAL: world units, used as given; `large_cage` above 5% of the diagonal."""
        source, low = self.spheres()
        entries = self.worker_ok(low, source, ('HEIGHT',), res=256,
                                 cage={'mode': 'MANUAL', 'extrusion': .2, 'ray_distance': .4})
        cage = self.last_report['cage']
        self.assertEqual(cage['mode'], 'MANUAL')
        self.assertAlmostEqual(cage['extrusion'], .2, places=5)
        self.assertAlmostEqual(cage['ray_distance'], .4, places=5)
        self.warned('large_cage')
        self.assertLess(np.percentile(self.height_error(low, source, entries['HEIGHT'], 256, .4), 99), 1e-3 * 3.46)
        self.worker_ok(low, source, ('HEIGHT',), res=64,
                       cage={'mode': 'MANUAL', 'extrusion': .1, 'ray_distance': .2})
        self.assertNotIn('large_cage', self.codes(), '0.1 is less than 5% of 3.46')

    def test_rays_that_miss(self):
        """CONTRACT 13.3: `high_miss` when the miss ratio is above 0.02."""
        source = assets.to_object('Head', *assets.sphere(5))
        low = self.add_low(source, [((0, 0, 0), (.98, .98, .88))])     # out of reach towards the poles only
        self.worker_ok(low, source, ('HEIGHT',), res=128,
                       cage={'mode': 'MANUAL', 'extrusion': .05, 'ray_distance': .1})
        self.assertGreater(self.last_report['miss_ratio'], .1)
        self.assertLess(self.last_report['miss_ratio'], .9)
        self.warned('high_miss')

    def test_flipped_uvs(self):
        """CONTRACT 13.3: `flipped_uvs` and `uv.flipped`."""
        def mirror(uv, side):
            patch = uv[side == 2]
            uv[side == 2] = np.stack([patch[..., 0].min() + patch[..., 0].max() - patch[..., 0], patch[..., 1]], -1)
        source, low = self.spheres(uv_edit=mirror)
        self.worker_ok(low, source, ('NORMAL',), res=128)
        self.assertGreater(self.last_report['uv']['flipped'], 0)
        self.warned('flipped_uvs')
        self.assertNotIn('overlapping_uvs', self.codes())

    def test_overlapping_uvs(self):
        """CONTRACT 13.3: `overlapping_uvs` and `uv.overlap_ratio`."""
        def stack(uv, side):
            uv[side == 3] = uv[side == 1]
        source, low = self.spheres(uv_edit=stack)
        self.worker_ok(low, source, ('NORMAL',), res=128)
        self.assertGreater(self.last_report['uv']['overlap_ratio'], .05)
        self.warned('overlapping_uvs')
        self.assertNotIn('flipped_uvs', self.codes())


class HeightTest(BakeCase):

    def test_sculpt_against_ray_casts(self):
        """A6 Verify: height against ray-cast truth below 1e-3 of the diagonal. PLAN 2 and ARCH 9.4 steps 2 and 5."""
        # AMBIGUOUS: the statistic is not named. Used here: the 99th percentile over random texels.
        source = assets.sculpt_object('Head', 80000)
        low = self.make_low(source, 1500)
        diagonal = addon_module('core.scene').world_diagonal(source)
        entry = self.worker_ok(low, source, ('HEIGHT',), res=1024)['HEIGHT']
        self.assertLess(self.last_report['miss_ratio'], .02)
        cage = self.last_report['cage']
        error = self.height_error(low, source, entry, 1024, cage['ray_distance'])
        self.assertLess(np.percentile(error, 99), 1e-3 * diagonal)
        image, _depth = read_image(entry['file'])
        self.assertAlmostEqual(entry['min'], float(image.min()), places=5)
        self.assertAlmostEqual(entry['max'], float(image.max()), places=5)
        self.assertLess(entry['min'], 0)
        self.assertGreater(entry['max'], 0)

    def test_sign_and_units(self):
        """CONTRACT 13.3 Height: signed distance along the low normal in world units, positive outwards; EXR32 raw."""
        source = assets.to_object('Head', *assets.sphere(6))
        for radius in (.95, 1.08):
            low = self.add_low(source, [((0, 0, 0), (radius,) * 3)], 16)
            entry = self.worker_ok(low, source, ('HEIGHT',), res=256)['HEIGHT']
            self.assertEqual((entry['midlevel'], entry['scale']), (0.0, 1.0))
            texels = Texels(low, LAYER, 256)
            picked = texels.pick()
            height = texels.values(read_image(entry['file'])[0], picked)[:, 0]
            truth = 1 - np.linalg.norm(texels.co[picked], axis=1)
            self.assertLess(np.abs(height - truth).max(), 1e-3 * 2 * math.sqrt(3), f'low of radius {radius}')
            self.assertEqual(np.sign(np.median(height)), np.sign(1 - radius))

    def test_png16_encoding(self):
        """CONTRACT 13.3 Height: PNG16 stores 0.5 + h / (2 S) with S = max |h|, midlevel 0.5, scale 2 S."""
        source = assets.to_object('Head', *assets.sphere(5))
        low = self.add_low(source, [((0, 0, 0), (.95, .97, 1.03))], 12)
        raw = self.worker_ok(low, source, ('HEIGHT',), res=256)['HEIGHT']
        encoded = self.worker_ok(low, source, ('HEIGHT',), res=256, formats={'HEIGHT': 'PNG16'})['HEIGHT']
        self.assertEqual(encoded['midlevel'], .5)
        reach = max(abs(encoded['min']), abs(encoded['max']))
        self.assertAlmostEqual(encoded['scale'], 2 * reach, places=5)
        a, b = read_image(raw['file'])[0][..., 0], read_image(encoded['file'])[0][..., 0]
        self.assertLess(np.abs((b - .5) * encoded['scale'] - a).max(), encoded['scale'] / 65535 * 1.01 + 1e-6)

    def test_two_fingers(self):
        """A6 Verify: the two-finger scene without wrong hits: no ray of one finger reaches the other."""
        parts = [((-.33, 0, .9), (.3, .3, .9)), ((.33, 0, .9), (.3, .3, .9))]
        ball, tris = assets.sphere(5)
        ball = ball * (1 + .01 * np.sin(12 * ball[:, :1]) * np.cos(9 * ball[:, 2:]))
        co = np.concatenate([ball * radii + centre for centre, radii in parts])
        source = assets.to_object('Head', co, np.concatenate([tris, tris + len(ball)]))
        low = self.add_low(source, parts, 14)
        entry = self.worker_ok(low, source, ('HEIGHT',), res=512)['HEIGHT']
        error = self.height_error(low, source, entry, 512, .05)     # the gap is 0.06 wide
        self.assertEqual(int((error > .01).sum()), 0, 'wrong hits (the study counts more than 0.01)')
        self.assertLess(self.last_report['miss_ratio'], .02)

    def test_non_uniform_scale(self):
        """A6 Verify and ARCH 6.4: a non-uniformly scaled, turned and moved source; heights stay in world units.
        Step 1: both objects are baked although they are disabled for rendering."""
        source = assets.sculpt_object('Head', 20000)
        source.matrix_world = Matrix.LocRotScale(Vector((3, -2, 1)), Matrix.Rotation(.7, 3, 'Y'), Vector((2, .6, 1.3)))
        self.ctx.view_layer.update()
        low = self.make_low(source, 1000)
        source.hide_render = low.hide_render = True
        entry = self.worker_ok(low, source, ('HEIGHT',), res=512)['HEIGHT']
        diagonal = addon_module('core.scene').world_diagonal(source)
        error = self.height_error(low, source, entry, 512, self.last_report['cage']['ray_distance'])
        self.assertLess(np.percentile(error, 99), 1e-3 * diagonal)

    def test_parent_of_the_source(self):
        """ARCH 9.4 step 1: the high is used with its world matrix, also when that comes from a parent."""
        parent = bpy.data.objects.new('Rig', None)
        self.ctx.scene.collection.objects.link(parent)
        parent.scale, parent.location = (1.5, .8, 1.2), (0, 5, 0)
        source = assets.to_object('Head', *assets.sphere(5))
        source.parent = parent
        self.ctx.view_layer.update()
        low = self.add_low(source, [((0, 5, 0), (1.45, .77, 1.16))], 14)
        entry = self.worker_ok(low, source, ('HEIGHT',), res=256)['HEIGHT']
        self.assertLess(np.percentile(self.height_error(low, source, entry, 256, .2), 99), 1e-3 * 4.2)

    def test_modifiers(self):
        """ARCH 9.4 step 1 and A6 Verify "low with a modifier": those of the source count, those of the low do not."""
        source = assets.to_object('Head', *assets.sphere(5))
        swell = source.modifiers.new('Swell', 'DISPLACE')
        swell.strength, swell.mid_level = .05, 0
        low = self.add_low(source, [((0, 0, 0), (1, 1, 1))], 14)
        entry = self.worker_ok(low, source, ('HEIGHT',), res=256)['HEIGHT']
        self.assertNotIn('modifiers_ignored', self.codes())
        self.assertLess(np.percentile(self.height_error(low, source, entry, 256, .2), 99), 1e-3 * 3.6)
        mine = low.modifiers.new('Mine', 'DISPLACE')
        mine.strength, mine.mid_level = .3, 0
        entry = self.worker_ok(low, source, ('HEIGHT',), res=256)['HEIGHT']
        self.warned('modifiers_ignored')
        self.assertLess(np.percentile(self.height_error(low, source, entry, 256, .2), 99), 1e-3 * 3.6)

    def test_margin(self):
        """PLAN 3 "margin" and ARCH 9.4 steps 4 and 5: islands are extended by `margin` pixels, and by none at 0."""
        source = assets.to_object('Head', *assets.sphere(5))
        low = self.add_low(source, [((0, 0, 0), (.95,) * 3)], 12)
        mask = Texels(low, LAYER, 512).mask

        def grown(pixels):
            out = np.pad(mask, pixels)
            return np.logical_or.reduce([np.roll(out, (y, x), (0, 1)) for y in range(-pixels, pixels + 1)
                                         for x in range(-pixels, pixels + 1)])[pixels:-pixels, pixels:-pixels]
        near, far = grown(2), grown(6)
        for margin in (0, 8):
            entry = self.worker_ok(low, source, ('HEIGHT',), res=512, margin=margin)['HEIGHT']
            filled = np.abs(read_image(entry['file'])[0][..., 0]) > .01
            self.assertGreater(filled[mask].mean(), .999)
            if margin:
                self.assertGreater(filled[far & ~mask].mean(), .99, 'within 6 of 8 pixels')
            else:
                self.assertLess(filled[~near].mean(), .001)


class NormalTest(BakeCase):

    def decode(self, low, high, image, res):
        """Mean angle in degrees between the smooth high normals and: the map, the map with green flipped, no map."""
        texels = Texels(low, LAYER, res)
        picked = texels.pick()
        co, tris = addon_module('core.mesh_bridge').world_triangles(self.ctx, high)
        height, face = cast(co, tris, texels.co[picked], texels.normal[picked], .2)
        known = face >= 0
        picked, height, face = picked[known], height[known], face[known]
        normals = unit(get(high.data.corner_normals, 'vector', 3).astype(np.float64)).reshape(-1, 3, 3)[face]
        a, b, c = (co[tris[face]].astype(np.float64)[:, i] for i in range(3))
        hit = texels.co[picked] + height[:, None] * texels.normal[picked]
        n = np.cross(b - a, c - a)
        area = np.einsum('ij,ij->i', n, n)
        v = np.einsum('ij,ij->i', np.cross(hit - a, c - a), n) / area
        w = np.einsum('ij,ij->i', np.cross(b - a, hit - a), n) / area
        truth = unit(normals[:, 0] * (1 - v - w)[:, None] + normals[:, 1] * v[:, None] + normals[:, 2] * w[:, None])
        me = low.data
        me.calc_tangents(uvmap=LAYER)
        try:
            tangent = get(me.loops, 'tangent', 3).astype(np.float64)[texels.loops]
            sign = get(me.loops, 'bitangent_sign', 1).astype(np.float64)[texels.loops[:, 0]]
        finally:
            me.free_tangents()
        t = texels.raster.lerp(tangent, texels.tri[picked], texels.bary[picked])
        m = texels.raster.lerp(texels.normals[texels.loops], texels.tri[picked], texels.bary[picked])
        bitangent = sign[texels.tri[picked]] * np.cross(m, t)
        rgb = texels.values(image, picked)[:, :3] * 2 - 1

        def angle(x, y, z):
            found = unit(x[:, None] * t + y[:, None] * bitangent + z[:, None] * m)
            return float(np.degrees(np.arccos(np.clip((found * truth).sum(1), -1, 1))).mean())
        r, g, b = rgb.T
        return angle(r, g, b), angle(r, -g, b), angle(r * 0, g * 0, b * 0 + 1)

    def test_both_conventions(self):
        """A6 Verify "both conventions"; CONTRACT 13.3: OPENGL is green up, DIRECTX has green flipped."""
        source = assets.sculpt_object('Head', 80000)
        low = self.make_low(source, 1500)
        found = {}
        for convention in ('OPENGL', 'DIRECTX'):
            entry = self.worker_ok(low, source, ('NORMAL',), res=1024, convention=convention)['NORMAL']
            self.assertEqual(entry['convention'], convention)
            found[convention], _depth = read_image(entry['file'])
        gl, dx = found['OPENGL'], found['DIRECTX']
        mask = Texels(low, LAYER, 1024).mask
        self.assertLess(np.abs(gl[mask][:, 0] - dx[mask][:, 0]).mean(), 1 / 255)
        self.assertLess(np.abs(gl[mask][:, 2] - dx[mask][:, 2]).mean(), 1 / 255)
        self.assertLess(np.abs(gl[mask][:, 1] - (1 - dx[mask][:, 1])).mean(), 1 / 255)
        right, flipped, without = self.decode(low, source, gl, 1024)
        self.assertLess(right, without / 3, 'the map shows the detail of the source')
        self.assertLess(right, flipped / 3, 'green points up')
        self.assertLess(self.decode(low, source, dx, 1024)[1], without / 3)


class OcclusionTest(BakeCase):

    def test_convex_sphere_is_white(self):
        """A6 Verify: AO of a convex sphere at the origin is 1.0 everywhere (no default cube, CONTRACT 13.1)."""
        source = assets.to_object('Head', *assets.sphere(6))
        low = self.add_low(source, [((0, 0, 0), (.99,) * 3)], 16)
        entry = self.worker_ok(low, source, ('AO',), res=256)['AO']
        texels = Texels(low, LAYER, 256)
        values = texels.values(read_image(entry['file'])[0], np.flatnonzero(texels.inner))[:, 0]
        self.assertGreaterEqual(float(values.mean()), .999)
        self.assertGreaterEqual(float(values.min()), 1 - 1 / 255 - 1e-6)

    def test_sculpt_is_not_constant(self):
        """A6 Verify: AO is not constant on `sculpt`; it stays inside 0 to 1."""
        source = assets.sculpt_object('Head', 80000)
        low = self.make_low(source, 1000)
        entry = self.worker_ok(low, source, ('AO',), res=256)['AO']
        texels = Texels(low, LAYER, 256)
        values = texels.values(read_image(entry['file'])[0], np.flatnonzero(texels.inner))[:, 0]
        self.assertGreater(float(values.std()), .01)
        self.assertGreater(float(np.ptp(values)), .1)
        self.assertGreater(float(values.mean()), .3, 'a head is mostly open')


class ColourTest(BakeCase):
    RES = 256

    def pair(self):
        source = assets.to_object('Head', *assets.sphere(6))
        return source, self.add_low(source, [((0, 0, 0), (.98,) * 3)], 14)

    def baked(self, low, source):
        """sRGB values of the texels inside the islands, and those texels."""
        entry = self.worker_ok(low, source, ('COLOR',), res=self.RES)['COLOR']
        self.assertEqual(entry['colorspace'], 'sRGB')
        texels = Texels(low, LAYER, self.RES)
        picked = np.flatnonzero(texels.inner)
        return texels.values(read_image(entry['file'])[0], picked)[:, :3], texels.co[picked]

    def test_flat_colour(self):
        """A6 Verify and ARCH 9.4 step 7: within 1/255 for a flat base colour at metallic 0 and 1, as sRGB."""
        source, low = self.pair()
        expected = srgb((.8, .4, .2))
        for metallic in (0.0, 1.0):
            source.data.materials.clear()
            self.add_material(source, metallic=metallic)
            values, _co = self.baked(low, source)
            self.assertLessEqual(float(np.abs(values - expected).max()), 1 / 255 + 1e-6, f'metallic {metallic}')
            self.assertNotIn('color_approximate', self.codes())

    def check_attribute(self, source, low):
        values, co = self.baked(low, source)
        expected = srgb(.5 + .4 * unit(co))
        # AMBIGUOUS: "within 1/255" for a colour that varies inside a texel. Used here: the mean error.
        self.assertLessEqual(float(np.abs(values - expected).mean()), 1 / 255)
        self.assertNotIn('color_approximate', self.codes())
        self.assertNotIn('no_color_source', self.codes())

    def test_colour_attribute(self):
        """A6 Verify and ARCH 9.4 step 7: a known colour attribute within 1/255, without and with a material."""
        source, low = self.pair()
        co = get(source.data.vertices, 'co', 3)
        rgba = np.ones((len(co), 4), np.float32)
        rgba[:, :3] = .5 + .4 * co
        source.data.color_attributes.new('Col', 'FLOAT_COLOR', 'POINT').data.foreach_set('color', rgba.ravel())
        self.check_attribute(source, low)
        self.add_material(source, attribute='Col')
        self.check_attribute(source, low)

    def test_empty_slot(self):
        """ARCH 9.4 step 7: an empty material slot counts as grey 0.8."""
        source, low = self.pair()
        self.add_material(source)
        source.data.materials.append(None)
        z = get(source.data.polygons, 'center', 3)[:, 2]
        source.data.polygons.foreach_set('material_index', (z < 0).astype(np.int32))
        source.data.update()
        values, co = self.baked(low, source)
        for part, expected in ((co[:, 2] > .1, (.8, .4, .2)), (co[:, 2] < -.1, (.8, .8, .8))):
            self.assertLessEqual(float(np.abs(values[part] - srgb(expected)).max()), 1 / 255 + 1e-6, expected)

    def test_mixed_shader(self):
        """ARCH 9.4 step 7 and A6 Verify: a mixed shader is baked with the warning `color_approximate`."""
        source, low = self.pair()
        self.add_material(source, mixed=True)
        values, _co = self.baked(low, source)
        self.warned('color_approximate')
        self.assertGreater(float(values.mean()), .1, 'not black')

    def test_no_colour_source(self):
        """CONTRACT 13.3: `no_color_source` when the source has neither material nor colour attribute."""
        # AMBIGUOUS: whether the map itself counts as good or as failed is not said, so only the warning is checked.
        source, low = self.pair()
        job = self.run_worker(low, source, ('NORMAL', 'COLOR'), res=64)
        self.assertEqual(job.state, 'DONE', job.error)
        self.assertIn('no_color_source', [w['code'] for w in job.report['warnings']])

    def test_source_file_is_not_changed(self):
        """ARCH 9.4 step 7 "In the child only" and PLAN 6: the user's material keeps its nodes."""
        source, low = self.pair()
        self.add_material(source)
        with self.assert_source_untouched(source):
            self.worker_ok(low, source, ('COLOR',), res=64)


# -- operator and real worker together -------------------------------------------------------------------------------

class FullBakeTest(BakeCase):
    """One blocking bake of all four maps at 1024. It is saved, and every test opens that file."""
    _folder = ''
    _problem: str | None = None
    _images: dict = {}                         # what was loaded right after the bake

    @classmethod
    def tearDownClass(cls):
        if cls._folder:
            shutil.rmtree(cls._folder, ignore_errors=True)
        cls._folder, cls._problem = '', None

    def baked(self):
        """(source, low) of the finished bake."""
        cls = FullBakeTest
        if not cls._folder:
            cls._folder = tempfile.mkdtemp(prefix='retopro-bake-spec-')
            cls._problem = 'the bake did not come to an end'
            try:
                self._make(os.path.join(cls._folder, 'scene.blend'))
                cls._problem = ''
            except AssertionError as ex:
                cls._problem = str(ex) or 'the bake failed'
        if cls._problem:
            self.fail(cls._problem)
        bpy.ops.wm.open_mainfile(filepath=os.path.join(cls._folder, 'scene.blend'))
        return bpy.data.objects['Head'], bpy.data.objects['Head_retopo']

    def _make(self, path: str) -> None:
        source = assets.sculpt_object('Head', 80000)
        source.matrix_world = Matrix.LocRotScale(Vector((1, 2, 3)), Matrix.Rotation(.5, 3, 'Z'), Vector((1.2, 1, .9)))
        self.make_low(source, 1500)
        self.choose(*KINDS)
        self.props.resolution = '1024'
        bpy.ops.wm.save_as_mainfile(filepath=path)
        with self.assert_source_untouched(bpy.data.objects['Head']), self.assert_preferences_untouched():
            self.bake_ok()
        for kind, entry in self.manifest(bpy.data.objects['Head_retopo'])['maps'].items():
            image = bpy.data.images.get(entry.get('image', ''))
            FullBakeTest._images[kind] = image and (image.colorspace_settings.name, tuple(image.size), os.path.basename(
                image.filepath))
        bpy.ops.wm.save_mainfile()

    def image(self, kind: str) -> np.ndarray:
        return read_image(self.api.map_info(self.ctx, kind)['file'])[0]

    def test_four_maps_exist(self):
        """PLAN 6: non-empty normal, height, AO and colour maps. A6 Done. ARCH 12.5 step 6: size, depth, not constant.
        The default folder //retopro_maps/ is beside the .blend, and the manifest survives saving."""
        self.baked()
        folder = os.path.join(FullBakeTest._folder, 'retopro_maps')
        self.assertEqual(sorted(os.listdir(folder)), sorted([*FILES.values(), 'Head_retopo_bake.json']))
        depths = {'NORMAL': 'uint16', 'HEIGHT': 'float', 'AO': 'uint8', 'COLOR': 'uint8'}
        self.assertEqual(self.api.missing_files(self.ctx), [])
        for kind in KINDS:
            info = self.api.map_info(self.ctx, kind)
            self.assertTrue(os.path.samefile(info['file'], os.path.join(folder, FILES[kind])))
            image, depth = read_image(info['file'])
            self.assertEqual((kind, depth, image.shape[:2]), (kind, depths[kind], (1024, 1024)))
            self.assertGreater(float(image[..., 0].std()), 1e-3, f'{kind} is constant')

    def test_step_is_complete(self):
        """ARCH 7.2 and 9.5: Next is unlocked and nothing is out of date, also after loading the file again."""
        self.baked()
        self.refresh_source_key()
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertEqual(self.step.stale(self.ctx), '')
        self.assertEqual(self.manifest(bpy.data.objects['Head_retopo'])['failed'], [])

    def test_height(self):
        """A6 Verify and Done: height below 1e-3 of the diagonal, from the operator, with a non-uniform scale."""
        source, low = self.baked()
        info = self.api.map_info(self.ctx, 'HEIGHT')
        error = self.height_error(low, source, info, 1024, info['cage']['ray_distance'])
        self.assertLess(np.percentile(error, 99), 1e-3 * addon_module('core.scene').world_diagonal(source))

    def test_colour(self):
        """ARCH 12.5 step 6: within 2/255 of the formula of `Col` on average."""
        source, low = self.baked()
        texels = Texels(low, LAYER, 1024)
        picked = texels.pick()
        height = texels.values(self.image('HEIGHT'), picked)[:, :1]
        hit = texels.co[picked] + height * texels.normal[picked]
        inverse = np.array(source.matrix_world.inverted(), np.float64)
        expected = srgb(assets.sculpt_color(hit @ inverse[:3, :3].T + inverse[:3, 3]))
        found = texels.values(self.image('COLOR'), picked)[:, :3]
        self.assertLessEqual(float(np.abs(found - expected).mean()), 2 / 255)

    def test_images_are_loaded(self):
        """ARCH 9.4 last paragraph: right after the bake the images are in the file, with the reported colour space."""
        self.baked()
        self.assertEqual(FullBakeTest._images, {
            kind: ('sRGB' if kind == 'COLOR' else 'Non-Color', (1024, 1024), FILES[kind]) for kind in KINDS})


class RealModalTest(BakeCase):

    def test_all_maps(self):
        """A6 Done: all four maps from the operator in modal form. PLAN 3 "Progress per map": progress moves on."""
        source, low = self.scene(400)
        self.add_material(source)
        self.choose(*KINDS)
        progress, messages = [], []

        def watch(_op):
            active = self.runtime.active
            if active is None:
                return None
            progress.append(active.job.progress)
            messages.append(active.job.message)
            return False if active.job.state == 'RUNNING' else None
        self.assertEqual(self.bake_modal([watch], timeout=300), {'FINISHED'}, self.reports)
        self.assertEqual(sorted(self.manifest(low)['maps']), sorted(KINDS))
        self.assertEqual(self.out_files(), sorted([*FILES.values(), 'Head_retopo_bake.json']))
        self.assertEqual(progress, sorted(progress))
        self.assertGreaterEqual(len(set(progress)), 4, 'progress for each of the four maps')
        self.assertGreaterEqual(len(set(messages)), 4, 'a message for each of the four maps')

    def test_cancel(self):
        """A6 Verify: cancelling the real worker leaves the output folder empty and no job directory."""
        _source, low = self.scene()
        self.props.resolution = '2048'
        self.choose('NORMAL', 'HEIGHT', 'AO')
        self.assertEqual(self.bake_modal([self.working, 'ESC']), {'CANCELLED'})
        self.assertEqual((self.out_files(), low.retopro.bake_json, self.job_dirs()), ([], '', []))
        self.assertEqual(self.step.blocker(self.ctx), NEEDS_BAKE)
