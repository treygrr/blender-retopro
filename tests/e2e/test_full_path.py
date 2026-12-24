# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end (ARCHITECTURE section 12.5): the wizard from Source to Done, headless, with the real installed engines.

Driven through the operators and `retopro.step_next`, as a user would click through it. Generate and Bake go through
`invoke` and `modal` with timer events, which is the nearest thing to a window that background Blender has.

Both guides cores ship (PLAN section 1): `FullPath` runs with Surface Type Organic on the test sculpt, `HardSurfacePath`
is a shorter walk with the Hard Surface preset on a part with sharp edges. Results are measured on the mesh, the UV
map and the image files themselves; a report is believed only where the mesh agrees with it.

Each path prints one line `E2E <name>: {...}` with what it measured.
"""
from __future__ import annotations

import json
import os
import sys
import time

import bpy
import numpy as np

import assets
import e2e_measure as e2e
from harness import RetoProTest, addon_module, engine_binary, screen_text

STALE_GUIDES = "Guides changed since this result. Regenerate to use them"
MAP_FILES = {'NORMAL': 'normal.png', 'HEIGHT': 'height.exr', 'AO': 'ao.png', 'COLOR': 'color.png'}


class Outside:
    """The places where a wizard run must leave no file: the addon's own folder, the tests, the folder Blender was
    started in and the home folder. Job folders, the Blender profile of the run and the test's own folder are not
    among them; `RetoProTest` checks the job folders."""

    def __init__(self) -> None:
        self.before = self.look()

    @staticmethod
    def look() -> set[str]:
        found = set()
        for folder, deep in ((assets.addon_dir(), True), (os.path.join(assets.TESTS, 'e2e'), True),
                             (assets.TESTS, False), (assets.ROOT, False), (os.getcwd(), False),
                             (os.path.expanduser('~'), False)):
            if not deep:
                # Hidden entries of these folders belong to the system and to other programs (.DS_Store, shell history).
                found.update(os.path.join(folder, name) for name in os.listdir(folder) if not name.startswith('.'))
                continue
            for base, folders, files in os.walk(folder):
                # Python's caches, and the engines, which their own agents may install while a test runs.
                folders[:] = [f for f in folders if f not in ('__pycache__', 'bin')]
                found.update(os.path.join(base, name) for name in files)
        return found

    def new(self) -> list[str]:
        return sorted(self.look() - self.before)


class PathTest(RetoProTest):
    """What both walks need."""

    def setUp(self) -> None:
        super().setUp()
        self.source_api = addon_module('source.api')
        self.guides_api = addon_module('guides.api')
        self.generate_api = addon_module('generate.api')
        self.uv_api = addon_module('uv.api')
        self.bake_api = addon_module('bake.api')
        self.scene = addon_module('core.scene')
        self.steps = addon_module('core.steps')
        self.client = addon_module('core.engine_client')
        self.constants = addon_module('core.constants')
        self.numbers: dict = {}
        self.clock = time.monotonic()
        self.commands: list = []
        self._record_commands()

    def _record_commands(self) -> None:
        """Keep the command line of every job that is started. The jobs run as they are."""
        job_operator = addon_module('core.job_operator')
        real = job_operator.Job
        commands = self.commands

        class Recorded(real):
            def __init__(self, spec):
                commands.append([str(a) for a in spec.argv])
                super().__init__(spec)
        job_operator.Job = Recorded
        self.addCleanup(setattr, job_operator, 'Job', real)

    # -- the wizard --

    def lap(self, name: str) -> None:
        now = time.monotonic()
        self.numbers.setdefault('seconds', {})[name] = round(now - self.clock, 1)
        self.clock = now

    def screen(self) -> str:
        """Draw the panel with the checking layout and return all its text."""
        self.drawn = self.draw_wizard()
        return screen_text(self.drawn)

    def at(self, step: str) -> str:
        """The wizard shows this step, without an error message. Returns the text of the screen."""
        self.assertEqual(self.settings.wizard.step, step)
        self.assertNotEqual(self.runtime.message[0], 'ERROR', self.runtime.message[1])
        text = self.screen()
        self.assertNotIn('Internal error', text)
        return text

    def assert_locked(self, reason: str) -> None:
        """Next cannot be used, the screen says why, and no later step can be jumped to."""
        step = self.settings.wizard.step
        self.assertFalse(bpy.ops.retopro.step_next.poll(), f'Next is open on {step}')
        self.assertIn(reason, self.screen())
        ids = self.constants.STEP_IDS
        for later in ids[ids.index(step) + 1:]:
            self.assertFalse(self.steps.reachable(self.ctx, later), f'{later} can be reached from {step}')
            self.assertEqual(bpy.ops.retopro.step_goto(step=later), {'CANCELLED'})
            self.assertEqual(self.settings.wizard.step, step)

    def next(self, expected: str) -> str:
        """Click Next, which must be open, and land on `expected`."""
        self.assertTrue(bpy.ops.retopro.step_next.poll(), f'Next is locked on {self.settings.wizard.step}')
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        return self.at(expected)

    def codes(self, report: dict) -> set[str]:
        return {w['code'] for w in report.get('warnings') or ()}

    def pick(self, source, preset: str) -> None:
        """Screen 1: Use Selected, Check Mesh, preset."""
        self.at('SOURCE')
        self.assert_locked("Pick a high-res mesh")
        e2e.select_only(source)
        self.assertEqual(bpy.ops.retopro.source_use_selected(), {'FINISHED'})
        self.assertEqual(self.source_api.get_source(self.ctx), source)
        self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        health = self.source_api.health(self.ctx)
        self.assertTrue(health['ok'], health)
        self.assertEqual(health['triangles'], len(source.data.polygons))
        self.assertIn("No problems found", self.screen())
        self.settings.source.preset = preset

    def generate(self, core: str, target: int) -> tuple:
        """Screen 3: Generate in its modal form. Returns the low-res, its report and what was counted on the mesh."""
        props = self.settings.generate
        self.assertEqual((props.engine, self.generate_api.core_of(props)), ('NATIVE', core))
        self.assertEqual(self.client.engine_status(core)[0], 'OK')
        props.target_quads = target
        self.assert_locked("Generate a retopology first")
        started = len(self.commands)
        self.assertEqual(self.run_modal('retopro.generate', timeout=900), {'FINISHED'}, self.reports)
        self.lap('generate')
        self.assertNotEqual(self.runtime.message[0], 'ERROR', self.runtime.message[1])

        # The engine of this Surface Type ran, once, and no other program.
        self.assertEqual(len(self.commands), started + 1)
        program = self.commands[-1][0]
        self.assertTrue(os.path.samefile(program, engine_binary(core)), program)
        self.assertEqual(os.path.basename(program) == self.client.engine_file('hard'), core == 'hard')

        low = self.scene.find_low(self.ctx)
        self.assertIsNotNone(low)
        report = self.generate_api.report(self.ctx)
        self.assertEqual((report['tool'], report['status'], report.get('core'), report['addon'].get('core')),
                         ('retopro-engine', 'ok', core, core))
        self.assertFalse(low.retopro.is_partial)
        text = self.at('GENERATE')
        label = self.constants.CORE_LABELS[core]
        self.assertIn(f"Made by the {label} engine", text)

        # The report against the mesh that is in the scene.
        counted = e2e.topology(low.data)
        output = report['output']
        for name in ('vertices', 'faces', 'quads', 'tris', 'boundary_edges', 'nonmanifold_edges'):
            self.assertEqual(output[name], counted[name], f'the report is wrong about {name}')
        self.assertEqual((counted['larger'], counted['loose_edges']), (0, 0))
        self.assertIn(f"{counted['quads']:,} quads", text, 'the statistics are not on the screen')
        self.assertIn("pole", text)
        # No silent loss of surface: what is missing is said on the screen.
        codes = self.codes(report)
        self.assertEqual('new_openings' in codes, "that the source does not have" in text)
        self.assertEqual(self.runtime.stale_in(self.ctx.scene), {}, 'a fresh result is marked out of date')
        self.steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale_in(self.ctx.scene), {})
        fit = report.get('fit') or {}
        self.numbers.update(
            target=target, faces=counted['faces'], quads=counted['quads'], tris=counted['tris'],
            count_error=round(counted['faces'] / target - 1, 4), solves=len(fit.get('solves') or ()),
            coverage=report['coverage']['ratio'], poles=output.get('irregular_vertices'),
            boundary_edges=counted['boundary_edges'], nonmanifold_edges=counted['nonmanifold_edges'],
            warnings=sorted(codes), engine_seconds=report.get('seconds'))
        return low, report, counted

    def unwrap(self, low) -> dict:
        """Screen 4: locked without UVs, then Auto Unwrap. Returns the map as measured now."""
        self.assert_locked("The retopo mesh needs UVs")
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.lap('unwrap')
        layer = self.uv_api.uv_layer(self.ctx)
        self.assertEqual((layer, low.retopro.uv_origin), (self.constants.UV_LAYER_NAME, 'AUTO'))
        self.assertEqual(self.ctx.mode, 'OBJECT')
        stored, measured = self.uv_api.report(self.ctx), self.uv_api.validate(low, layer)
        for name in ('islands', 'flipped', 'collapsed', 'out_of_bounds'):
            self.assertEqual(stored[name], measured[name], f'the stored UV report is wrong about {name}')
        self.assertEqual((measured['flipped'], measured['overlap_ratio']), (0, 0.0), measured)
        self.assertEqual((measured['collapsed'], measured['out_of_bounds']), (0, 0), measured)
        self.assertTrue(measured['ok'])
        # The same on the map itself, without the addon's validator.
        own = e2e.uv_faults(low.data, layer)
        self.assertEqual((own['flipped'], own['zero_area'], own['outside']), (0, 0, 0), own)
        self.assertEqual(own['overlapping_texels'], 0, own)
        self.assertGreater(own['used_share'], .3, 'the map hardly uses its square')
        self.assertTrue(bpy.ops.retopro.step_next.poll(), 'UVs must unlock Next')
        self.numbers['uv'] = {
            'islands': measured['islands'], 'flipped': measured['flipped'], 'overlap_ratio': measured['overlap_ratio'],
            'collapsed': measured['collapsed'], 'out_of_bounds': measured['out_of_bounds'],
            'stretch': round(measured['stretch'], 4), 'repairs': stored.get('repairs') or 0,
            'projected_islands': stored.get('projected_islands') or 0, 'missed_strokes': stored.get('missed_strokes'),
            'own_count': own}
        return measured

    def tell(self, name: str) -> None:
        self.numbers['seconds']['total'] = round(sum(self.numbers['seconds'].values()), 1)
        numbers = json.dumps(self.numbers, sort_keys=True, default=lambda o: o.item() if hasattr(o, 'item') else str(o))
        print(f'\nE2E {name}: {numbers}')
        sys.stdout.flush()


class FullPath(PathTest):
    """The six screens with Surface Type Organic."""

    def test_full_path(self):
        self.use_real_engine('organic')
        outside = Outside()
        temp_before = set(os.listdir(bpy.app.tempdir))
        project = self.tmp('project')
        os.makedirs(project)
        blend = os.path.join(project, 'sculpt.blend')

        # 1. The sculpt with its colours, turned and scaled unevenly, in a saved file.
        source = e2e.sculpt_source()
        self.assertGreaterEqual(len(source.data.polygons), e2e.SCULPT_TRIANGLES)
        self.assertEqual(bpy.ops.wm.save_as_mainfile(filepath=blend), {'FINISHED'})
        self.lap('model')
        self.numbers['source_triangles'] = len(source.data.polygons)
        with self.assert_preferences_untouched(), self.assert_source_untouched(source):
            self.walk(blend)
        self.lap('unchanged')

        # 8. Nothing outside the folder of the file, Blender's temporary folder and the profile.
        maps = os.path.join(project, 'retopro_maps')
        self.assertLessEqual(set(os.listdir(project)), {'sculpt.blend', 'sculpt.blend1', 'retopro_maps'})
        self.assertEqual(sorted(os.listdir(maps)), sorted(
            ['Sculpt_retopo_bake.json'] + [f'Sculpt_retopo_{name}' for name in MAP_FILES.values()]))
        self.assertEqual(outside.new(), [], 'files were written where the wizard has no business')
        self.assertEqual(self.job_dirs(), [])
        self.assertEqual(sorted(set(os.listdir(bpy.app.tempdir)) - temp_before), [])
        for kind in ('CONFIG', 'SCRIPTS', 'EXTENSIONS'):        # the run itself is in a profile of its own
            self.assertNotIn(os.path.join('Application Support', 'Blender'), bpy.utils.user_resource(kind) or '')
        self.assertIsNone(self.runtime.active)
        self.tell('organic')

    def walk(self, blend: str) -> None:
        ctx = self.ctx
        source = bpy.data.objects['Sculpt']
        matrix = source.matrix_world.copy()
        diagonal = self.scene.world_diagonal(source)

        # 2. Use Selected, Check, ORGANIC, Next.
        self.pick(source, 'ORGANIC')
        props = self.settings.generate
        self.assertEqual((props.surface_type, round(props.adaptivity, 4), round(props.anisotropy, 4),
                          round(float(np.degrees(props.sharp_angle)), 3)), ('ORGANIC', .7, .2, 90.0))
        self.lap('source')
        self.next('GUIDES')

        # 3. The artist's strokes, with all four markers. They survive saving and loading.
        ids = e2e.add_sculpt_strokes(self.guides_api, ctx, matrix)
        counts = {'FLOW': 1, 'LOOP': 3, 'DENSITY': 1, 'SEAM': 1}
        self.assertEqual(sorted(ids.values()), sorted(k for k, n in counts.items() for _ in range(n)))
        self.assertEqual(self.guides_api.counts(ctx), counts)
        key = self.guides_api.fingerprint(ctx, self.constants.KINDS)
        self.assertEqual(bpy.ops.wm.save_mainfile(), {'FINISHED'})
        self.assertEqual(bpy.ops.wm.open_mainfile(filepath=blend), {'FINISHED'})
        ctx = self.ctx
        source = bpy.data.objects['Sculpt']
        self.assertEqual(self.source_api.get_source(ctx), source)
        self.assertEqual(self.settings.source.preset, 'ORGANIC')
        self.assertEqual(self.guides_api.counts(ctx), counts)
        self.assertEqual(self.guides_api.stroke_ids(ctx), set(ids))
        self.assertEqual(self.guides_api.fingerprint(ctx, self.constants.KINDS), key)
        self.assertFalse(self.guides_api.is_drawing(ctx))
        text = self.at('GUIDES')
        for kind, count in counts.items():
            self.assertIn(f"{self.constants.KIND_LABELS[kind]}: {count}", text)
        self.lap('guides')
        self.next('GENERATE')

        # 4. Generate 5000 with symmetry.
        self.settings.generate.symmetry_x = True
        low, report, counted = self.generate('organic', 5000)
        codes = self.codes(report)
        self.assertTrue(report['symmetry']['applied'], report['symmetry'])
        self.assertNotIn('symmetry_failed', codes)
        self.assertLessEqual(abs(counted['faces'] / 5000 - 1), .15)
        self.assertGreaterEqual(report['coverage']['ratio'], .97)
        self.assertNotIn('low_coverage', codes)
        # The two halves are mirror images in the space of the source, whatever its transform is.
        local = e2e.apply(source.matrix_world.inverted(), e2e.world_co(low))
        self.assertEqual(e2e.unmirrored(local, 1e-4 * np.ptp(local, axis=0).max()), 0)
        self.assertEqual(self.commands[-1][self.commands[-1].index('--target-quads') + 1], '5000')
        self.assertIn('--symmetry-plane', self.commands[-1])
        worst = self.generate_api.worst_strokes(report)
        status = {i: worst[i]['status'] for i in ids if ids[i] != 'SEAM'}
        self.assertEqual(set(status), set(worst), 'every stroke for the engine has an entry, the seam has none')
        rings = [status[i] for i in ids if ids[i] == 'LOOP']
        flow = [status[i] for i in ids if ids[i] == 'FLOW']
        self.numbers['strokes'] = {
            f"{ids[i].lower()} {i}": ' '.join(filter(None, (
                worst[i]['status'], worst[i].get('reason') or '',
                *(f"{k}={worst[i][k]:.3g}" for k in ('loop_coverage', 'flow_error_deg', 'size_achieved')
                  if worst[i].get(k) is not None)))) for i in sorted(status)}
        self.numbers['records'] = [f"{e['id']}:{e['type']}{'*' if e.get('mirrored') else ''}:{e['status']}"
                                   + (f"({e['reason']})" if e.get('reason') else '') for e in report['strokes']]
        self.assertGreaterEqual(rings.count('followed'), 2, self.numbers['strokes'])
        self.assertIn(flow[0], ('followed', 'partly'), self.numbers['strokes'])
        self.next('UV')

        # 5. Next is locked before UVs. Unwrap: nothing flipped, nothing overlapping, a seam along the seam stroke.
        self.unwrap(low)
        seam = next(points for kind, _closed, points, _m in e2e.sculpt_strokes_world(matrix) if kind == 'SEAM')
        share, edges, edge = e2e.seam_share(low, seam)
        # For comparison, a line that asks for no cut: the flow line. Printed, not judged.
        line = next(points for kind, _closed, points, _m in e2e.sculpt_strokes_world(matrix) if kind == 'FLOW')
        self.numbers['uv'].update(seam_share=round(share, 4), seam_edges=edges,
                                  share_along_flow_line=round(e2e.seam_share(low, line)[0], 4))
        self.assertGreaterEqual(share, .8, 'the seam stroke was not cut')
        self.assertEqual(self.numbers['uv']['missed_strokes'], 0)
        self.next('BAKE')

        # 6. All four maps at 1024.
        self.assert_locked("Bake at least one map")
        bake = self.settings.bake
        bake.use_normal = bake.use_height = bake.use_ao = bake.use_color = True
        bake.resolution = '1024'
        self.assertEqual(bake.output_dir, '//retopro_maps/')
        self.assertEqual(self.run_modal('retopro.bake', timeout=1800), {'FINISHED'}, self.reports)
        self.lap('bake')
        self.assertEqual(self.runtime.message[0], 'INFO', self.runtime.message[1])
        manifest = self.bake_api.last_bake(ctx)
        self.assertEqual((list(manifest['maps']), manifest['failed']), (list(MAP_FILES), []))
        warnings = {w['code'] for w in manifest['warnings']}
        self.assertEqual(warnings & {'high_miss', 'flipped_uvs', 'overlapping_uvs', 'no_color_source',
                                     'color_approximate', 'map_failed', 'unsaved_images'}, set())
        folder = os.path.join(os.path.dirname(blend), 'retopro_maps')
        samples = e2e.Samples(low, source, manifest['maps']['COLOR']['cage'], manifest['uv_layer'])
        self.assertGreater(samples.ok.mean(), .98)
        images, stats = {}, {}
        for kind, (depth, channels) in e2e.MAPS.items():
            info = self.bake_api.map_info(ctx, kind)
            self.assertTrue(os.path.samefile(info['file'], os.path.join(folder, f'Sculpt_retopo_{MAP_FILES[kind]}')))
            image, found = e2e.read_image(info['file'])
            self.assertEqual((found, image.shape), (depth, (1024, 1024, channels)), kind)
            self.assertEqual((info['width'], info['height'], info['resolution']), (1024, 1024, 1024))
            self.assertLess(info['miss_ratio'], .02, kind)
            on_surface = samples.values(image)[samples.ok]
            self.assertTrue(np.isfinite(image).all(), kind)
            self.assertGreater(float(np.ptp(image)), 0, f'{kind} is one flat colour')
            self.assertGreater(float(on_surface.std(0).max()), 1e-4, f'{kind} is constant on the surface')
            images[kind] = image
            stats[kind] = {'min': round(float(on_surface.min()), 5), 'max': round(float(on_surface.max()), 5),
                           'mean': round(float(on_surface.mean()), 5), 'std': round(float(on_surface.std()), 5),
                           'miss_ratio': info['miss_ratio']}
        color = samples.color_error(images['COLOR'], assets.sculpt_color)
        height = samples.height_error(images['HEIGHT']) / diagonal
        stats['COLOR']['error_255_mean'] = round(float(color.mean()), 3)
        stats['HEIGHT']['error_per_diagonal_mean'] = float(f'{height.mean():.2e}')
        self.numbers['maps'] = stats
        self.numbers['bake_warnings'] = sorted(warnings)
        self.numbers['ray_hits'] = round(float(samples.ok.mean()), 4)
        self.assertLess(color.mean(), 2.0, 'the colour map is not the colour of the sculpt')
        self.assertLess(height.mean(), 1e-3, 'the height map is not the distance to the sculpt')
        self.assertGreater(images['NORMAL'][..., 2].mean(), .8, 'a tangent-space normal map is mostly blue')
        self.lap('maps checked')
        self.next('DONE')

        # 7. The preview in all three modes.
        self.assertFalse(bpy.ops.retopro.step_next.poll(), 'Done is the last step')
        modifier_name = self.constants.PREVIEW_MODIFIER_NAME
        for mode in ('NORMAL', 'DISPLACEMENT', 'PLAIN'):
            self.assertEqual(bpy.ops.retopro.result_preview(mode=mode), {'FINISHED'})
            self.assertEqual(self.settings.result.preview_mode, mode)
            materials = [s.material for s in low.material_slots
                         if s.material and s.material.get(self.constants.KEY_PREVIEW)]
            self.assertEqual(len(materials), 1, mode)
            tree = materials[0].node_tree
            principled = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
            output = tree.get_output_node('ALL')
            self.assertEqual(principled.inputs['Normal'].is_linked, mode == 'NORMAL', mode)
            self.assertEqual(output.inputs['Displacement'].is_linked, mode == 'DISPLACEMENT', mode)
            self.assertTrue(principled.inputs['Base Color'].is_linked, mode)
            modifier = low.modifiers.get(modifier_name)
            self.assertEqual(modifier is not None, mode == 'DISPLACEMENT', mode)
            if modifier is not None:
                self.assertEqual((modifier.subdivision_type, modifier.levels), ('SIMPLE', 4))
            used = {n.image.name for n in tree.nodes if n.type == 'TEX_IMAGE' and n.image is not None}
            self.assertEqual(used, {manifest['maps'][kind]['image'] for kind in MAP_FILES}, mode)
            self.at('DONE')
        self.lap('preview')

        # Back to Guides, one more stroke, Next: the result of Generate is out of date.
        self.assertEqual(bpy.ops.retopro.step_goto(step='GUIDES'), {'FINISHED'})
        self.at('GUIDES')
        self.assertIsNone(low.modifiers.get(modifier_name), 'the subdivision of the preview outlived the Done step')
        flow = next(points for kind, _closed, points, _m in e2e.sculpt_strokes_world(matrix) if kind == 'FLOW')
        mirrored = e2e.apply(matrix, e2e.apply(matrix.inverted(), flow) * (-1, 1, 1))    # the same line, other side
        self.guides_api.add_stroke(ctx, 'FLOW', mirrored)
        text = self.next('GENERATE')
        self.assertEqual(self.runtime.stale_in(ctx.scene).get('GENERATE'), STALE_GUIDES)
        self.assertIn(STALE_GUIDES, text)
        marked = {d.props['step']: d.args.get('icon') for d in self.drawn if d.what == 'retopro.step_goto'}
        self.assertEqual(marked['GENERATE'], 'ERROR', 'the step indicator does not mark Generate')
        self.assertEqual(self.scene.find_low(ctx), low)
        self.assertEqual(self.guides_api.counts(ctx)['FLOW'], 2)

        # Start Over keeps the retopo and the guides, and the source can be seen again.
        guides = self.scene.find_guides(ctx)
        self.assertEqual(bpy.ops.retopro.start_over(), {'FINISHED'})
        self.assertEqual((self.settings.wizard.step, self.settings.wizard.furthest), ('SOURCE', 0))
        self.assertIsNone(self.settings.source.object)
        for obj in (source, low, guides):
            self.assertTrue(self.scene.alive(ctx, obj), obj.name)
        self.assertTrue(source.visible_get(), 'the source is still hidden')
        self.assertTrue(low.visible_get())
        self.assertEqual(self.scene.find_low(ctx, source), low)
        self.assertEqual(self.scene.find_guides(ctx, source), guides)
        self.assertEqual(addon_module('guides.gpencil').count_strokes(guides), {**counts, 'FLOW': 2})
        self.assertEqual(len(low.data.polygons), counted['faces'])
        self.at('SOURCE')
        self.lap('back and start over')


class HardSurfacePath(PathTest):
    """Source, the Hard Surface preset, Generate and Unwrap on a part with sharp edges."""
    TARGET = 5000

    def test_hard_surface_path(self):
        self.use_real_engine('hard')
        source, scene = e2e.hard_source()
        self.numbers['source_triangles'] = len(source.data.polygons)
        self.lap('model')
        with self.assert_preferences_untouched(), self.assert_source_untouched(source):
            self.pick(source, 'HARD_SURFACE')
            props = self.settings.generate
            self.assertEqual((props.surface_type, round(props.adaptivity, 4), round(props.anisotropy, 4),
                              round(float(np.degrees(props.sharp_angle)), 3)), ('HARD_SURFACE', .2, .0, 60.0))
            self.lap('source')
            self.next('GUIDES')                         # no strokes: the step may be skipped
            self.next('GENERATE')

            low, report, counted = self.generate('hard', self.TARGET)
            codes = self.codes(report)
            self.assertLessEqual(abs(counted['faces'] / self.TARGET - 1), .15)
            self.assertGreaterEqual(report['coverage']['ratio'], .97)
            self.assertEqual(codes & {'low_coverage', 'new_openings', 'nonmanifold_output'}, set())
            self.assertEqual((counted['boundary_edges'], counted['nonmanifold_edges']), (0, 0), 'the part is closed')
            self.assertEqual(self.commands[-1][self.commands[-1].index('--sharp-angle') + 1], '60.0')

            # The sharp edges of the part, by the measure of tests/stress/hard_surface.py and its thresholds.
            row = e2e.sharp_edges(scene, source, low, self.TARGET)
            self.numbers['sharp'] = {
                'coverage': round(row['coverage'], 4), 'coverage_locked': round(row['coverage_locked'], 4),
                'dist_median': round(row['dist_median'], 4), 'dist_p95': round(row['dist_p95'], 4),
                'gaps': row['gaps'], 'angle_mean': round(row['angle_mean'], 2),
                'area_ratio': round(row['area_ratio'], 4), 'offset_p95': row['offset_p95'], 'poles': row['poles'],
                'poles_min': row['poles_min'], 'misses': row['misses'],
                'worst_feature': min((round(f['coverage'], 3), f['name']) for f in row['features'])}
            self.lap('sharp edges')
            self.assertGreaterEqual(row['coverage'], .95, 'sharp edges of the part have no edge of the result on them')
            self.assertLessEqual(row['dist_median'], .08)
            self.assertLessEqual(row['dist_p95'], .20)
            self.assertEqual(row['misses'], [], 'thresholds of tests/stress/hard_surface.py')
            self.next('UV')

            self.unwrap(low)
            self.next('BAKE')
            self.assert_locked("Bake at least one map")
        self.assertEqual(self.job_dirs(), [])
        self.tell('hard surface')


class Also(PathTest):
    """The other cases of section 12.5, each with the real programs and through the operators."""

    def head(self, name: str = 'Head', level: int = 5, at=(0.0, 0.0, 0.0), colored: bool = False):
        co, tris = assets.blob(level)
        obj = assets.to_object(name, co, tris, color=assets.sculpt_color(co) if colored else None)
        obj.matrix_world = e2e.Matrix.Translation(at)
        self.ctx.view_layer.update()
        return obj

    def use(self, obj) -> None:
        e2e.select_only(obj)
        self.assertEqual(bpy.ops.retopro.source_use_selected(), {'FINISHED'})

    def to_generate(self) -> None:
        self.next('GUIDES')
        self.next('GENERATE')

    def run_generate(self, target: int):
        self.settings.generate.target_quads = target
        self.assertEqual(self.run_modal('retopro.generate', timeout=900), {'FINISHED'}, self.reports)
        return self.scene.find_low(self.ctx)

    def distance_to(self, obj, points) -> np.ndarray:
        """Distance of world points to the surface of an object."""
        co, tris = e2e.world_triangles(obj)
        tree = e2e.BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True)
        return np.array([tree.find_nearest(p)[3] for p in points.tolist()])

    def test_second_source_after_fix(self):
        """Fix on one mesh, then another mesh is picked: the second is remeshed, and nothing of the first is used."""
        self.use_real_engine('organic')
        first = assets.to_object('Broken', *assets.dirty())
        second = self.head('Second', at=(6.0, 0.0, 0.0))
        with self.assert_source_untouched(first), self.assert_source_untouched(second):
            self.use(first)
            self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
            self.assertFalse(self.source_api.health(self.ctx)['ok'])
            self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
            fixed = self.settings.source.prepared
            self.assertIsNotNone(fixed)
            self.assertEqual(self.source_api.get_engine_input(self.ctx), fixed)
            name = fixed.name

            self.use(second)
            self.assertNotIn(name, bpy.data.objects, 'the fixed copy of the first source is still there')
            self.assertIsNone(self.settings.source.prepared)
            self.assertEqual(self.source_api.get_engine_input(self.ctx), second)
            self.to_generate()
            low = self.run_generate(1000)
            self.assertEqual(self.scene.find_low(self.ctx, second), low)
            self.assertIsNone(self.scene.find_low(self.ctx, first))
            points = e2e.world_co(low)
            diagonal = self.scene.world_diagonal(second)
            self.assertLess(self.distance_to(second, points).max(), .02 * diagonal, 'not on the second mesh')
            self.assertGreater(self.distance_to(first, points).min(), .5 * diagonal, 'the result is on the first mesh')
            report = self.generate_api.report(self.ctx)
            self.assertEqual(report['input']['triangles'], len(second.data.polygons))
            self.assertLessEqual(abs(len(low.data.polygons) / 1000 - 1), .15)
            self.assertGreaterEqual(report['coverage']['ratio'], .97)

    def test_regenerate_with_a_backup_copy(self):
        """The artist keeps a copy of the retopo (Shift-D) and generates again: the copy is not touched and not taken
        for the result."""
        self.use_real_engine('organic')
        bridge = addon_module('core.mesh_bridge')
        source = self.head()
        with self.assert_source_untouched(source):
            self.use(source)
            self.to_generate()
            low = self.run_generate(1000)
            first = len(low.data.polygons)
            backup = low.copy()                         # Shift-D copies the object with its role, and the mesh
            backup.data = low.data.copy()
            self.ctx.scene.collection.objects.link(backup)
            backup.location.x += 3
            self.ctx.view_layer.update()
            kept = (backup.data, bridge.mesh_hash(backup), backup.retopro.report_json, tuple(backup.location))

            again = self.run_generate(2000)
            self.assertEqual(again, low, 'the result went into another object')
            self.assertNotEqual(again, backup)
            self.assertLessEqual(abs(len(low.data.polygons) / 2000 - 1), .15)
            self.assertNotEqual(len(low.data.polygons), first)
            self.assertEqual((backup.data, bridge.mesh_hash(backup), backup.retopro.report_json,
                              tuple(backup.location)), kept)
            self.assertEqual(len(backup.data.polygons), first)
            self.assertLess(self.distance_to(source, e2e.world_co(low)).max(), .02 * self.scene.world_diagonal(source))
            self.assertEqual(self.runtime.stale_in(self.ctx.scene), {})
            self.at('GENERATE')

    def test_cancel_during_generate(self):
        """Esc while the engine works on the large sculpt: it stops soon, nothing is left, and the next run works."""
        self.use_real_engine('organic')
        source = e2e.sculpt_source()
        with self.assert_source_untouched(source):
            self.use(source)
            self.to_generate()
            self.settings.generate.target_quads = 50000
            before = (set(bpy.data.objects), set(bpy.data.meshes))
            stopped = [0.0, None]

            def working(op):
                return op._job.progress > .1

            def note(op):
                stopped[:] = time.monotonic(), op._job
            self.assertEqual(self.run_modal('retopro.generate', [working, note, 'ESC'], timeout=900), {'CANCELLED'},
                             'the engine was finished before it could be cancelled')
            seconds = time.monotonic() - stopped[0]
            job = stopped[1]
            self.assertEqual(job.state, 'CANCELLED')
            self.assertLess(seconds, 5, 'the engine did not stop')
            self.assertIn('cancelled', self.runtime.message[1])
            self.assertEqual((set(bpy.data.objects), set(bpy.data.meshes)), before)
            self.assertIsNone(self.scene.find_low(self.ctx))
            self.assertIsNone(self.runtime.active)
            self.assertEqual(self.job_dirs(), [])
            self.assert_locked("Generate a retopology first")
            print(f'\nE2E cancel generate: stopped {seconds:.2f} s after Esc')

            low = self.run_generate(2000)
            self.assertLessEqual(abs(len(low.data.polygons) / 2000 - 1), .15)

    def test_cancel_during_bake(self):
        """Esc while the bake worker runs: no file is written, no bake is recorded, and the next bake works."""
        self.use_real_engine('organic')
        source = self.head(colored=True)                # without a colour the Colour map is not offered
        with self.assert_source_untouched(source):
            self.use(source)
            self.to_generate()
            low = self.run_generate(1000)
            self.next('UV')
            self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
            self.next('BAKE')
            bake = self.settings.bake
            bake.use_normal = bake.use_height = bake.use_ao = bake.use_color = True
            bake.resolution, bake.ao_samples, bake.output_dir = '1024', 1024, self.tmp('maps')
            stopped = [0.0, None]

            def baking(op):
                return op._job.message == "Baking ambient occlusion"

            def note(op):
                stopped[:] = time.monotonic(), op._job
            self.assertEqual(self.run_modal('retopro.bake', [baking, note, 'ESC'], timeout=900), {'CANCELLED'})
            seconds = time.monotonic() - stopped[0]
            self.assertEqual(stopped[1].state, 'CANCELLED')
            self.assertLess(seconds, 5, 'the bake worker did not stop')
            self.assertFalse(os.path.exists(self.tmp('maps')), 'two maps were finished, but nothing may be saved')
            self.assertIsNone(self.bake_api.last_bake(self.ctx))
            self.assertIn('cancelled', self.runtime.message[1])
            self.assertEqual(self.job_dirs(), [])
            self.assert_locked("Bake at least one map")
            print(f'\nE2E cancel bake: stopped {seconds:.2f} s after Esc')

            bake.ao_samples = 16
            self.assertEqual(self.run_modal('retopro.bake', timeout=900), {'FINISHED'}, self.reports)
            self.assertEqual(list(self.bake_api.last_bake(self.ctx)['maps']), list(MAP_FILES))
            self.assertEqual(sorted(os.listdir(self.tmp('maps'))), sorted(
                [f'{low.name}_bake.json'] + [f'{low.name}_{name}' for name in MAP_FILES.values()]))
            self.next('DONE')

    def test_quadriflow_worker(self):
        """The other engine choice: Blender's QuadriFlow in a child Blender. Neither RetoPro engine is started."""
        source = self.head()
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            self.use(source)
            self.to_generate()
            props = self.settings.generate
            props.engine = 'QUADRIFLOW'
            low = self.run_generate(1000)
            self.assertIsNotNone(low)
            self.assertEqual(len(self.commands), 1)
            for core in ('organic', 'hard'):
                self.assertNotIn(self.client.engine_file(core), ' '.join(self.commands[0]))
            report = self.generate_api.report(self.ctx)
            self.assertEqual((report['tool'], report['status']), ('quadriflow-worker', 'ok'))
            self.assertNotIn('core', report)
            self.assertNotIn('core', report['addon'])
            counted = e2e.topology(low.data)
            output = report['output']
            self.assertEqual((counted['faces'], counted['quads']), (output['faces'], output['quads']))
            self.assertEqual(counted['quads'], counted['faces'])
            # QuadriFlow does not fit the count; the worker says so when it is far off (ARCHITECTURE 9.2).
            off = abs(counted['faces'] / 1000 - 1)
            self.assertLess(off, .5)
            self.assertEqual('count_off_target' in self.codes(report), off > .15)
            self.assertGreaterEqual(report['coverage']['ratio'], .9)
            self.assertLess(self.distance_to(source, e2e.world_co(low)).max(), .03 * self.scene.world_diagonal(source))
            text = self.at('GENERATE')
            self.assertNotIn('Made by', text)
            self.assertEqual(self.runtime.stale_in(self.ctx.scene), {})
            print(f"\nE2E quadriflow: {counted['faces']} faces for 1000, coverage {report['coverage']['ratio']}, "
                  f"warnings {sorted(self.codes(report))}")
            self.next('UV')
            self.unwrap(low)

    def test_multires_source_keeps_its_sculpt(self):
        """TS2-4: a Multires sculpt that is shown at level 0 goes through the wizard (use, check, fix, generate, unwrap,
        bake, save, reopen), and its shape on the highest level, its modifier and everything else of the object are
        what they were. QuadriFlow makes the mesh: the walk is about the source, not about an engine."""
        source = assets.to_object('Sculpted', *assets.sphere(3))
        e2e.select_only(source)
        modifier = source.modifiers.new('Multires', 'MULTIRES')
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier='Multires', mode='CATMULL_CLARK')
        modifier.levels = 0
        self.ctx.view_layer.update()
        with self.assert_source_untouched(source):
            self.use(source)
            self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
            self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
            self.to_generate()
            self.settings.generate.engine = 'QUADRIFLOW'
            low = self.run_generate(500)
            self.assertIsNotNone(low)
            self.next('UV')
            self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
            self.next('BAKE')
            bake = self.settings.bake
            bake.use_normal, bake.use_height, bake.use_ao, bake.use_color = True, True, False, False
            bake.resolution, bake.output_dir = '1024', self.tmp('maps')
            self.assertEqual(self.run_modal('retopro.bake', timeout=900), {'FINISHED'}, self.reports)
            height = self.bake_api.last_bake(self.ctx)['maps']['HEIGHT']
            self.assertLess(height['miss_ratio'], .02)
            path = self.tmp('sculpt.blend')
            self.assertEqual(bpy.ops.wm.save_as_mainfile(filepath=path), {'FINISHED'})
            self.assertEqual(bpy.ops.wm.open_mainfile(filepath=path), {'FINISHED'})
        source = bpy.data.objects['Sculpted']
        self.assertEqual((source.modifiers['Multires'].levels, source.modifiers['Multires'].total_levels), (0, 2))
