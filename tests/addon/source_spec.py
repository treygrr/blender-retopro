# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent specification tests of the "source" package (work package A2).

Written from docs/PLAN.md and docs/ARCHITECTURE.md alone, without looking at the implementation. In the docstrings PLAN
and ARCH stand for these two files. A comment that starts with "AMBIGUOUS:" marks one reading of an unclear text.

Run with `tools/run-tests.sh --own source addon/source_spec`. The name does not start with test_, so the addon suite
does not pick this file up."""
import contextlib
import io
import json
import math
import re
import time
from types import SimpleNamespace
from unittest import mock

import bpy
import numpy as np
from mathutils import Matrix
from mathutils.kdtree import KDTree

import assets
from harness import FakeLayout, RetoProTest, addon_module, screen_text

HEALTH_KEYS = {'vertices', 'triangles', 'boundary_edges', 'holes', 'nonmanifold_edges', 'flipped_edges', 'islands',
               'small_islands', 'loose_vertices', 'degenerate', 'area', 'has_scale', 'has_shape_keys', 'ok'}
PICK = "Pick a high-res mesh"
DELETED = "The source was deleted. Pick a high-res mesh"
NO_FACES = "The mesh has no faces"
OUT_OF_DATE = "The fixed copy is out of date. Fix again or discard it"


def topology(co, tris) -> SimpleNamespace:
    """Defects of a triangle mesh, counted independently of the addon. Nothing is welded first."""
    n, t = len(co), np.asarray(tris, np.int64)
    e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    keys, index, faces = np.unique(e.min(1) * n + e.max(1), return_inverse=True, return_counts=True)
    balance = np.bincount(index.ravel(), np.where(e[:, 0] < e[:, 1], 1, -1), len(keys))
    p = np.asarray(co, np.float64)[t]
    cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    area = np.linalg.norm(cross, axis=1) / 2
    label = np.arange(n)
    a, b = keys // n, keys % n
    while True:
        low = np.minimum(label[a], label[b])
        new = label.copy()
        np.minimum.at(new, a, low)
        np.minimum.at(new, b, low)
        new = new[new]
        if np.array_equal(new, label):
            break
        label = new
    used = np.unique(t)
    return SimpleNamespace(
        vertices=n, triangles=len(t), boundary=int((faces == 1).sum()), nonmanifold=int((faces > 2).sum()),
        flipped=int(((faces == 2) & (balance != 0)).sum()), loose=n - len(used), islands=len(np.unique(label[used])),
        degenerate=int((area < 1e-12).sum()), repeated=len(t) - len(np.unique(np.sort(t, 1), axis=0)),
        area=float(area.sum()), volume=float((p[:, 0] * cross).sum() / 6))


def kept(old, new) -> float:
    """Share of the points `old` that are still in `new`: about 1 after cleaning, about 0 after a voxel remesh."""
    tree = KDTree(len(new))
    for i, p in enumerate(new):
        tree.insert(p, i)
    tree.balance()
    return float(np.mean([tree.find(p)[2] < 1e-5 for p in old]))


def dirty_without_fin():
    """`assets.dirty` without its non-manifold fin and without its small island: everything that CLEAN can repair."""
    co, tris = assets.dirty()
    far = np.linalg.norm(co, axis=1) > 1.2
    return co, tris[~far[tris].any(1)]


def split_box(gap: float, n: int = 20):
    """A closed box in two halves that have their own vertices along the seam of 4 n edges, `gap` apart in z."""
    co, tris = assets.cube(n)
    upper = co[tris].mean(1)[:, 2] > 0
    own, index = np.unique(tris[upper], return_inverse=True)
    tris = tris.copy()
    tris[upper] = index.reshape(-1, 3) + len(co)
    co = np.vstack([co, co[own] + np.array((0, 0, gap), np.float32)])
    used, index = np.unique(tris, return_inverse=True)
    return co[used], index.reshape(-1, 3).astype(np.int32)


class SourceSpec(RetoProTest):
    """Shared helpers."""

    def setUp(self):
        super().setUp()
        self.api = addon_module('source.api')
        self.bridge = addon_module('core.mesh_bridge')
        self.step = addon_module('source.step').STEP

    @property
    def props(self):
        return self.settings.source

    # -- running operators --

    def call(self, name: str) -> tuple[set, str]:
        """Result of an operator and everything it said: error report, poll message, console, wizard message."""
        console, result, said = io.StringIO(), {'CANCELLED'}, ''
        with contextlib.redirect_stderr(console), contextlib.redirect_stdout(console):
            try:
                result = getattr(bpy.ops.retopro, name)()
            except RuntimeError as ex:         # poll failed, or an error report
                said = str(ex)
        return result, '\n'.join((said, console.getvalue(), self.runtime.message[1]))

    def press(self, name: str) -> None:
        """Run an operator that has to work."""
        result, said = self.call(name)
        self.assertEqual(result, {'FINISHED'}, f'retopro.{name} did not finish. {said.strip()}')
        self.ctx.view_layer.update()

    def refused(self, name: str) -> str:
        """Run an operator that has to refuse: no result and no traceback (ARCH 1, rule 8)."""
        result, said = self.call(name)
        self.assertNotIn('FINISHED', result, f'retopro.{name} should refuse')
        self.assertNotIn('Traceback', said)
        self.assertNotIn('Internal error', said)
        return said

    # -- scene --

    def new_source(self, co, tris, name: str = 'Head'):
        obj = assets.to_object(name, co, tris)
        self.pick_source(obj)
        return obj

    def head(self, name: str = 'Head', level: int = 3):
        return assets.to_object(name, *assets.sphere(level))

    def fix(self, method: str = 'AUTO'):
        """Press Fix and return the copy."""
        self.props.fix_method = method
        self.press('source_fix')
        copy = self.props.prepared
        self.assertIsNotNone(copy, 'Fix left no copy in source.prepared')
        return copy

    def check(self) -> dict:
        """Press Check and return the report."""
        self.press('source_check')
        report = self.api.health(self.ctx)
        self.assertIsInstance(report, dict, 'health() has no report after Check')
        self.assertEqual(HEALTH_KEYS - set(report), set(), 'missing health keys')
        return report

    def hand_made_copy(self, source, name: str = 'Copy'):
        """A fixed copy as ARCH 9.1 describes it, for tests that do not need Fix."""
        copy = assets.to_object(name, *assets.sphere(2))
        copy.retopro.role, copy.retopro.source = 'PREPARED', source
        copy['retopro_source_key'] = self.api.source_key(self.ctx, refresh=True)
        copy['retopro_copy_key'] = self.bridge.fingerprint(self.ctx, copy)
        self.props.prepared = copy
        return copy

    def shape(self, obj) -> SimpleNamespace:
        return topology(*self.bridge.world_triangles(self.ctx, obj))

    @staticmethod
    def edit(obj, amount: float = .05) -> None:
        """What a sculpt stroke does: move a vertex."""
        obj.data.vertices[0].co.z += amount
        obj.data.update()

    def activate(self, *selected, active=None) -> None:
        for obj in self.ctx.view_layer.objects:
            obj.select_set(obj in selected)
        self.ctx.view_layer.objects.active = active
        self.ctx.view_layer.update()

    def copies(self) -> list:
        return [o for o in bpy.data.objects if o.retopro.role == 'PREPARED']

    @contextlib.contextmanager
    def nothing_slow(self):
        """Fails when the block reads a mesh through the core, which draw and blocker must not do."""
        with contextlib.ExitStack() as stack:
            for name in ('fingerprint', 'world_triangles', 'flatten', 'mesh_hash'):
                stack.enter_context(mock.patch.object(self.bridge, name, side_effect=AssertionError(
                    f'{name} was called while drawing')))
            yield

    def screen(self) -> str:
        """All text of the wizard panel, with 1,234 as 1234."""
        with self.nothing_slow():
            text = screen_text(self.draw_wizard())
        return re.sub("(?<=\\d)[,.'\u2019\u00a0\u202f ](?=\\d{3}(?!\\d))", '', text)


class Interface(SourceSpec):
    """Names, arguments, defaults."""

    def test_operators(self):
        """ARCH 7.3, A2 row, and ARCH 4 (class names): four operators without arguments."""
        for name in ('source_use_selected', 'source_check', 'source_fix', 'source_discard_fix'):
            with self.subTest(name):
                self.assertTrue(hasattr(bpy.types, f'RETOPRO_OT_{name}'))
                rna = getattr(bpy.ops.retopro, name).get_rna_type()
                self.assertEqual([p.identifier for p in rna.properties if p.identifier != 'rna_type'], [])

    def test_operators_that_change_the_scene_can_be_undone(self):
        """ARCH 5.1: the settings are saved with the file and undoable."""
        for name in ('source_use_selected', 'source_fix', 'source_discard_fix'):
            with self.subTest(name):
                self.assertIn('UNDO', getattr(bpy.types, f'RETOPRO_OT_{name}').bl_options)

    def test_api_without_a_source(self):
        """ARCH 9.1: every function has a neutral answer when nothing is picked."""
        for refresh in (False, True):
            self.assertEqual(self.api.prepared_state(self.ctx, refresh=refresh), '')
            self.assertEqual(self.api.source_key(self.ctx, refresh=refresh), '')
            self.assertEqual(self.api.input_key(self.ctx, refresh=refresh), '')
        self.assertIsNone(self.api.get_source(self.ctx))
        self.assertIsNone(self.api.get_engine_input(self.ctx))
        self.assertIsNone(self.api.health(self.ctx))

    def test_refresh_is_keyword_only(self):
        """ARCH 9.1: `*, refresh: bool = False`."""
        for name in ('prepared_state', 'source_key', 'input_key'):
            with self.subTest(name), self.assertRaises(TypeError):
                getattr(self.api, name)(self.ctx, True)

    def test_settings(self):
        """ARCH 5.1, table .source: types, defaults and ranges."""
        props = self.props
        self.assertEqual((props.object, props.prepared, props.use_prepared, props.preset, props.fix_method,
                          props.voxel_resolution, props.health_json, props.health_key),
                         (None, None, True, 'CUSTOM', 'AUTO', 300, '', ''))
        rna = props.bl_rna.properties
        self.assertEqual({e.identifier for e in rna['preset'].enum_items}, {'CUSTOM', 'ORGANIC', 'HARD_SURFACE'})
        self.assertEqual({e.identifier for e in rna['fix_method'].enum_items}, {'AUTO', 'CLEAN', 'VOXEL'})
        self.assertEqual((rna['voxel_resolution'].hard_min, rna['voxel_resolution'].hard_max), (50, 1000))

    def test_preset_names(self):
        """PLAN 3, Source: "Choose a preset: Organic, Hard Surface or Custom"."""
        names = {e.name for e in self.props.bl_rna.properties['preset'].enum_items}
        self.assertEqual(names, {'Organic', 'Hard Surface', 'Custom'})

    def test_object_field_offers_only_meshes_of_the_user(self):
        """ARCH 5.1: `object` is a mesh with role NONE. ARCH 4: the role keeps our objects out of the source picker."""
        field = addon_module('source.props').SettingsPG.__annotations__['object']
        offers = field.keywords['poll']
        head = self.head()
        self.assertTrue(offers(self.props, head))
        for role in ('LOW', 'PREPARED', 'GUIDES'):
            head.retopro.role = role
            self.assertFalse(offers(self.props, head), role)
        self.assertFalse(offers(self.props, bpy.data.objects.new('Empty', None)))
        self.assertFalse(offers(self.props, bpy.data.objects.new('Lamp', bpy.data.lights.new('Lamp', 'POINT'))))

    def test_step(self):
        """ARCH 6.8: STEP is the first StepDef; leave does nothing and stale is always '' (7.2, 6.8)."""
        self.assertIsInstance(self.step, addon_module('core.steps').StepDef)
        self.assertIs(addon_module('core.steps').steps()[0], self.step)
        self.assertEqual(self.step.id, 'SOURCE')
        for text in (self.step.label, self.step.title, self.step.hint):
            self.assertTrue(text)
        self.assertEqual(self.step.stale(self.ctx), '')
        head = self.new_source(*assets.sphere(3))
        self.hand_made_copy(head)
        self.edit(head)
        self.api.source_key(self.ctx, refresh=True)
        self.assertEqual(self.step.stale(self.ctx), '')
        with self.assert_source_untouched(head):
            self.step.leave(self.ctx)
        self.assertEqual(self.api.get_source(self.ctx), head)


class Picking(SourceSpec):
    """Use Selected, the object field, and what a new source clears."""

    def test_use_selected(self):
        """PLAN 3, Source: "Pick the high-res mesh (Use Selected)"."""
        head, other = self.head(), self.head('Other')
        self.activate(head, active=head)
        with self.assert_source_untouched(head), self.assert_preferences_untouched():
            self.press('source_use_selected')
        self.assertEqual(self.api.get_source(self.ctx), head)
        self.activate(other, active=other)
        self.press('source_use_selected')
        self.assertEqual(self.api.get_source(self.ctx), other)

    def test_use_selected_takes_the_active_one_of_several(self):
        """PLAN 3, Source: with several meshes selected the active one is meant, as everywhere in Blender."""
        head, other = self.head(), self.head('Other')
        self.activate(head, other, active=other)
        self.press('source_use_selected')
        self.assertEqual(self.api.get_source(self.ctx), other)

    def test_use_selected_refuses_what_is_no_source(self):
        """ARCH 5.1 and 4: only meshes with role NONE. ARCH 1 rule 8: a message, no traceback. The old source stays."""
        head = self.new_source(*assets.sphere(2))
        empty = bpy.data.objects.new('Empty', None)
        self.ctx.scene.collection.objects.link(empty)
        ours = self.head('Ours', 1)
        for role, obj in (('NONE', empty), ('LOW', ours), ('PREPARED', ours), ('GUIDES', ours)):
            with self.subTest(obj.name, role=role):
                obj.retopro.role = role
                self.activate(obj, active=obj)
                self.refused('source_use_selected')
                self.assertEqual(self.api.get_source(self.ctx), head)
        with self.subTest('nothing selected'):
            self.activate()
            self.refused('source_use_selected')
            self.assertEqual(self.api.get_source(self.ctx), head)

    def test_use_selected_after_the_source_was_deleted(self):
        """ARCH 7.2 and 5.3: "The source was deleted. Pick a high-res mesh", and picking one unlocks Next again."""
        head, other = self.new_source(*assets.sphere(2)), self.head('Other')
        name = self.hand_made_copy(head).name
        self.delete_like_user(head)
        self.assertEqual(self.step.blocker(self.ctx), DELETED)
        self.activate(other, active=other)
        self.press('source_use_selected')
        self.assertEqual((self.api.get_source(self.ctx), self.step.blocker(self.ctx)), (other, ''))
        self.assertNotIn(name, bpy.data.objects, 'the copy of the deleted source must go as well')

    def another_source(self, pick) -> None:
        first = self.new_source(*dirty_without_fin(), 'First')
        copy = self.fix()
        name = copy.name
        self.check()
        self.settings.wizard.furthest = 5
        other = self.head('Other')
        pick(other)
        self.assertEqual(self.api.get_source(self.ctx), other)
        self.assertEqual(self.api.get_engine_input(self.ctx), other, 'Generate would remesh the previous sculpt')
        self.assertIsNone(self.props.prepared)
        self.assertNotIn(name, bpy.data.objects, 'the old copy is ours and must go')
        # AMBIGUOUS: 9.1 clears the health data and wants both ways of picking to behave the same. It does not say whether
        # Use Selected may check the new source at once. Read literally, there is no report until Check is pressed.
        self.assertEqual((self.props.health_json, self.props.health_key), ('', ''))
        self.assertIsNone(self.api.health(self.ctx))
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.settings.wizard.furthest, 0)
        self.assertIn(first.name, self.ctx.scene.objects)

    def test_another_source_by_the_object_field(self):
        """ARCH 13 A2 Verify, and 9.1 "Picking another source": fix A, pick B, the copy is gone and B is the input."""
        self.another_source(self.pick_source)

    def test_another_source_by_use_selected(self):
        """ARCH 13 A2 Verify, and 9.1: the object field and Use Selected behave the same."""
        def pick(obj):
            self.activate(obj, active=obj)
            self.press('source_use_selected')
        self.another_source(pick)

    def test_another_source_with_a_copy_made_by_hand(self):
        """ARCH 9.1 "Picking another source", without Fix: copy and health data go, furthest is SOURCE."""
        head = self.new_source(*assets.sphere(2))
        name = self.hand_made_copy(head).name
        self.props.health_json, self.props.health_key = '{"holes": 1}', self.api.source_key(self.ctx)
        self.settings.wizard.furthest = 5
        other = self.head('Other')
        self.pick_source(other)
        self.assertNotIn(name, bpy.data.objects)
        self.assertEqual((self.props.prepared, self.props.health_json, self.props.health_key,
                          self.settings.wizard.furthest), (None, '', '', 0))
        self.assertEqual(self.api.get_engine_input(self.ctx), other)

    def test_a_duplicate_of_the_copy_belongs_to_the_user(self):
        """ARCH 4: an object that is not linked belongs to the user, although Shift-D copied role and source."""
        head = self.new_source(*assets.sphere(2))
        copy = self.hand_made_copy(head)
        backup = copy.copy()
        backup.data = copy.data.copy()
        backup.name = 'Backup'
        self.ctx.scene.collection.objects.link(backup)
        self.pick_source(self.head('Other'))
        self.assertIn('Backup', self.ctx.scene.objects)

    def test_the_same_source_again_changes_nothing(self):
        """ARCH 9.1: the callback does nothing when the copy already belongs to the newly set object."""
        head = self.new_source(*assets.sphere(2))
        copy = self.hand_made_copy(head)
        self.settings.wizard.furthest = 4
        self.pick_source(head)
        self.assertEqual((self.props.prepared, self.settings.wizard.furthest), (copy, 4))

    def test_use_selected_with_the_present_source(self):
        """ARCH 9.1: Use Selected does not assign an object that is the source already, so nothing is forgotten."""
        head = self.new_source(*assets.sphere(2))
        self.props.health_json, self.props.health_key = '{"holes": 1}', self.api.source_key(self.ctx, refresh=True)
        self.settings.wizard.furthest = 4
        self.activate(head, active=head)
        # AMBIGUOUS: as in another_source, a new check at this moment is not described, so the stored report should stay.
        _, said = self.call('source_use_selected')
        self.assertNotIn('Traceback', said)
        self.assertEqual((self.api.get_source(self.ctx), self.props.health_json, self.settings.wizard.furthest),
                         (head, '{"holes": 1}', 4))

    def test_clearing_the_field(self):
        """ARCH 9.6 step 4: `source.object = None` deletes the fixed copy and clears the health data."""
        head = self.new_source(*assets.sphere(2))
        name = self.hand_made_copy(head).name
        self.props.health_json, self.props.health_key = '{"holes": 1}', self.api.source_key(self.ctx)
        self.pick_source(None)
        self.assertNotIn(name, bpy.data.objects)
        self.assertEqual((self.props.prepared, self.props.health_json, self.props.health_key), (None, '', ''))
        self.assertIsNone(self.api.get_source(self.ctx))
        self.assertEqual(self.step.blocker(self.ctx), PICK)
        self.assertIn('Head', self.ctx.scene.objects)

    def test_the_old_retopo_stays_with_its_source(self):
        """ARCH 5.1 `.links`: one item per source. Picking another one and coming back finds the retopo again."""
        head = self.new_source(*assets.sphere(3))
        low = self.make_low(head, quads=100, uv=False)
        self.pick_source(self.head('Other'))
        self.assertIsNone(addon_module('core.scene').find_low(self.ctx))
        self.pick_source(head)
        self.assertEqual(addon_module('core.scene').find_low(self.ctx), low)

    def test_preset_calls_apply_preset_once(self):
        """ARCH 13 A2 Verify, and 9.2: the update callback calls generate_api.apply_preset and does nothing else."""
        head = self.new_source(*assets.sphere(2))
        copy = self.hand_made_copy(head)
        self.settings.wizard.furthest = 3
        for preset in ('ORGANIC', 'HARD_SURFACE'):
            with mock.patch.object(addon_module('generate.api'), 'apply_preset') as apply:
                self.props.preset = preset
            self.assertEqual(apply.call_count, 1)
            given = [*apply.call_args.args[1:], *apply.call_args.kwargs.values()]
            self.assertIn(preset, given)
        self.assertEqual((self.props.object, self.props.prepared, self.settings.wizard.furthest), (head, copy, 3))


class Keys(SourceSpec):
    """prepared_state, source_key, input_key, get_engine_input with a copy made by hand."""

    def setUp(self):
        super().setUp()
        self.source = self.new_source(*assets.sphere(3))

    def test_before_the_first_refresh(self):
        """ARCH 9.1: the key is '' and means "not known"; prepared_state and health then trust what is stored."""
        self.assertEqual(self.api.source_key(self.ctx), '')
        self.assertEqual(self.api.input_key(self.ctx), '')
        copy = self.head('Copy', 2)
        copy.retopro.role, copy.retopro.source, copy['retopro_source_key'] = 'PREPARED', self.source, 'old'
        self.props.prepared = copy
        self.props.health_json, self.props.health_key = '{"holes": 1}', 'old'
        self.assertEqual(self.api.prepared_state(self.ctx), 'OK')
        self.assertEqual(self.api.health(self.ctx), {'holes': 1})
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'STALE')
        self.assertIsNone(self.api.health(self.ctx))

    def test_source_key(self):
        """ARCH 9.1: the fingerprint of the source; without refresh the last computed value."""
        key = self.api.source_key(self.ctx, refresh=True)
        self.assertEqual(key, self.bridge.fingerprint(self.ctx, self.source))
        self.assertEqual(self.api.source_key(self.ctx), key)
        self.edit(self.source)
        self.assertEqual(self.api.source_key(self.ctx), key, 'nothing asked for a refresh')
        self.assertNotEqual(self.api.source_key(self.ctx, refresh=True), key)

    def test_moving_is_no_change(self):
        """ARCH 6.4: the fingerprint is taken in local space. ARCH 13 A2: moved after Fix, the copy stays OK."""
        copy = self.hand_made_copy(self.source)
        self.source.location, self.source.scale = (3, 1, 2), (2, 2, 2)
        self.ctx.view_layer.update()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertEqual(self.api.get_engine_input(self.ctx), copy)

    def test_input_key(self):
        """ARCH 9.1: the same as source_key, plus the key of the copy when the engine gets the copy."""
        key = self.api.source_key(self.ctx, refresh=True)
        self.assertEqual(self.api.input_key(self.ctx, refresh=True), key)
        copy = self.hand_made_copy(self.source)
        with_copy = self.api.input_key(self.ctx, refresh=True)
        self.assertNotEqual(with_copy, key)
        copy['retopro_copy_key'] = 'another'
        self.assertNotIn(self.api.input_key(self.ctx, refresh=True), (key, with_copy))
        self.props.use_prepared = False
        self.assertEqual(self.api.input_key(self.ctx, refresh=True), key)
        self.props.use_prepared = True
        self.edit(self.source)
        changed = self.api.input_key(self.ctx, refresh=True)
        self.assertEqual(changed, self.api.source_key(self.ctx), 'a stale copy is not given to the engine')
        self.assertNotEqual(changed, key)

    def test_no_usable_copy(self):
        """ARCH 9.1: '' when use_prepared is off, the copy is not alive, or it belongs to another source."""
        copy = self.hand_made_copy(self.source)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.props.use_prepared = False
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), self.source)
        self.props.use_prepared = True
        copy.retopro.source = self.head('Other', 1)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), self.source)
        copy.retopro.source = self.source
        self.delete_like_user(copy)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), self.source)

    def test_deleted_source(self):
        """ARCH 5.3 and 9.1: a deleted source is not returned, although the pointer still holds it."""
        self.hand_made_copy(self.source)
        self.props.health_json, self.props.health_key = '{"holes": 1}', self.api.source_key(self.ctx)
        self.delete_like_user(self.source)
        self.assertIsNotNone(self.props.object, 'the pointer keeps it alive: this test would prove nothing')
        self.assertIsNone(self.api.get_source(self.ctx))
        self.assertIsNone(self.api.get_engine_input(self.ctx))
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertIsNone(self.api.health(self.ctx))

    def test_get_source_is_the_original(self):
        """ARCH 9.1: guides are drawn on, and maps are baked from, the original, also with a valid copy."""
        self.hand_made_copy(self.source)
        self.assertEqual(self.api.get_source(self.ctx), self.source)


class Health(SourceSpec):
    """Check."""

    def test_clean_mesh(self):
        """ARCH 9.1, health keys, on a closed sphere with nothing wrong."""
        co, tris = assets.sphere(4)
        self.new_source(co, tris)
        report = self.check()
        wanted = dict(vertices=2562, triangles=5120, boundary_edges=0, holes=0, nonmanifold_edges=0, flipped_edges=0,
                      islands=1, small_islands=0, loose_vertices=0, degenerate=0, has_scale=False, has_shape_keys=False,
                      ok=True)
        self.assertEqual({k: report[k] for k in wanted}, wanted)
        self.assertAlmostEqual(report['area'], topology(co, tris).area, delta=1e-3)

    def test_all_defects_of_dirty_are_found(self):
        """ARCH 13 A2 Verify: "all defects of `dirty` are found"; the defects are those of the asset's description."""
        self.new_source(*assets.dirty())
        report = self.check()
        # AMBIGUOUS: whether the check welds first is not said. Welded there are 2 holes and 2 islands; unwelded, the
        # patch adds to both. These bounds hold either way.
        self.assertGreaterEqual(report['holes'], 2)
        self.assertGreaterEqual(report['boundary_edges'], 6 + 3)
        # There is no health key for repeated faces; they show up here, because their edges have more than two faces.
        self.assertGreaterEqual(report['nonmanifold_edges'], 1)
        self.assertGreaterEqual(report['flipped_edges'], 1)
        self.assertGreaterEqual(report['islands'], 2)
        # AMBIGUOUS: no size is given for "small". This island has 80 of 5200 triangles and 0.25% of the area.
        self.assertGreaterEqual(report['small_islands'], 1)
        self.assertEqual(report['loose_vertices'], 2)
        self.assertGreaterEqual(report['degenerate'], 1)
        self.assertIs(report['ok'], False)

    def test_single_defects(self):
        """ARCH 9.1, health keys: exact numbers on meshes with one known defect each."""
        co, tris = assets.sphere(4)
        a, b, _ = tris[0]
        n = len(co)
        turned = tris.copy()
        turned[0] = turned[0][::-1]
        holes = np.delete(tris, [0, int(np.argmin(co[tris].mean(1) @ co[a]))], 0)         # one triangle on each side
        cases = {
            'two holes': (co, holes, dict(holes=2, boundary_edges=6, nonmanifold_edges=0, triangles=5118, islands=1)),
            'a turned face': (co, turned, dict(flipped_edges=3, boundary_edges=0, holes=0, nonmanifold_edges=0)),
            'a fin': (np.vstack([co, co[a] * 1.3]), np.vstack([tris, (a, b, n)]),
                      dict(nonmanifold_edges=1, boundary_edges=2, triangles=5121)),
            'loose vertices': (np.vstack([co, [(2, 0, 0)] * 3]), tris,
                               dict(loose_vertices=3, vertices=n + 3, islands=1, triangles=5120)),
            'a face without area': (np.vstack([co, [(2, 0, 0), (2.5, 0, 0), (3, 0, 0)]]),
                                    np.vstack([tris, (n, n + 1, n + 2)]), dict(degenerate=1, loose_vertices=0))}
        for name, (points, faces, wanted) in cases.items():
            with self.subTest(name):
                self.new_source(points, faces, name)
                report = self.check()
                self.assertEqual({k: report[k] for k in wanted}, wanted)
                self.assertIs(report['ok'], False)

    def test_opening(self):
        """PLAN 3, Source: the health check shows holes. The bowl has one, with 160 edges."""
        self.new_source(*assets.bowl())
        report = self.check()
        self.assertEqual((report['holes'], report['boundary_edges'], report['islands']), (1, 160, 1))
        # AMBIGUOUS: `ok` is not defined. PLAN lists holes first among the things the check looks for.
        self.assertIs(report['ok'], False)

    def test_islands(self):
        """PLAN 3, Source: loose pieces. `two_spheres` has two parts (ARCH 12.2)."""
        self.new_source(*assets.two_spheres())
        report = self.check()
        self.assertEqual((report['islands'], report['holes'], report['loose_vertices']), (2, 0, 0))

    def test_quads_are_counted_as_triangles(self):
        """PLAN 3, Source: a triangle count, also for a mesh of quads."""
        bpy.ops.mesh.primitive_cube_add()
        self.pick_source(self.ctx.object)
        report = self.check()
        self.assertEqual((report['vertices'], report['triangles'], report['boundary_edges'], report['ok']),
                         (8, 12, 0, True))

    def test_scale_and_shape_keys(self):
        """ARCH 9.1: `has_scale` is non-uniform or negative scale."""
        head = self.new_source(*assets.sphere(2))
        for scale, wanted in (((1, 1, 1), False), ((2, 2, 2), False), ((1, 2, 1), True), ((-1, 1, 1), True),
                              ((-1, -1, -1), True)):
            with self.subTest(scale=scale):
                head.scale = scale
                self.ctx.view_layer.update()
                self.assertEqual(bool(self.check()['has_scale']), wanted)
        head.scale = (1, 1, 1)
        head.shape_key_add(name='Basis')
        head.shape_key_add(name='Smile')
        self.assertTrue(self.check()['has_shape_keys'])

    def test_area_is_in_world_units(self):
        """Contract 3: everything measured for the engine is in world space."""
        # AMBIGUOUS: ARCH 9.1 does not name the space of `area`. World space is what the quad size is computed from.
        head = self.new_source(*assets.sphere(4))
        head.scale = (2, 2, 2)
        self.ctx.view_layer.update()
        self.assertAlmostEqual(self.check()['area'], 4 * topology(*assets.sphere(4)).area, delta=.01)

    def test_modifiers_are_included(self):
        """ARCH 6.4: the evaluated object is read, because that is what the engine gets."""
        head = self.new_source(*assets.sphere(2))
        head.modifiers.new('Subdivision', 'SUBSURF').levels = 1
        with self.assert_source_untouched(head):
            report = self.check()
        self.assertEqual(report['triangles'], 320 * 3 * 2)

    def multires_cube(self):
        bpy.ops.mesh.primitive_cube_add()
        cube = self.ctx.object
        modifier = cube.modifiers.new('Multires', 'MULTIRES')
        for _ in range(3):
            bpy.ops.object.multires_subdivide(modifier=modifier.name)
        modifier.levels = 1
        self.pick_source(cube)
        return cube, modifier

    def test_multires_level_is_restored(self):
        """ARCH 13 A2 Verify, and 6.4: read at total_levels, and the viewport level is as before."""
        cube, modifier = self.multires_cube()
        with self.assert_source_untouched(cube):
            report = self.check()
        self.assertEqual((report['triangles'], modifier.levels), (6 * 64 * 2, 1))
        with self.assert_source_untouched(cube):
            copy = self.fix('CLEAN')
        self.assertEqual(modifier.levels, 1)
        self.assertEqual(self.shape(copy).triangles, 6 * 64 * 2)

    def test_source_and_preferences_are_untouched(self):
        """PLAN 6 and ARCH 12.6: the original mesh and the preferences are never modified."""
        head = self.new_source(*assets.dirty())
        head.data.materials.append(bpy.data.materials.new('Skin'))
        with self.assert_source_untouched(head), self.assert_preferences_untouched():
            self.check()
        self.assertEqual(self.copies(), [], 'Check only looks')

    def test_cache(self):
        """ARCH 5.1 `health_json`, `health_key`, and 9.1: the report is stored with the fingerprint it belongs to."""
        head = self.new_source(*assets.sphere(3))
        self.assertIsNone(self.api.health(self.ctx), 'never checked')
        report = self.check()
        self.assertEqual(json.loads(self.props.health_json), report)
        self.assertEqual(self.props.health_key, self.bridge.fingerprint(self.ctx, head))
        self.assertEqual(self.api.source_key(self.ctx), self.props.health_key)

    def test_a_changed_mesh_invalidates_the_cache(self):
        """ARCH 13 A2 Verify: "a changed mesh invalidates the health cache"."""
        head = self.new_source(*assets.sphere(3))
        self.check()
        self.edit(head)
        self.api.source_key(self.ctx, refresh=True)
        self.assertIsNone(self.api.health(self.ctx))
        self.check()
        head.modifiers.new('Subdivision', 'SUBSURF')
        self.api.source_key(self.ctx, refresh=True)
        self.assertIsNone(self.api.health(self.ctx), 'a modifier changes the shape as well')

    def test_the_report_survives_saving(self):
        """ARCH 5.1 (saved with the file) and 9.1 (after loading, the stored report is trusted)."""
        self.new_source(*assets.bowl(40, 20))
        report, path = self.check(), self.tmp('health.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.api.source_key(self.ctx), '')
        self.assertEqual(self.api.health(self.ctx), report)
        self.step.enter(self.ctx)
        self.assertEqual(self.api.health(self.ctx), report, 'the mesh is still the same')

    def test_a_million_triangles_in_two_seconds(self):
        """ARCH 13 A2 Verify: "1M triangles checked in under 2 s"."""
        head = self.new_source(*assets.cube(289))
        self.assertGreater(len(head.data.polygons), 1_000_000)
        seconds = []
        for _ in range(3):                     # the best of three, because other programs run beside the tests
            self.edit(head, .001)              # so that no cached report can help
            begin = time.perf_counter()
            self.press('source_check')
            seconds.append(time.perf_counter() - begin)
        self.assertEqual(self.api.health(self.ctx)['triangles'], len(head.data.polygons))
        self.assertLess(min(seconds), 2.0)

    def test_what_cannot_be_checked(self):
        """ARCH 1 rule 8 and 7.2: no source, a deleted one and an empty mesh give a message and no report."""
        self.refused('source_check')
        self.new_source(np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int32), 'Nothing')
        self.refused('source_check')
        self.assertIsNone(self.api.health(self.ctx))
        head = self.new_source(*assets.sphere(2))
        self.delete_like_user(head)
        self.refused('source_check')
        self.assertIsNone(self.api.health(self.ctx))


class Fix(SourceSpec):
    """Fix and Discard Fix."""

    def test_the_copy(self):
        """ARCH 4 and 9.1: name, role, source, hidden, no materials, parented with an identity local transform."""
        head = self.new_source(*dirty_without_fin())
        head.data.materials.append(bpy.data.materials.new('Skin'))
        head.location, head.rotation_euler, head.scale = (1, 2, 3), (.3, .2, .1), (1, 2, 1.5)
        folder = bpy.data.collections.new('Sculpts')
        self.ctx.scene.collection.children.link(folder)
        folder.objects.link(head)
        self.ctx.scene.collection.objects.unlink(head)
        self.ctx.view_layer.update()
        with self.assert_source_untouched(head), self.assert_preferences_untouched():
            copy = self.fix()
        self.assertEqual(copy.name, 'Head_retopro_fixed')
        self.assertNotEqual(copy.data, head.data)
        self.assertEqual((copy.retopro.role, copy.retopro.source), ('PREPARED', head))
        self.assertIn(copy.name, self.ctx.scene.objects)
        self.assertEqual(list(copy.users_collection), [folder], 'it goes into the first collection of the source')
        self.assertTrue(copy.hide_get(), 'the copy is hidden')
        self.assertEqual([m for m in copy.data.materials if m], [])
        self.assertEqual(len(copy.modifiers), 0)
        self.assertEqual(copy.parent, head)
        np.testing.assert_allclose(np.array(copy.matrix_local), np.eye(4), atol=1e-6)
        np.testing.assert_allclose(np.array(copy.matrix_world), np.array(head.matrix_world), atol=1e-5)
        self.assertEqual(copy['retopro_source_key'], self.bridge.fingerprint(self.ctx, head))
        self.assertEqual(copy['retopro_copy_key'], self.bridge.fingerprint(self.ctx, copy))

    def test_the_engine_gets_the_copy(self):
        """ARCH 9.1: prepared_state is OK, get_engine_input is the copy, get_source still the original."""
        head = self.new_source(*dirty_without_fin())
        copy = self.fix()
        for refresh in (False, True):
            self.assertEqual(self.api.prepared_state(self.ctx, refresh=refresh), 'OK')
        self.assertEqual((self.api.get_engine_input(self.ctx), self.api.get_source(self.ctx)), (copy, head))
        self.assertNotEqual(self.api.input_key(self.ctx, refresh=True), self.api.source_key(self.ctx))
        self.props.use_prepared = False
        self.assertEqual(self.api.get_engine_input(self.ctx), head)

    def test_all_defects_of_dirty_are_fixed(self):
        """ARCH 13 A2 Verify: "all defects of `dirty` are found and fixed", with one click (PLAN 3)."""
        head = self.new_source(*assets.dirty())
        with self.assert_source_untouched(head):
            fixed = self.shape(self.fix())
        self.assertEqual(self.props.fix_method, 'AUTO')
        self.assertEqual((fixed.boundary, fixed.nonmanifold, fixed.flipped, fixed.loose, fixed.repeated),
                         (0, 0, 0, 0, 0))
        # AMBIGUOUS: Blender's Remesh modifier, which 9.1 prescribes for this mesh, makes a few faces without area of
        # its own (2 when this was written). They are not the defect of `dirty`, and the engine drops them. test_clean
        # asks for none.
        self.assertLess(fixed.degenerate / fixed.triangles, 1e-4)
        self.assertGreater(fixed.volume, 0, 'normals point outward')
        # AMBIGUOUS: the small island is one of the defects of `dirty`, but no step of Fix in 9.1 removes islands. So it
        # may stay; the unwelded patch must not count as a third part.
        self.assertLessEqual(fixed.islands, 2)

    def test_clean(self):
        """ARCH 9.1 CLEAN: weld, remove degenerate, duplicate, loose geometry, consistent normals, fill holes."""
        co, tris = dirty_without_fin()
        self.new_source(co, tris)
        for method in ('CLEAN', 'AUTO'):       # AUTO goes on to VOXEL only when non-manifold edges remain
            with self.subTest(method):
                copy = self.fix(method)
                fixed = self.shape(copy)
                self.assertEqual((fixed.boundary, fixed.nonmanifold, fixed.flipped, fixed.loose, fixed.degenerate,
                                  fixed.repeated, fixed.islands), (0,) * 6 + (1,))
                self.assertGreater(fixed.volume, 0, 'normals point outward')
                points = self.bridge.world_triangles(self.ctx, copy)[0]
                self.assertGreater(kept(co[np.unique(tris)], points), .99, 'CLEAN keeps the good vertices')

    def test_auto_goes_on_to_voxel(self):
        """ARCH 9.1 AUTO: CLEAN, then VOXEL if non-manifold edges remain. The fin of `dirty` is such a case."""
        co, tris = assets.dirty()
        self.new_source(co, tris)
        clean = self.fix('CLEAN')
        self.assertGreater(kept(co[np.unique(tris)], self.bridge.world_triangles(self.ctx, clean)[0]), .95,
                           'CLEAN alone never rebuilds the surface')
        if not self.shape(clean).nonmanifold:
            self.fail('CLEAN is not described as removing fins, so a non-manifold edge should remain')
        points = self.bridge.world_triangles(self.ctx, self.fix('AUTO'))[0]
        self.assertLess(kept(co[np.unique(tris)], points), .5, 'AUTO should have rebuilt the surface')

    def test_holes_up_to_30_edges_are_filled(self):
        """ARCH 9.1 CLEAN: "fill holes of up to 30 edges"."""
        for edges, left in ((30, 0), (31, 31)):
            with self.subTest(edges=edges):
                self.new_source(*assets.bowl(edges, 20), f'Bowl{edges}')
                self.assertEqual(self.shape(self.fix('CLEAN')).boundary, left)

    def test_a_real_opening_stays_open(self):
        """ARCH 9.1 AUTO and CLEAN: the 160 edges of the bowl are more than 30, and nothing calls for VOXEL."""
        self.new_source(*assets.bowl())
        self.assertEqual(self.shape(self.fix()).boundary, 160)

    def test_weld_distance(self):
        """ARCH 9.1 CLEAN: weld at 1e-6 * diagonal. The seam has 80 edges, so hole filling cannot help."""
        diagonal = 2 * 3 ** .5
        for share, parts in ((.5e-6, 1), (2e-5, 2)):
            with self.subTest(gap=share):
                self.new_source(*split_box(share * diagonal), f'Box{parts}')
                self.assertEqual(self.shape(bpy.data.objects[f'Box{parts}']).islands, 2, 'the test mesh is wrong')
                fixed = self.shape(self.fix('CLEAN'))
                self.assertEqual((fixed.islands, fixed.boundary > 0), (parts, parts == 2))

    def test_voxel(self):
        """ARCH 9.1 VOXEL: Remesh modifier with voxel size = longest side / voxel_resolution."""
        co, tris = assets.capsule()            # 4 long, 1 wide
        head = self.new_source(co, tris)
        for resolution in (50, 100):
            with self.subTest(resolution=resolution):
                self.props.voxel_resolution = resolution
                with self.assert_source_untouched(head):
                    fixed = self.shape(self.fix('VOXEL'))
                reference = assets.to_object('Reference', co, tris)
                modifier = reference.modifiers.new('Remesh', 'REMESH')
                modifier.mode, modifier.voxel_size = 'VOXEL', 4 / resolution
                self.ctx.view_layer.update()
                wanted = self.shape(reference)
                self.assertAlmostEqual(fixed.triangles / wanted.triangles, 1, delta=.1)
                self.assertEqual((fixed.boundary, fixed.nonmanifold), (0, 0))
                self.assertAlmostEqual(fixed.volume / topology(co, tris).volume, 1, delta=.1)

    def test_the_copy_is_flattened(self):
        """ARCH 9.1: "always on a flattened copy": modifiers and shape keys are applied."""
        head = self.new_source(*assets.sphere(2))
        head.shape_key_add(name='Basis')
        key = head.shape_key_add(name='Big')
        for point in key.data:
            point.co *= 2
        key.value = 1
        head.modifiers.new('Subdivision', 'SUBSURF').levels = 1
        self.ctx.view_layer.update()
        with self.assert_source_untouched(head):
            copy = self.fix('CLEAN')
        self.assertIsNone(copy.data.shape_keys)
        self.assertEqual(len(copy.modifiers), 0)
        fixed, wanted = self.shape(copy), self.shape(head)
        self.assertEqual(fixed.triangles, wanted.triangles)
        self.assertAlmostEqual(fixed.volume / wanted.volume, 1, delta=1e-3)

    def test_the_copy_lies_on_a_transformed_source(self):
        """ARCH 9.1: identity local transform, so both have the same world shape, also mirrored and unevenly scaled."""
        co, tris = assets.blob(4)
        head = self.new_source(co, tris)
        head.matrix_world = Matrix.LocRotScale(
            (3, -2, 1), Matrix.Rotation(.7, 3, (1, 2, 3)).to_quaternion(), (-1, 2, .5))
        self.ctx.view_layer.update()
        copy = self.fix('CLEAN')
        wanted = self.bridge.world_triangles(self.ctx, head)[0]
        points = self.bridge.world_triangles(self.ctx, copy)[0]
        np.testing.assert_allclose((points.min(0), points.max(0)), (wanted.min(0), wanted.max(0)), atol=1e-4)
        self.assertGreater(self.shape(copy).volume, 0, 'normals point outward')

    def test_the_copy_follows(self):
        """ARCH 13 A2 Verify: "Move A after Fix: the copy follows and stays OK"."""
        head = self.new_source(*dirty_without_fin())
        copy = self.fix()
        head.location, head.rotation_euler = (5, 0, 1), (0, 1, 0)
        self.ctx.view_layer.update()
        np.testing.assert_allclose(np.array(copy.matrix_world), np.array(head.matrix_world), atol=1e-5)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertEqual(self.api.get_engine_input(self.ctx), copy)

    def test_editing_the_source_makes_the_copy_stale(self):
        """ARCH 13 A2 Verify, 9.1 and 7.2: STALE, the engine input is A, the screen says so, Fix repairs it."""
        head = self.new_source(*dirty_without_fin())
        self.fix()
        self.edit(head)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'STALE')
        self.assertEqual(self.api.get_engine_input(self.ctx), head)
        self.assertIn(OUT_OF_DATE, self.screen())
        copy = self.fix()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertEqual(self.api.get_engine_input(self.ctx), copy)
        self.assertNotIn(OUT_OF_DATE, self.screen())

    def test_fixing_twice_leaves_one_copy(self):
        """ARCH 5.1: `prepared` is one object, and it belongs to the current source only."""
        self.new_source(*dirty_without_fin())
        self.fix('CLEAN')
        first = self.api.input_key(self.ctx, refresh=True)
        self.props.voxel_resolution = 50
        copy = self.fix('VOXEL')
        self.assertEqual(self.copies(), [copy])
        self.assertNotEqual(self.api.input_key(self.ctx, refresh=True), first, 'the engine gets another mesh now')

    def test_wizard_progress_is_kept(self):
        """ARCH 9.2: Fix or Discard Fix after a run only make it stale. A new source resets furthest (6.8)."""
        self.new_source(*dirty_without_fin())
        self.settings.wizard.furthest = 4
        self.fix()
        self.assertEqual(self.settings.wizard.furthest, 4)
        self.press('source_discard_fix')
        self.assertEqual(self.settings.wizard.furthest, 4)

    def test_health_describes_the_source_after_fix(self):
        """ARCH 5.1: the report belongs to the fingerprint of the source, which Fix does not change."""
        self.new_source(*assets.dirty())
        report = self.check()
        self.fix()
        self.assertEqual(self.api.health(self.ctx), report)

    def test_discard(self):
        """ARCH 7.2 and 9.1: Discard Fix deletes the copy, and the engine gets the original again."""
        head = self.new_source(*dirty_without_fin())
        name = self.fix().name
        with self.assert_source_untouched(head):
            self.press('source_discard_fix')
        self.assertIsNone(self.props.prepared)
        self.assertNotIn(name, bpy.data.objects)
        self.assertEqual(self.copies(), [])
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), head)
        self.assertEqual(self.api.input_key(self.ctx), self.api.source_key(self.ctx))

    def test_discard_spares_a_duplicate(self):
        """ARCH 4: never delete an object that is not the current one, although role and source look the same."""
        head = self.new_source(*assets.sphere(2))
        copy = self.hand_made_copy(head)
        backup = copy.copy()
        backup.name = 'Backup'
        self.ctx.scene.collection.objects.link(backup)
        self.press('source_discard_fix')
        self.assertIsNone(self.props.prepared)
        self.assertIn('Backup', self.ctx.scene.objects)

    def test_discard_without_a_copy(self):
        """ARCH 1 rule 8: nothing to discard is no reason for a traceback, and nothing else changes."""
        head = self.new_source(*assets.sphere(2))
        with self.assert_source_untouched(head):
            self.refused('source_discard_fix')
        self.assertEqual(self.api.get_source(self.ctx), head)

    def test_after_loading_a_file(self):
        """ARCH 9.1: after loading the copy is trusted until the first refresh, which finds an edited source."""
        head = self.new_source(*dirty_without_fin())
        self.fix()
        path = self.tmp('fixed.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual((self.api.source_key(self.ctx), self.api.prepared_state(self.ctx)), ('', 'OK'))
        self.assertEqual(self.api.get_engine_input(self.ctx), self.props.prepared)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertTrue(self.props.prepared.hide_get())
        head = self.api.get_source(self.ctx)
        self.edit(head)
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.api.prepared_state(self.ctx), 'OK')
        self.step.enter(self.ctx)
        self.assertEqual(self.api.prepared_state(self.ctx), 'STALE')

    def cannot_be_fixed(self) -> None:
        self.refused('source_fix')
        self.assertIsNone(self.props.prepared)
        self.assertEqual(self.copies(), [], 'a failed Fix leaves nothing behind')

    def test_what_cannot_be_fixed(self):
        """ARCH 1 rule 8, 6.4 and 7.2: no source, no faces, a zero scale axis, a deleted source: a message, no copy."""
        with self.subTest('no source'):
            self.cannot_be_fixed()
        with self.subTest('no faces'):
            self.new_source(np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int32), 'Nothing')
            self.cannot_be_fixed()
        head = self.new_source(*assets.sphere(2))
        with self.subTest('zero scale'):
            head.scale = (1, 0, 1)
            self.ctx.view_layer.update()
            self.cannot_be_fixed()
        head.scale = (1, 1, 1)
        with self.subTest('deleted'):
            self.delete_like_user(head)
            self.cannot_be_fixed()

    def test_edit_mode(self):
        """ARCH 6.4: `flatten` needs Object mode and raises JobError otherwise, so Fix has to refuse with a message."""
        head = self.new_source(*assets.sphere(2))
        self.activate(head, active=head)
        bpy.ops.object.mode_set(mode='EDIT')
        self.cannot_be_fixed()
        self.assertEqual(self.ctx.mode, 'EDIT_MESH', 'the user stays where he was')


class Screen(SourceSpec):
    """What the first screen shows and what it blocks."""

    def drawn(self, call: str, what: str) -> list:
        return [d for d in self.draw_wizard() if (d.call, d.what) == (call, what)]

    def operators(self) -> set:
        return {d.what for d in self.draw_wizard() if d.call == 'operator'}

    def test_without_a_source(self):
        """PLAN 3 and ARCH 7.2: object field and Use Selected, and Next is locked with "Pick a high-res mesh"."""
        self.assertEqual(self.step.blocker(self.ctx), PICK)
        fields = [d for d in self.draw_wizard() if d.what == 'object' and d.call in ('prop', 'prop_search')]
        self.assertTrue(fields and fields[0].enabled, 'the object field is missing')
        self.assertTrue(self.drawn('operator', 'retopro.source_use_selected'))
        self.assertIn(PICK, self.screen())
        self.refused('step_next')
        self.assertEqual(self.settings.wizard.step, 'SOURCE')

    def test_triangle_count(self):
        """PLAN 3, Source: "Shows triangle count", for a mesh of quads too."""
        self.new_source(*assets.sphere(4))
        self.assertRegex(self.screen(), r'\b5120\b')
        self.assertRegex(self.screen().lower(), 'triangle|tris')
        bpy.ops.mesh.primitive_cube_add()
        self.pick_source(self.ctx.object)
        self.assertRegex(self.screen(), r'\b12\b')

    def test_with_a_source(self):
        """PLAN 3 and ARCH 7.2, SOURCE: Fix and the preset are there; Discard Fix comes with a fixed copy."""
        head = self.new_source(*assets.sphere(2))
        self.assertTrue(self.drawn('operator', 'retopro.source_fix'))
        self.assertIn('retopro.source_check', self.operators())
        presets = [d for d in self.draw_wizard() if d.what == 'preset']
        self.assertTrue(presets, 'the preset is missing')
        self.hand_made_copy(head)
        discard = self.drawn('operator', 'retopro.source_discard_fix')
        self.assertTrue(discard and discard[0].enabled, 'Discard Fix is missing')

    def test_health_lines(self):
        """PLAN 3 (holes, non-manifold areas, loose pieces) and ARCH 7.2 (health lines with counts)."""
        co, tris = assets.sphere(4)
        drop = [0, int(np.argmin(co[tris].mean(1) @ co[tris[0, 0]]))]                 # 2 holes
        small, faces = assets.sphere(1)
        a, b, c = tris[1000]
        points = [co, *(small * .05 + (1.5 + .2 * i, 0, 0) for i in range(3)), co[a][None] * 1.3]      # 3 loose pieces
        n = len(co) + 3 * len(small)
        tris = np.vstack([np.delete(tris, drop, 0), *(faces + len(co) + i * len(small) for i in range(3)), [(a, b, n)]])
        self.new_source(np.vstack(points).astype(np.float32), tris.astype(np.int32))
        report = self.check()
        self.assertEqual((report['nonmanifold_edges'], report['islands']), (1, 4))
        text = self.screen()
        for word, counts in (('hole', {report['holes']}), ('non-?manifold', {1}),
                             ('piece|island|part', {report['islands'], report['islands'] - 1, report['small_islands']})
                             ):
            with self.subTest(word):
                self.assertRegex(text.lower(), word)
                self.assertRegex(text, r'\b(%s)\b' % '|'.join(map(str, counts)))

    def test_health_does_not_block(self):
        """ARCH 7.2: "Health warnings do not block Next"."""
        self.new_source(*assets.dirty())
        self.assertIs(self.check()['ok'], False)
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.press('step_next')
        self.assertEqual(self.settings.wizard.step, 'GUIDES')

    def test_blocker(self):
        """ARCH 7.2, SOURCE row: the three texts and ''."""
        self.new_source(np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int32), 'Nothing')
        self.assertEqual(self.step.blocker(self.ctx), NO_FACES)
        self.assertIn(NO_FACES, self.screen())
        head = self.new_source(*assets.sphere(2))
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.delete_like_user(head)
        self.assertEqual(self.step.blocker(self.ctx), DELETED)

    def test_deleted_source(self):
        """ARCH 13 A2 Verify: "Source deleted like a user would: the blocker says so", and the screen still draws."""
        head = self.new_source(*assets.sphere(2))
        self.hand_made_copy(head)
        self.press('step_next')
        self.press('step_back')
        self.assertTrue(addon_module('core.steps').reachable(self.ctx, 'GUIDES'))
        self.delete_like_user(head)
        self.assertIn(DELETED, self.screen())
        self.assertFalse(addon_module('core.steps').reachable(self.ctx, 'GUIDES'))
        self.refused('step_next')
        self.step.enter(self.ctx)
        self.assertEqual(self.step.blocker(self.ctx), DELETED)

    def test_enter(self):
        """ARCH 7.2, SOURCE row: show the source, hide low and guides, refresh the source key."""
        self.step.enter(self.ctx)              # nothing picked yet: no error
        head = self.new_source(*assets.sphere(3))
        low = self.make_low(head, quads=100, uv=False)
        guides = addon_module('guides.api').ensure(self.ctx)
        copy = self.hand_made_copy(head)
        copy.hide_set(True)
        head.hide_set(True)
        self.edit(head)
        with self.assert_source_untouched(head):
            self.step.enter(self.ctx)
        self.assertEqual([o.hide_get() for o in (head, low, guides, copy)], [False, True, True, True])
        self.assertEqual(self.api.source_key(self.ctx), self.bridge.fingerprint(self.ctx, head))
        self.assertEqual(self.api.prepared_state(self.ctx), 'STALE')

    def test_drawing_changes_nothing(self):
        """ARCH 7.1 and 13 A1: nothing is written and no mesh is read during draw, in every state of the screen."""
        head = self.new_source(*assets.sphere(3))
        states = {
            'picked': lambda: None,
            'copy': lambda: self.hand_made_copy(head),
            'stale': lambda: (self.edit(head), self.api.source_key(self.ctx, refresh=True)),
            'copy not used': lambda: setattr(self.props, 'use_prepared', False)}
        for name, prepare in states.items():
            with self.subTest(name):
                prepare()
                objects, stored = len(bpy.data.objects), (self.props.health_json, self.props.health_key)
                with self.assert_source_untouched(head):
                    with self.nothing_slow():
                        self.draw_wizard()
                        self.assertEqual(self.step.blocker(self.ctx), '')
                self.assertEqual((len(bpy.data.objects), (self.props.health_json, self.props.health_key)),
                                 (objects, stored))

    def test_drawing_does_not_depend_on_the_mesh_size(self):
        """ARCH 7.1: draw and blocker have no mesh loops and take under 2 ms."""
        self.new_source(*assets.cube(289))
        with self.viewport():
            def once():
                begin = time.perf_counter()
                self.step.draw(FakeLayout([]), self.ctx)
                self.step.blocker(self.ctx)
                return time.perf_counter() - begin
            self.assertLess(min(once() for _ in range(30)), .002)


if __name__ == '__main__':
    raise SystemExit('Run this file with tools/run-tests.sh --own source addon/source_spec')
