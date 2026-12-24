# SPDX-License-Identifier: GPL-3.0-or-later
"""The Done step: preview material and displacement, output folder, Start Over (ARCHITECTURE section 9.6)."""
import json
import os
import time
import types
from unittest import mock

import bpy
import numpy as np

import assets
import harness
from harness import RetoProTest, addon_module

ALL = ('NORMAL', 'HEIGHT', 'AO', 'COLOR')
MODES = ('NORMAL', 'DISPLACEMENT', 'PLAIN')
MODIFIER = 'RetoPro Preview Subdivision'


def links(material) -> set[tuple[str, str]]:
    """Links as (node type or map name -> node type.socket). A texture is named after its image's suffix."""
    def name(node):
        return node.image.name.rpartition('_')[2] if node.type == 'TEX_IMAGE' else node.type
    return {(name(k.from_node), f'{k.to_node.type}.{k.to_socket.identifier}') for k in material.node_tree.links}


def node(material, kind):
    found = [n for n in material.node_tree.nodes if n.type == kind]
    assert len(found) == 1, f'{len(found)} nodes of type {kind}'
    return found[0]


class ResultCase(RetoProTest):
    def scene(self, maps=ALL, quads=500):
        self.source = assets.to_object('Head', *assets.blob(4))
        self.low = self.make_low(self.source, quads)
        if maps:
            self.make_bake(self.low, maps)
        self.settings.wizard.furthest = 5
        self.settings.wizard.step = 'BAKE'
        return self.low

    def go(self, step):
        self.assertEqual(bpy.ops.retopro.step_goto(step=step), {'FINISHED'})

    def preview(self, mode):
        self.assertEqual(bpy.ops.retopro.result_preview(mode=mode), {'FINISHED'})
        return self.low.material_slots[0].material

    def edit_manifest(self, change):
        manifest = json.loads(self.low.retopro.bake_json)
        change(manifest)
        self.low.retopro.bake_json = json.dumps(manifest)

    def shading(self):
        return {a.spaces.active.shading.type for s in bpy.data.screens for a in s.areas if a.type == 'VIEW_3D'}


class PreviewTest(ResultCase):
    def test_links_of_each_mode(self):
        self.scene()
        self.go('DONE')
        always = {('UVMAP', 'TEX_IMAGE.Vector')}
        inner = {('normal', 'NORMAL_MAP.Color'), ('height', 'DISPLACEMENT.Height'), ('color', 'MIX.A_Color'),
                 ('ao', 'MIX.B_Color'), ('MIX', 'BSDF_PRINCIPLED.Base Color'),
                 ('BSDF_PRINCIPLED', 'OUTPUT_MATERIAL.Surface')}
        special = {'NORMAL': {('NORMAL_MAP', 'BSDF_PRINCIPLED.Normal')},
                   'DISPLACEMENT': {('DISPLACEMENT', 'OUTPUT_MATERIAL.Displacement')}, 'PLAIN': set()}
        for mode in MODES:
            with self.subTest(mode):
                material = self.preview(mode)
                self.assertEqual(links(material), always | inner | special[mode])
                self.assertEqual(material.displacement_method, 'DISPLACEMENT' if mode == 'DISPLACEMENT' else 'BUMP')
                self.assertEqual([m.name for m in self.low.modifiers], [MODIFIER] if mode == 'DISPLACEMENT' else [])
        self.assertTrue(material['retopro_preview'])
        self.assertEqual(material.name, 'Head_retopo_preview')
        normal = node(material, 'NORMAL_MAP')
        self.assertEqual((normal.space, normal.uv_map, normal.convention), ('TANGENT', 'RetoProUV', 'OPENGL'))
        spaces = {n.image.name.rpartition('_')[2]: n.image.colorspace_settings.name
                  for n in material.node_tree.nodes if n.type == 'TEX_IMAGE'}
        self.assertEqual(spaces, {'normal': 'Non-Color', 'height': 'Non-Color', 'ao': 'Non-Color', 'color': 'sRGB'})

    def test_values_come_from_the_manifest(self):
        self.scene()

        def change(m):
            m['maps']['NORMAL']['convention'] = 'DIRECTX'
            m['maps']['HEIGHT'].update(midlevel=.5, scale=.123)
        self.edit_manifest(change)
        self.low.data.uv_layers.new(name='Other').active_render = True      # must not be used
        self.go('DONE')
        material = self.preview('DISPLACEMENT')
        self.assertEqual(node(material, 'NORMAL_MAP').convention, 'DIRECTX')
        self.assertEqual(node(material, 'UVMAP').uv_map, 'RetoProUV')
        shift = node(material, 'DISPLACEMENT')
        self.assertAlmostEqual(shift.inputs['Midlevel'].default_value, .5)
        self.assertAlmostEqual(shift.inputs['Scale'].default_value, .123)
        self.assertEqual(shift.space, 'OBJECT')

    def test_every_subset_of_maps_in_every_mode(self):
        self.scene(maps=())
        for bits in range(16):
            maps = [kind for i, kind in enumerate(ALL) if bits >> i & 1]
            if maps:
                self.make_bake(self.low, maps)
            self.settings.wizard.step = 'DONE'
            addon_module('result.step').enter(self.ctx)         # without any map the wizard would not go there
            for mode in MODES:
                with self.subTest(maps=maps, mode=mode):
                    try:
                        bpy.ops.retopro.result_preview(mode=mode)
                    except RuntimeError as ex:
                        self.fail(str(ex))
                    material = self.low.material_slots[0].material
                    got = links(material)
                    self.assertEqual(('NORMAL_MAP', 'BSDF_PRINCIPLED.Normal') in got,
                                     mode == 'NORMAL' and 'NORMAL' in maps)
                    displaced = mode == 'DISPLACEMENT' and 'HEIGHT' in maps
                    self.assertEqual(('DISPLACEMENT', 'OUTPUT_MATERIAL.Displacement') in got, displaced)
                    self.assertEqual(len(self.low.modifiers), displaced)
                    base = [a for a, b in got if b == 'BSDF_PRINCIPLED.Base Color']
                    self.assertEqual(base, ['MIX'] if 'AO' in maps else ['color'] if 'COLOR' in maps else [])
                    self.assertEqual(sum(n.type == 'TEX_IMAGE' for n in material.node_tree.nodes), len(maps))
                    self.assertTrue(self.draw_wizard())
        self.assertEqual(len([m for m in bpy.data.materials if m.get('retopro_preview')]), 1)

    def test_colour_and_ao_switches(self):
        self.scene()
        self.go('DONE')
        props = self.settings.result
        material = self.low.material_slots[0].material

        def base():
            return [a for a, b in links(material) if b == 'BSDF_PRINCIPLED.Base Color'], \
                   [a for a, b in links(material) if b == 'MIX.A_Color']
        self.assertEqual(base(), (['MIX'], ['color']))
        props.use_color = False
        self.assertEqual(base(), (['MIX'], []))
        props.use_ao = False
        self.assertEqual(base()[0], [])
        props.use_color = True
        self.assertEqual(base()[0], ['color'])

    def test_switching_leaves_nothing_behind(self):
        self.scene()
        self.go('DONE')
        self.preview('DISPLACEMENT')
        counts = None
        for i in range(12):
            material = self.preview(MODES[i % 3])
            now = (len(material.node_tree.nodes), len(bpy.data.materials), len(bpy.data.images),
                   len(self.low.material_slots), len(self.low.data.materials))
            self.assertIn(counts, (None, now))
            counts = now
            self.assertEqual(len(self.low.modifiers), MODES[i % 3] == 'DISPLACEMENT')
        self.go('BAKE')
        self.go('DONE')
        self.assertEqual(len(bpy.data.materials), counts[1])
        # What the user has set on the shader stays.
        node(material, 'BSDF_PRINCIPLED').inputs['Roughness'].default_value = .125
        node(material, 'BSDF_PRINCIPLED').name = 'renamed'
        self.preview('NORMAL')
        self.assertEqual(node(material, 'BSDF_PRINCIPLED').inputs['Roughness'].default_value, .125)

    def test_the_mode_alone_changes_nothing_else_on_the_object(self):
        self.scene()
        mine = self.low.modifiers.new('Mine', 'SMOOTH')
        self.go('DONE')
        with self.assert_source_untouched(self.source):
            key = addon_module('core.mesh_bridge').mesh_hash(self.low)
            matrix = self.low.matrix_world.copy()
            for mode in MODES:
                self.preview(mode)
            self.assertEqual(addon_module('core.mesh_bridge').mesh_hash(self.low), key)
            self.assertEqual(self.low.matrix_world, matrix)
            self.assertEqual([m.name for m in self.low.modifiers], ['Mine'])
            self.preview('DISPLACEMENT')
            self.assertEqual([m.name for m in self.low.modifiers], [mine.name, MODIFIER])

    def test_leaving_and_coming_back(self):
        self.scene()
        before = self.shading()
        self.go('DONE')
        self.assertEqual(self.shading(), {'MATERIAL'})
        self.assertTrue(self.source.hide_get())
        self.assertFalse(self.low.hide_get())
        self.assertEqual(self.low.display_type, 'TEXTURED')
        material = self.preview('DISPLACEMENT')
        self.assertEqual(len(self.low.modifiers), 1)
        self.go('GENERATE')
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertEqual(self.shading(), before)
        self.assertEqual(self.low.material_slots[0].material, material)
        # Settings changed elsewhere wait for the next visit.
        self.settings.result.displacement_levels = 2
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertFalse(bpy.ops.retopro.result_preview.poll())
        self.go('DONE')
        self.assertEqual([(m.name, m.levels, m.render_levels) for m in self.low.modifiers], [(MODIFIER, 2, 2)])

    def test_leaving_after_the_source_was_deleted(self):
        self.scene()
        self.go('DONE')
        self.preview('DISPLACEMENT')
        self.delete_like_user(self.source)
        self.assertTrue(self.draw_wizard())
        addon_module('result.step').leave(self.ctx)
        self.assertEqual(len(self.low.modifiers), 0)

    def test_level_limit(self):
        level = addon_module('result.preview').displacement_level
        self.assertEqual(level(4 * 5000, 4), 4)
        self.assertEqual(level(4 * 100000, 4), 2)
        self.assertEqual(level(4 * 5000, 6), 4)
        self.assertEqual(level(4 * 5000, 1), 1)
        self.assertEqual(level(4 * 3_000_000, 4), 0)
        self.assertEqual(level(4 * 5000, 0), 0)

    def test_level_on_real_meshes(self):
        for quads, expected in ((5000, 4), (100000, 2)):
            with self.subTest(quads):
                bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
                self.scene(('HEIGHT',), quads)
                self.go('DONE')
                self.preview('DISPLACEMENT')
                self.assertEqual(self.low.modifiers[0].levels, expected)
                text = harness.screen_text(self.draw_wizard())
                self.assertIn(f'Level {expected} is used', text)
                self.assertEqual('too heavy' in text, expected < 4)
                self.ctx.view_layer.update()
                me = self.low.evaluated_get(self.ctx.evaluated_depsgraph_get()).data
                self.assertEqual(len(me.polygons), len(self.low.data.polygons) * 4 ** expected)

    def test_level_counts_the_users_own_modifiers(self):
        self.scene(('HEIGHT',), 5000)
        own = self.low.modifiers.new('Mine', 'SUBSURF')
        own.levels = 2
        self.go('DONE')
        self.preview('DISPLACEMENT')
        self.assertEqual([m.levels for m in self.low.modifiers], [2, 2])
        # Nothing is left for the preview: no modifier, and the screen says so.
        own.levels = 5
        self.preview('DISPLACEMENT')
        self.assertEqual([m.name for m in self.low.modifiers], ['Mine'])
        self.assertIn('Level 0 is used, because more', ' '.join(
            i.text for i in self.draw_wizard() if i.call == 'label'))

    def test_simple_subdivision_keeps_surface_and_uvs(self):
        self.scene(('HEIGHT',), 150)
        self.go('DONE')
        self.preview('DISPLACEMENT')
        self.settings.result.displacement_levels = 1
        self.ctx.view_layer.update()
        me = self.low.evaluated_get(self.ctx.evaluated_depsgraph_get()).data
        n, base = len(self.low.data.vertices), self.low.data
        for a, b in zip(base.vertices, me.vertices[:n]):
            self.assertLess((a.co - b.co).length, 1e-5)

        def area(mesh):
            mesh.calc_loop_triangles()
            uv = np.array([mesh.uv_layers['RetoProUV'].uv[i].vector for t in mesh.loop_triangles for i in t.loops])
            uv = uv.reshape(-1, 3, 2)
            d, e = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
            return abs(d[:, 0] * e[:, 1] - d[:, 1] * e[:, 0]).sum() / 2
        self.assertAlmostEqual(area(me), area(base), delta=1e-4 * area(base))
        corners = {tuple(np.round(u.vector, 5)) for u in me.uv_layers['RetoProUV'].uv}
        self.assertEqual({tuple(np.round(u.vector, 5)) for u in base.uv_layers['RetoProUV'].uv} - corners, set())

    def test_a_missing_file_is_reported_and_left_out(self):
        self.scene()
        os.remove(self.tmp('maps/Head_retopo_normal.png'))
        self.go('DONE')
        self.assertEqual(self.runtime.message, ('WARNING', "Normal map file is missing"))
        material = self.low.material_slots[0].material
        self.assertNotIn('NORMAL_MAP', {n.type for n in material.node_tree.nodes})
        self.assertIn(('color', 'MIX.A_Color'), links(material))
        self.assertIn('Normal: file is missing', harness.screen_text(self.draw_wizard()))
        self.assertTrue(addon_module('core.steps').reachable(self.ctx, 'DONE'))
        for mode in MODES:
            self.preview(mode)
        # The file comes back.
        self.go('BAKE')
        self.make_bake(self.low, ALL)
        self.go('DONE')
        self.assertEqual(self.runtime.message, ('', ''))
        self.preview('NORMAL')
        self.assertIn(('normal', 'NORMAL_MAP.Color'), links(material))
        self.assertNotIn('missing', harness.screen_text(self.draw_wizard()))
        for name in ('normal.png', 'height.exr', 'ao.png', 'color.png'):
            os.remove(self.tmp(f'maps/Head_retopo_{name}'))
        self.go('BAKE')
        self.go('DONE')
        self.assertEqual(self.runtime.message[1], "Map files are missing: Normal, Height, Ambient occlusion, Colour")

    def test_a_file_that_is_no_image_is_reported_and_left_out(self):
        """A pointer of Git LFS or half a download would otherwise paint the whole mesh magenta, without a word."""
        self.scene()
        for name in ('normal.png', 'height.exr'):
            with open(self.tmp(f'maps/Head_retopo_{name}'), 'wb') as fh:
                fh.write(b'version https://git-lfs.github.com/spec/v1')
        os.remove(self.tmp('maps/Head_retopo_ao.png'))
        for image in list(bpy.data.images):
            bpy.data.images.remove(image)
        self.settings.result.preview_mode = 'DISPLACEMENT'
        self.go('DONE')
        self.assertEqual(self.runtime.message, ('WARNING', "Ambient occlusion map file is missing. "
                                                           "Map files cannot be read: Normal, Height"))
        text = harness.screen_text(self.draw_wizard())
        for line in ('Normal: file cannot be read', 'Height: file cannot be read', 'Ambient occlusion: file is missing'):
            self.assertIn(line, text)
        for mode in MODES:
            material = self.preview(mode)
            self.assertEqual({n.image.name for n in material.node_tree.nodes if n.type == 'TEX_IMAGE'},
                             {'Head_retopo_color'})
            self.assertEqual(len(self.low.modifiers), 0)

    def test_the_mode_button_says_what_is_missing(self):
        self.scene(('NORMAL', 'COLOR'))
        self.go('DONE')
        with open(self.tmp('maps/Head_retopo_normal.png'), 'rb') as fh:
            content = fh.read()

        def reports(mode):
            found = []
            stand_in = types.SimpleNamespace(mode=mode, report=lambda level, text: found.append((level, text)))
            self.assertEqual(bpy.types.RETOPRO_OT_result_preview.execute(stand_in, self.ctx), {'FINISHED'})
            return found
        self.assertEqual(reports('NORMAL') + reports('PLAIN'), [])
        self.assertEqual(reports('DISPLACEMENT'), [({'WARNING'}, "There is no height map. Bake one to see the detail")])
        os.remove(self.tmp('maps/Head_retopo_normal.png'))
        self.assertEqual(reports('NORMAL'), [({'WARNING'}, "Normal map file is missing")])
        with open(self.tmp('maps/Head_retopo_normal.png'), 'wb') as fh:
            fh.write(content[:4])
        self.assertEqual(reports('NORMAL'), [({'WARNING'}, "Normal map file cannot be read")])

    def test_an_image_that_failed_to_load_is_read_again(self):
        """Blender does not try again by itself after a file was missing once."""
        self.scene(('NORMAL',))
        path, away = self.tmp('maps/Head_retopo_normal.png'), self.tmp('away.png')
        image = bpy.data.images['Head_retopo_normal']
        os.rename(path, away)
        image.reload()
        self.assertEqual(tuple(image.size), (0, 0))
        os.rename(away, path)
        self.assertEqual(tuple(image.size), (0, 0))
        self.go('DONE')
        self.assertEqual(tuple(image.size), (16, 16))

    def test_packed_images_work_without_files(self):
        self.scene(('NORMAL',))
        image = bpy.data.images['Head_retopo_normal']
        image.pack()
        os.remove(self.tmp('maps/Head_retopo_normal.png'))
        self.go('DONE')
        self.assertIn(('normal', 'NORMAL_MAP.Color'), links(self.low.material_slots[0].material))

    def test_images_are_loaded_again_when_they_were_removed(self):
        self.scene()
        for image in list(bpy.data.images):
            bpy.data.images.remove(image)
        # A foreign image with our name must not be taken for the map.
        bpy.data.images.new('Head_retopo_normal', 8, 8)
        self.go('DONE')
        texture = next(n for n in self.low.material_slots[0].material.node_tree.nodes
                       if n.type == 'TEX_IMAGE' and n.image.filepath.endswith('normal.png'))
        self.assertEqual(texture.image.size[0], 16)
        self.assertEqual(texture.image.colorspace_settings.name, 'Non-Color')

    def test_relative_paths_after_save_and_reload(self):
        self.scene()
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        self.edit_manifest(lambda m: [e.update(file='//maps/' + os.path.basename(e['file']))
                                      for e in m['maps'].values()])
        self.go('DONE')
        self.preview('DISPLACEMENT')
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        bpy.ops.wm.open_mainfile(filepath=self.tmp('scene.blend'))
        self.low = bpy.data.objects['Head_retopo']
        images = len(bpy.data.images)
        self.assertTrue(self.draw_wizard())
        self.preview('NORMAL')
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertEqual(len(bpy.data.images), images)
        self.assertEqual(len([m for m in bpy.data.materials if m.get('retopro_preview')]), 1)

    def test_the_users_own_material_is_not_lost(self):
        self.scene()
        mine = bpy.data.materials.new('Mine')
        self.low.data.materials.append(mine)
        self.settings.result.preview_mode = 'DISPLACEMENT'
        self.go('DONE')
        self.assertEqual(self.low.material_slots[0].material, mine)
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertIn('material of your own', self.runtime.message[1])
        material = self.preview('NORMAL')
        self.assertTrue(material['retopro_preview'])
        self.assertEqual(self.low.data.materials[0], mine)      # the mesh keeps it
        self.assertEqual(len(self.low.material_slots), 1)

    def test_the_users_material_on_the_object_is_kept_in_the_file(self):
        """A slot that is linked to the object has only one place for a material, and the preview needs it."""
        self.scene()
        mine = bpy.data.materials.new('Mine')
        self.low.data.materials.append(None)
        self.low.material_slots[0].link = 'OBJECT'
        self.low.material_slots[0].material = mine
        self.go('DONE')
        self.assertTrue(self.preview('NORMAL')['retopro_preview'])
        self.assertEqual((mine.use_fake_user, mine.users), (True, 1))

    def test_a_second_material_next_to_the_preview_stays(self):
        self.scene()
        self.go('DONE')
        mine = bpy.data.materials.new('Mine')
        self.low.data.materials.append(mine)
        for mode in MODES:
            self.preview(mode)
        self.assertEqual(self.low.material_slots[1].material, mine)

    def test_a_backup_copy_keeps_its_look(self):
        self.scene()
        self.go('DONE')
        old = self.preview('NORMAL')
        backup = self.low.copy()
        backup.data = self.low.data.copy()
        self.ctx.scene.collection.objects.link(backup)
        before = links(old)
        material = self.preview('DISPLACEMENT')
        self.assertNotEqual(material, old)
        self.assertEqual(backup.material_slots[0].material, old)
        self.assertEqual(links(old), before)
        self.assertEqual(len(backup.modifiers), 0)
        self.assertEqual(self.preview('NORMAL'), material)      # one copy is enough

    def test_a_shader_without_principled_or_output(self):
        self.scene()
        self.go('DONE')
        material = self.low.material_slots[0].material
        material.node_tree.nodes.clear()
        self.preview('NORMAL')
        self.assertIn(('NORMAL_MAP', 'BSDF_PRINCIPLED.Normal'), links(material))
        self.assertIn(('BSDF_PRINCIPLED', 'OUTPUT_MATERIAL.Surface'), links(material))


class ScreenTest(ResultCase):
    def test_buttons(self):
        self.scene(('NORMAL', 'COLOR'))
        self.go('DONE')
        items = self.draw_wizard()
        modes = {i.props['mode']: i.enabled for i in items if i.what == 'retopro.result_preview'}
        self.assertEqual(modes, {'NORMAL': True, 'DISPLACEMENT': False, 'PLAIN': True})
        self.assertEqual([i.args['depress'] for i in items if i.what == 'retopro.result_preview'],
                         [True, False, False])
        names = [i.what for i in items]
        self.assertIn('use_color', names)
        self.assertNotIn('use_ao', names)
        self.assertIn('retopro.open_output_folder', names)
        self.assertIn('retopro.start_over', names)
        self.settings.result.preview_mode = 'DISPLACEMENT'
        self.assertIn('There is no height map', harness.screen_text(self.draw_wizard()))

    def test_drawing_is_fast_and_never_touches_the_disk(self):
        self.scene(quads=20000)
        self.go('DONE')
        self.preview('DISPLACEMENT')
        step = addon_module('result.step')
        with mock.patch('os.path.isfile', side_effect=AssertionError('disk')), \
                mock.patch('os.path.isdir', side_effect=AssertionError('disk')), \
                mock.patch('os.path.exists', side_effect=AssertionError('disk')):
            times = []
            for _ in range(20):
                start = time.perf_counter()
                step.draw(harness.FakeLayout([]), self.ctx)
                times.append(time.perf_counter() - start)
        self.assertLess(min(times), .01)        # the stand-in layout is slow itself, and other programs disturb

    def test_blocked_while_a_job_runs_or_in_edit_mode(self):
        self.scene()
        self.go('DONE')
        self.runtime.active = types.SimpleNamespace(job=types.SimpleNamespace(cancel=lambda *a: None), workdir='')
        try:
            self.assertFalse(bpy.ops.retopro.start_over.poll())
            self.assertFalse(bpy.ops.retopro.result_preview.poll())
        finally:
            self.runtime.active = None
        self.ctx.view_layer.objects.active = self.low
        bpy.ops.object.mode_set(mode='EDIT')
        self.assertFalse(bpy.ops.retopro.start_over.poll())
        self.assertFalse(bpy.ops.retopro.result_preview.poll())
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertTrue(bpy.ops.retopro.start_over.poll())

    def test_open_folder(self):
        self.scene()
        self.go('DONE')
        opened = []

        def path_open(operator, _context):              # the real one would open a window on the desktop
            opened.append(operator.filepath)
            return {'FINISHED'}
        with mock.patch.object(bpy.types.WM_OT_path_open, 'execute', path_open):
            self.assertEqual(bpy.ops.retopro.open_output_folder(), {'FINISHED'})
            # Maps in two folders: the one that is set at present wins.
            other = self.tmp('other')
            os.mkdir(other)
            self.edit_manifest(lambda m: m['maps']['AO'].update(file=os.path.join(other, 'x.png')))
            self.settings.bake.output_dir = other + os.sep
            bpy.ops.retopro.open_output_folder()
        self.assertEqual(opened, [self.tmp('maps'), other])
        # The system refuses: a message, not a traceback.
        self.settings.bake.output_dir = self.tmp('maps')

        def refuse(_operator, _context):
            raise OSError('no file browser')
        reports = []
        with mock.patch.object(bpy.types.WM_OT_path_open, 'execute', refuse):
            self.assertEqual(bpy.ops.retopro.open_output_folder(), {'CANCELLED'})
            stand_in = types.SimpleNamespace(report=lambda level, text: reports.append((level, text)))
            bpy.types.RETOPRO_OT_open_output_folder.execute(stand_in, self.ctx)
        self.assertEqual(reports, [({'WARNING'}, "The folder could not be opened. The maps are in " + self.tmp('maps'))])
        self.edit_manifest(lambda m: [e.update(file='/nowhere/at/all/x.png') for e in m['maps'].values()])
        self.assertEqual(bpy.ops.retopro.open_output_folder(), {'CANCELLED'})
        self.low.retopro.bake_json = ''
        self.assertFalse(bpy.ops.retopro.open_output_folder.poll())


class StartOverTest(ResultCase):
    def scene_with_everything(self):
        self.scene()
        scene = addon_module('core.scene')
        pencil = bpy.data.objects.new('Head_retopro_guides', bpy.data.grease_pencils.new('Head_retopro_guides'))
        self.ctx.scene.collection.objects.link(pencil)
        pencil.retopro.role, pencil.retopro.source, pencil.parent = 'GUIDES', self.source, self.source
        scene.set_link(self.ctx, self.source, guides=pencil)
        fixed = bpy.data.objects.new('Head_retopro_fixed', self.source.data.copy())
        self.ctx.scene.collection.objects.link(fixed)
        fixed.retopro.role, fixed.retopro.source = 'PREPARED', self.source
        self.settings.source.prepared = fixed
        backup = self.low.copy()
        backup.name, backup.data = 'Backup', self.low.data.copy()
        self.ctx.scene.collection.objects.link(backup)
        self.go('DONE')
        self.preview('DISPLACEMENT')

    def check_start(self):
        wizard = self.settings.wizard
        self.assertEqual((wizard.step, wizard.furthest), ('SOURCE', 0))
        self.assertIsNone(self.settings.source.object)
        self.assertIsNone(self.settings.source.prepared)
        self.assertNotIn('Head_retopro_fixed', bpy.data.objects)
        self.assertEqual(self.runtime.message, ('', ''))
        self.assertEqual(self.runtime.stale, {})
        self.assertNotEqual(self.shading(), {'MATERIAL'})
        self.assertFalse(self.source.hide_get())
        self.assertTrue(self.source.visible_get())
        self.source.select_set(True)
        self.assertTrue(self.source.select_get())
        self.assertEqual(len(os.listdir(self.tmp('maps'))), 5)
        self.assertTrue(self.draw_wizard())

    def test_keeps_the_results(self):
        self.scene_with_everything()
        self.runtime.set_message('WARNING', 'old')
        self.runtime.stale = {'UV': 'old'}
        with self.assert_source_untouched(self.source):
            self.assertEqual(bpy.ops.retopro.start_over(), {'FINISHED'})
        self.check_start()
        self.assertFalse(self.low.hide_get())
        self.assertTrue(self.low.show_wire)
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertTrue(bpy.data.objects['Head_retopro_guides'].hide_get())
        # Picking the same source again finds the old results.
        self.pick_source(self.source)
        self.assertEqual(addon_module('core.scene').find_low(self.ctx), self.low)

    def test_deletes_only_what_is_linked(self):
        self.scene_with_everything()
        me = self.low.data.name
        with self.assert_source_untouched(self.source):
            self.assertEqual(bpy.ops.retopro.start_over(delete_results=True), {'FINISHED'})
        self.check_start()
        self.assertEqual({o.name for o in bpy.data.objects}, {'Head', 'Backup'})
        self.assertNotIn(me, bpy.data.meshes)
        self.assertEqual(len(bpy.data.grease_pencils), 0)
        self.assertIsNone(bpy.data.materials.get('Head_retopo_preview'))
        self.pick_source(self.source)
        self.assertIsNone(addon_module('core.scene').find_low(self.ctx))    # the backup is not adopted
        # The next call keeps the results again. Interactively that needs SKIP_SAVE.
        self.assertTrue(bpy.ops.retopro.start_over.get_rna_type().properties['delete_results'].is_skip_save)
        self.low = self.make_low(self.source, 100)
        bpy.ops.retopro.start_over()
        self.assertIn(self.low.name, bpy.data.objects)

    def test_an_adopted_object_is_not_deleted(self):
        self.scene()
        self.settings.links.clear()
        self.assertEqual(addon_module('core.scene').find_low(self.ctx), self.low)       # found by role only
        self.go('DONE')
        bpy.ops.retopro.start_over(delete_results=True)
        self.assertIn('Head_retopo', bpy.data.objects)

    def test_after_the_source_was_deleted(self):
        self.scene_with_everything()
        self.delete_like_user(self.source)
        self.assertEqual(bpy.ops.retopro.start_over(delete_results=True), {'FINISHED'})
        self.assertIsNone(self.settings.source.object)
        self.assertEqual({o.name for o in self.ctx.scene.objects}, {'Backup'})
        self.assertEqual(self.settings.wizard.step, 'SOURCE')

    def test_after_the_low_was_deleted(self):
        self.scene_with_everything()
        self.delete_like_user(self.low)
        self.assertEqual(bpy.ops.retopro.start_over(delete_results=True), {'FINISHED'})
        self.check_start()

    def test_a_failing_hook_does_not_trap_the_user(self):
        self.scene()
        self.go('DONE')
        with mock.patch.object(addon_module('result.step').viewport, 'restore_shading', side_effect=KeyError('x')):
            self.assertEqual(bpy.ops.retopro.start_over(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'SOURCE')
        addon_module('core.viewport').restore_shading(self.ctx)

    def test_asks_first(self):
        self.scene()
        self.go('DONE')
        cls = bpy.types.RETOPRO_OT_start_over
        asked = []
        manager = types.SimpleNamespace(invoke_props_dialog=lambda op, **k: asked.append(k) or {'RUNNING_MODAL'})
        known = {p.identifier for p in bpy.types.WindowManager.bl_rna.functions['invoke_props_dialog'].parameters}
        result = cls.invoke(None, types.SimpleNamespace(window_manager=manager), None)
        self.assertEqual(result, {'RUNNING_MODAL'})
        self.assertLessEqual(set(asked[0]), known)
        self.assertEqual(self.settings.wizard.step, 'DONE')
        # A drawing method needs an instance, so draw from inside a real call.
        log = []

        def execute(op, context):
            fake = types.SimpleNamespace(layout=harness.FakeLayout(log), bl_rna=op.bl_rna)
            with mock.patch.object(harness.FakeLayout, 'prop', create=True,
                                   side_effect=lambda data, name: log.append(name)):
                cls.draw(fake, context)
            return {'CANCELLED'}
        with mock.patch.object(cls, 'execute', execute):
            bpy.ops.retopro.start_over()
        self.assertIn('delete_results', log)


class RenderTest(ResultCase):
    """Real maps, baked here with Cycles, so that the test needs no bake worker.

    RETOPRO_TEST_RENDERS=<folder> keeps the pictures, RETOPRO_TEST_RENDERER=BLENDER_EEVEE uses the renderer of the
    Material Preview shading, which needs a GPU."""
    SIZE = 1024

    def setUp(self):
        super().setUp()
        self.source = assets.to_object('Head', *assets.sculpt(80000))
        for polygon in self.source.data.polygons:
            polygon.use_smooth = True
        self.low = self.make_low(self.source, 1500)
        self.make_bake(self.low, ('NORMAL', 'HEIGHT'))
        self.settings.wizard.furthest = 5
        self.settings.wizard.step = 'BAKE'
        scene = self.ctx.scene
        scene.render.engine = 'CYCLES'
        scene.cycles.device = 'CPU'
        scene.cycles.use_adaptive_sampling = scene.cycles.use_denoising = False
        self.bake_maps()

    def bake_maps(self):
        raster, size, low = addon_module('core.raster'), self.SIZE, self.low
        diagonal = float(np.linalg.norm(low.dimensions))
        target = bpy.data.materials.new('target')
        if target.node_tree is None:
            target.use_nodes = True
        texture = target.node_tree.nodes.new('ShaderNodeTexImage')
        target.node_tree.nodes.active = texture
        low.data.materials.append(target)
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        self.source.select_set(True)
        low.select_set(True)
        self.ctx.view_layer.objects.active = low

        def bake(kind, samples, margin):
            self.ctx.scene.cycles.samples = samples
            image = bpy.data.images.new(kind, size, size, alpha=True, float_buffer=True, is_data=True)
            texture.image = image
            bpy.ops.object.bake(type=kind, use_selected_to_active=True, cage_extrusion=.03 * diagonal,
                                max_ray_distance=.08 * diagonal, margin=margin, use_clear=True)
            pixels = np.empty(size * size * 4, np.float32)
            image.pixels.foreach_get(pixels)
            bpy.data.images.remove(image)
            return pixels.reshape(size, size, 4)
        normal = bake('NORMAL', 4, 8)[..., :3]
        position = bake('POSITION', 1, 0)[..., :3].reshape(-1, 3)
        me = low.data
        me.calc_loop_triangles()
        loops = np.array([t.loops for t in me.loop_triangles])
        verts = np.array([t.vertices for t in me.loop_triangles])
        uv = np.array([d.vector for d in me.uv_layers['RetoProUV'].uv])[loops]
        co = np.array([v.co for v in me.vertices])[verts]
        no = np.array([v.vector for v in me.vertex_normals])[verts]
        texel, tri, bary = raster.rasterize(uv, size, size)
        offset = position[texel] - raster.lerp(co, tri, bary)
        height = np.zeros(size * size, np.float32)
        height[texel] = (offset * raster.normalize(raster.lerp(no, tri, bary))).sum(1)
        mask = np.zeros(size * size, bool)
        mask[texel] = True
        height = raster.dilate(height.reshape(size, size), mask.reshape(size, size), 8)
        self.pixels = normal
        self.write('normal.png', normal, 'PNG16')
        self.write('height.exr', height[..., None], 'EXR32')
        low.data.materials.clear()
        bpy.data.materials.remove(target)

    def write(self, suffix, pixels, form):
        path = self.tmp(f'maps/Head_retopo_{suffix}')
        harness._write_image(path, np.ascontiguousarray(np.flipud(pixels)), form)
        bpy.data.images['Head_retopo_' + suffix.partition('.')[0]].reload()

    def light(self):
        from mathutils import Vector
        scene = self.ctx.scene
        size = max(self.low.dimensions)
        centre = self.low.matrix_world @ (sum((Vector(c) for c in self.low.bound_box), Vector()) / 8)
        camera = bpy.data.objects.new('camera', bpy.data.cameras.new('camera'))
        camera.location = centre + Vector((.3, -1, .2)).normalized() * 2.6 * size
        camera.rotation_euler = (centre - camera.location).to_track_quat('-Z', 'Y').to_euler()
        sun = bpy.data.objects.new('sun', bpy.data.lights.new('sun', 'SUN'))
        sun.data.energy, sun.rotation_euler = 3, (.9, .6, .3)
        for obj in (camera, sun):
            scene.collection.objects.link(obj)
        scene.camera = camera
        scene.world = bpy.data.worlds.new('world')
        scene.view_settings.view_transform = 'Raw'
        scene.render.resolution_x = scene.render.resolution_y = 256
        scene.cycles.samples = 32

    def render(self, obj, name):
        for other in (self.source, self.low):
            other.hide_render = other != obj
        render = self.ctx.scene.render
        render.image_settings.file_format = 'PNG'
        render.filepath = os.path.join(os.environ.get('RETOPRO_TEST_RENDERS') or self.tmp(), name + '.png')
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(render.filepath, check_existing=False)
        image.colorspace_settings.name = 'Non-Color'
        pixels = np.empty(256 * 256 * 4, np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        return pixels.reshape(-1, 4)[:, 0]

    def test_previews_look_like_the_source(self):
        self.light()
        self.go('DONE')
        self.ctx.scene.render.engine = os.environ.get('RETOPRO_TEST_RENDERER', 'CYCLES')
        wanted = self.render(self.source, 'high')
        inside = wanted > .02
        self.assertGreater(inside.mean(), .1)
        got = {}
        for mode in MODES:
            self.preview(mode)
            got[mode] = self.render(self.low, mode.lower())
        flipped = self.pixels.copy()
        flipped[..., 1] = 1 - flipped[..., 1]
        self.write('normal.png', flipped, 'PNG16')
        self.preview('NORMAL')
        got['wrong convention'] = self.render(self.low, 'wrong')
        self.edit_manifest(lambda m: m['maps']['NORMAL'].update(convention='DIRECTX'))
        self.preview('NORMAL')
        got['DIRECTX'] = self.render(self.low, 'directx')
        error = {k: float(abs(v - wanted)[inside].mean()) for k, v in got.items()}
        print('mean difference from the source:', {k: round(v, 4) for k, v in error.items()})
        self.assertLess(error['NORMAL'], .5 * error['PLAIN'])
        self.assertLess(error['DISPLACEMENT'], .7 * error['PLAIN'])
        self.assertLess(error['DIRECTX'], .5 * error['PLAIN'])
        self.assertGreater(error['wrong convention'], 1.5 * error['DIRECTX'])

    def test_displaced_surface_lies_on_the_source(self):
        from mathutils.bvhtree import BVHTree
        self.go('DONE')
        tree = BVHTree.FromObject(self.source, self.ctx.evaluated_depsgraph_get())
        distance = {}
        for mode in ('PLAIN', 'DISPLACEMENT'):
            material = self.preview(mode)
            texture = material.node_tree.nodes.new('ShaderNodeTexImage')
            texture.image = bpy.data.images.new('T', 512, 512, alpha=True, float_buffer=True, is_data=True)
            material.node_tree.nodes.active = texture
            self.source.hide_render = True
            self.ctx.scene.cycles.samples = 1
            self.source.select_set(False)
            self.low.select_set(True)
            self.ctx.view_layer.objects.active = self.low
            bpy.ops.object.bake(type='POSITION', margin=0, use_clear=True)
            pixels = np.empty(512 * 512 * 4, np.float32)
            texture.image.pixels.foreach_get(pixels)
            points = pixels.reshape(-1, 4)
            points = points[points[:, 3] > .5][::9, :3]
            distance[mode] = float(np.mean([tree.find_nearest(p)[3] for p in points.tolist()]))
            material.node_tree.nodes.remove(texture)
        print('mean distance to the source:', distance)
        self.assertLess(distance['DISPLACEMENT'], .5 * distance['PLAIN'])
