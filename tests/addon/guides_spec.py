# SPDX-License-Identifier: GPL-3.0-or-later
"""Specification tests for the guides package (work package A3), written from the documents alone:

PLAN.md sections 3 (screen 2) and 6; ARCHITECTURE.md sections 4, 5, 7.2, 8, 11 and 13 (A3); ENGINE_CONTRACT.md
section 5.

Not called test_*.py on purpose, so that the addon suite leaves it out. Run it with
`tools/run-tests.sh --own guides addon/guides_spec`. Everything goes through documented names: the api functions, the
operators, STEP, the scene properties, and the Grease Pencil layers, materials and attributes that sections 4 and 8
name. "AMBIGUOUS:" marks a reading that the documents leave open.

Most scenes are a unit sphere (diagonal 3.46) or a capsule of radius 0.5 (diagonal 4.24). `face(u, v)` is the point of
the sphere that a viewer in front of it (at -Y) sees at u to the right and v up; local X = 0 is the mirror plane.
"""
import contextlib
import inspect
import json
import math
import time
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import assets
from harness import RetoProTest, addon_module, dump, screen_text

KINDS = ('FLOW', 'LOOP', 'DENSITY', 'SEAM')
LABELS = {'FLOW': 'Flow', 'LOOP': 'Loop', 'DENSITY': 'Density', 'SEAM': 'Seam'}
COLOURS = {'FLOW': (0, .55, 1, 1), 'LOOP': (1, .25, .05, 1), 'DENSITY': (.10, .85, .30, .35), 'SEAM': (1, .8, 0, 1)}
MAGENTA = (1, 0, .8)
PLACED = Matrix.Translation((3, -1, 2)) @ Matrix.Rotation(.6, 4, 'Z') @ Matrix.Rotation(.3, 4, 'X')
OFF_CENTRE = 'A loop crosses the mirror plane off-centre'


# -- shapes ----------------------------------------------------------------------------------------------------------

def face(u, v) -> np.ndarray:
    u, v = np.broadcast_arrays(np.asarray(u, float), np.asarray(v, float))
    return np.stack([u, -np.sqrt(1 - u * u - v * v), v], -1)


def face_line(a, b, n: int = 80) -> np.ndarray:
    t = np.linspace(0, 1, n)
    return face(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def face_ring(u: float, v: float, r: float, start: float = 0, end: float = 360, n: int = 90) -> np.ndarray:
    """Part of a circle, clockwise from the top. The whole circle does not repeat its first point."""
    t = np.radians(np.linspace(start, end, n, endpoint=end - start < 360))
    return face(u + r * np.sin(t), v + r * np.cos(t))


def arm(start: float, end: float, *, z: float = 0, centre=(0, 0), noise: float = 0) -> np.ndarray:
    """An arc round the capsule, one point every 2 degrees or closer. -90 degrees is in front."""
    a = np.radians(np.linspace(start, end, max(2, round(abs(end - start) / 2) + 1)))
    height = z + (np.random.default_rng(3).normal(0, noise, len(a)) if noise else 0 * a)
    return np.stack([centre[0] + .5 * np.cos(a), centre[1] + .5 * np.sin(a), height], 1)


def flat(points, n: int = 40) -> np.ndarray:
    """A straight line on the upper side of the plate of `assets.thin_plate`."""
    (ax, ay), (bx, by) = points
    t = np.linspace(0, 1, n)
    return np.stack([ax + t * (bx - ax), ay + t * (by - ay), 0 * t + .02], 1)


def length(points, closed: bool = False) -> float:
    p = np.asarray(points, float)
    return float(np.linalg.norm(np.diff(np.vstack([p, p[:1]]) if closed else p, axis=0), axis=1).sum())


def nearest(points, others) -> np.ndarray:
    """Distance of each point to the closest one of `others`."""
    a, b = np.asarray(points, float), np.asarray(others, float)
    return np.linalg.norm(a[:, None] - b[None], axis=2).min(1)


def transform(matrix, points) -> np.ndarray:
    m = np.array(matrix)
    return np.asarray(points, float) @ m[:3, :3].T + m[:3, 3]


# -- base class ------------------------------------------------------------------------------------------------------

class GuidesSpec(RetoProTest):
    """Helpers. The source is kept by name, because undo and loading a file replace all Python references."""

    @property
    def api(self):
        return addon_module('guides.api')

    @property
    def step(self):
        return addon_module('guides.step').STEP

    @property
    def props(self):
        return self.settings.guides

    @property
    def source(self):
        return bpy.data.objects[self.source_name]

    def use(self, mesh, matrix=None, name: str = 'Head'):
        obj = assets.to_object(name, *mesh)
        if matrix is not None:
            obj.matrix_world = matrix
            self.ctx.view_layer.update()
        self.pick_source(obj)
        self.source_name = obj.name
        return obj

    def use_sphere(self, matrix=None, level: int = 5):
        return self.use(assets.sphere(level), matrix)

    def use_capsule(self, matrix=None):
        return self.use(assets.capsule(), matrix, 'Arm')

    def diagonal(self) -> float:
        corners = np.array(self.source.bound_box)
        return float(np.linalg.norm(corners.max(0) - corners.min(0)))

    def add(self, kind, points, **options) -> int:
        new = self.api.add_stroke(self.ctx, kind, points, **options)
        self.assertIsInstance(new, int)
        self.assertGreater(new, 0, 'add_stroke must return the id of the new stroke, and 0 means "not stamped"')
        return new

    def wipe(self) -> None:
        """Clear all strokes. With none there, the operator may refuse, because its button has nothing to do."""
        if self.api.has_strokes(self.ctx):
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='ALL'), {'FINISHED'})
        self.assertFalse(self.api.has_strokes(self.ctx))

    def finish_session(self) -> None:
        """Enter draw mode on the guide object, which counts as drawing (ARCHITECTURE 8.5), and finish it."""
        ob = self.api.ensure(self.ctx)
        self.ctx.view_layer.update()
        self.ctx.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
        self.assertTrue(self.api.is_drawing(self.ctx))
        self.api.finish_drawing(self.ctx)
        self.assertEqual((self.ctx.mode, self.api.is_drawing(self.ctx)), ('OBJECT', False))

    def extract(self, spacing: float = .03, **options) -> list:
        return self.api.extract(self.ctx, spacing=spacing, **options)

    def one(self, spacing: float = .03, **options):
        strokes = self.extract(spacing, **options)
        self.assertEqual(len(strokes), 1, self.describe(strokes))
        return strokes[0]

    @staticmethod
    def describe(strokes) -> str:
        return str([(s.id, s.kind, 'closed' if s.closed else 'open', 'mirrored' if s.mirrored else '', len(s.points),
                     s.member_ids) for s in strokes])

    def tree(self) -> BVHTree:
        """The surface of the original source in world space, by the frozen core."""
        co, tris = addon_module('core.mesh_bridge').world_triangles(self.ctx, self.source)
        return BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True)

    def off_surface(self, points) -> float:
        tree = self.tree()
        return max(tree.find_nearest(Vector(p))[3] for p in np.asarray(points, float))

    # -- the Grease Pencil data named in ARCHITECTURE 4 and 8 --

    def guide_object(self):
        return addon_module('core.scene').find_guides(self.ctx)

    def drawn(self) -> list:
        """All strokes as they are stored, in layer order. The points are in world space."""
        ob = self.guide_object()
        if ob is None:
            return []
        self.ctx.view_layer.update()
        out = []
        for layer in ob.data.layers:
            frame = layer.current_frame()
            if frame is None:
                continue
            drawing, matrix = frame.drawing, ob.matrix_world @ layer.matrix_local
            values = {name: self.attribute(drawing, name) for name in
                      ('retopro_id', 'retopro_strength', 'retopro_influence', 'retopro_density')}
            for i, stroke in enumerate(drawing.strokes):
                material = ob.data.materials[stroke.material_index]
                colour = np.array(material.grease_pencil.color)
                paint = np.array([tuple(p.vertex_color) for p in stroke.points])
                mixed = colour[:3] * (1 - paint[:, 3:]) + paint[:, :3] * paint[:, 3:]
                out.append(SimpleNamespace(
                    layer=layer.name, kind=material.get('retopro_guide_type'), cyclic=stroke.cyclic,
                    hidden=stroke.hide_stroke, points=transform(matrix, [tuple(p.position) for p in stroke.points]),
                    radius=np.array([p.radius for p in stroke.points]),
                    opacity=np.array([p.opacity for p in stroke.points]), colour=mixed.mean(0),
                    id=int(values['retopro_id'][i]), strength=float(values['retopro_strength'][i]),
                    influence=float(values['retopro_influence'][i]), density=float(values['retopro_density'][i])))
        return out

    def attribute(self, drawing, name: str) -> np.ndarray:
        layer = drawing.attributes.get(name)
        values = np.zeros(len(drawing.strokes), np.int32 if name == 'retopro_id' else np.float32)
        if layer is not None and len(values):
            self.assertEqual(layer.domain, 'CURVE', f'{name} is a value per stroke')
            layer.data.foreach_get('value', values)
        return values

    def draw_raw(self, kind: str, points, *, layer: str | None = None, stroke_id: int = 0, values=None):
        """Leave a stroke behind like the stock tool does: the addon is not told, and `retopro_id` reads 0."""
        ob = self.api.ensure(self.ctx)
        self.ctx.view_layer.update()
        target = ob.data.layers[layer or LABELS[kind]]
        drawing = target.current_frame().drawing
        local = transform((ob.matrix_world @ target.matrix_local).inverted(), points)
        drawing.add_strokes([len(local)])
        stroke = drawing.strokes[-1]
        for point, position in zip(stroke.points, local):
            point.position, point.radius, point.opacity = position, .02, 1
        stroke.material_index = next(i for i, m in enumerate(ob.data.materials)
                                     if m and m.get('retopro_guide_type') == kind)
        if stroke_id:
            for name, value in (('retopro_id', stroke_id), *values.items()):
                drawing.attributes[name].data[len(drawing.strokes) - 1].value = value

    def stored(self, stroke_id: int):
        return next(s for s in self.drawn() if s.id == stroke_id)

    # -- viewport --

    def look(self, view, direction=(0, -1, 0), distance: float = 5) -> None:
        """Turn the view so that the viewer is on the side `direction` of the source."""
        r3 = view.region_3d
        r3.view_perspective = 'ORTHO'
        r3.view_location = self.source.matrix_world.translation
        r3.view_rotation = Vector(direction).to_track_quat('Z', 'Y')
        r3.view_distance = distance
        r3.update()

    def brush(self, view, points, *, pressure=lambda t: 1.0, **options) -> None:
        """Drag the active brush along world-space points as they appear in the view. The real stock operator."""
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')
        samples = []
        for i, point in enumerate(np.asarray(points, float)):
            at = location_3d_to_region_2d(view.region, view.region_3d, Vector(point))
            samples.append(dict(name='', location=(0, 0, 0), mouse=at, mouse_event=at, size=10, is_start=i == 0,
                                pressure=pressure(i / (len(points) - 1)), time=i * .01, x_tilt=0, y_tilt=0))
        self.assertEqual(bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT', stroke=samples, **options), {'FINISHED'})

    def start(self, kind: str = 'FLOW') -> None:
        """Draw, inside `with self.viewport()`."""
        self.assertEqual(bpy.ops.retopro.guides_draw(kind=kind), {'FINISHED'})
        self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')

    def reload(self) -> None:
        path = self.tmp('scene.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)

    def attempt(self, operator: str, **options) -> tuple:
        """(result, error text) of an operator that may refuse. An exception inside it is a failure of the test."""
        try:
            result, text = getattr(bpy.ops.retopro, operator)(**options), ''
        except RuntimeError as ex:             # poll failed, or it reported an error
            result, text = {'CANCELLED'}, str(ex)
        self.assertNotIn('Traceback', text, f'{operator} must refuse with a message, not with a traceback')
        return result, text


# -- names, types and signatures -------------------------------------------------------------------------------------

class Interface(GuidesSpec):
    def test_api_signatures(self):
        """ARCHITECTURE 8.4: names, argument order and defaults of guides/api.py are exact (section 1, rule 7)."""
        expected = {
            'ensure': [('context',)],
            'has_strokes': [('context',), ('kinds', KINDS)],
            'counts': [('context',)],
            'stroke_ids': [('context',)],
            'is_drawing': [('context',)],
            'add_stroke': [('context',), ('kind',), ('points_world',), ('*closed', False), ('*strength', 1.0),
                           ('*influence', 5.0), ('*density', .5), ('*radius_world', 0.0)],
            'extract': [('context',), ('*kinds', KINDS), ('*spacing',), ('*mirror', None)],
            'fingerprint': [('context',), ('kinds',)],
            'loop_radii': [('context',)],
            'off_centre_loops': [('context',)],
            'show_adherence': [('context',), ('status',)],
            'finish_drawing': [('context',)],
        }
        for name, wanted in expected.items():
            with self.subTest(name):
                found = []
                for p in inspect.signature(getattr(self.api, name)).parameters.values():
                    key = ('*' if p.kind is p.KEYWORD_ONLY else '') + p.name
                    found.append((key,) if p.default is p.empty else (key, p.default))
                self.assertEqual(found, wanted)

    def test_operators(self):
        """ARCHITECTURE 7.3: guides_draw(kind), guides_finish, guides_erase, guides_clear(kind or ALL)."""
        for name, kinds in (('guides_draw', set(KINDS)), ('guides_finish', None), ('guides_erase', None),
                            ('guides_clear', {*KINDS, 'ALL'})):
            with self.subTest(name):
                self.assertTrue(hasattr(bpy.types, 'RETOPRO_OT_' + name), 'class names: section 4')
                properties = getattr(bpy.ops.retopro, name).get_rna_type().properties
                if kinds:
                    self.assertEqual({i.identifier for i in properties['kind'].enum_items}, kinds)

    def test_settings(self):
        """ARCHITECTURE 5.1, .guides: type, default and range of every property."""
        rna = self.props.bl_rna.properties
        self.assertEqual([i.identifier for i in rna['active_kind'].enum_items], list(KINDS))
        self.assertEqual(rna['active_kind'].default, 'FLOW')
        for name, default in dict(mirror_x=False, show_flow=True, show_loop=True, show_density=True,
                                  show_seam=True).items():
            self.assertEqual((rna[name].type, rna[name].default), ('BOOLEAN', default), name)
        for name, (default, low, high) in dict(strength=(1, 0, 1), influence=(5, .5, 10), density=(.5, .25, 2),
                                               density_radius=(.06, .01, .3)).items():
            self.assertEqual(rna[name].type, 'FLOAT', name)
            for found, wanted in ((rna[name].default, default), (rna[name].hard_min, low), (rna[name].hard_max, high)):
                self.assertAlmostEqual(found, wanted, 5, name)
        self.assertAlmostEqual(rna['density'].soft_max, 1.0, 5)
        for name, default in dict(shadow_strength=1, shadow_influence=5, shadow_density=.5).items():
            self.assertEqual((rna[name].type, rna[name].is_hidden), ('FLOAT', True), name)
            self.assertAlmostEqual(rna[name].default, default, 5, name)
        self.assertEqual((rna['session_json'].type, rna['session_json'].default, rna['session_json'].is_hidden),
                         ('STRING', '', True))

    def test_package_layout(self):
        """ARCHITECTURE 9: register and unregister, SettingsPG and CLASSES, STEP. Section 6.8: the fields of STEP."""
        package, props, ops = (addon_module(n) for n in ('guides', 'guides.props', 'guides.ops'))
        self.assertTrue(callable(package.register) and callable(package.unregister))
        self.assertIn(props.SettingsPG, props.CLASSES)
        self.assertIsInstance(self.props, props.SettingsPG)
        self.assertTrue(ops.CLASSES)
        self.assertEqual(self.step.id, 'GUIDES')
        self.assertTrue(all(isinstance(getattr(self.step, n), str) and getattr(self.step, n)
                            for n in ('label', 'title', 'hint', 'icon')))

    def test_coarser_is_called_experimental(self):
        """PLAN 2 and ARCHITECTURE 5.1: a density above 1 is labelled experimental.

        AMBIGUOUS: the label may stand on the screen or in the tooltip of the setting; both are accepted."""
        self.use_sphere()
        self.settings.wizard.step = 'GUIDES'
        self.props.active_kind, self.props.density = 'DENSITY', 1.5
        text = screen_text(self.draw_wizard()) + self.props.bl_rna.properties['density'].description
        self.assertIn('experimental', text.lower())


# -- the guide object ------------------------------------------------------------------------------------------------

class GuideObject(GuidesSpec):
    def test_object(self):
        """ARCHITECTURE 4 and 8.1: name, role, link, parent with an identity local transform, not rendered."""
        source = self.use_sphere(PLACED @ Matrix.Diagonal((2, 1.5, 2, 1)))
        ob = self.api.ensure(self.ctx)
        self.ctx.view_layer.update()
        self.assertEqual((ob.type, ob.name, ob.data.name),
                         ('GREASEPENCIL', 'Head_retopro_guides', 'Head_retopro_guides'))
        self.assertEqual((ob.retopro.role, ob.retopro.source, ob.parent), ('GUIDES', source, source))
        self.assertEqual(self.guide_object(), ob)
        np.testing.assert_allclose(np.array(ob.matrix_world), np.array(source.matrix_world), atol=1e-5)
        np.testing.assert_allclose(np.array(ob.matrix_basis), np.eye(4), atol=1e-6)
        self.assertTrue(ob.hide_render)
        self.assertEqual(self.api.ensure(self.ctx), ob, 'one guide object per source')

    def test_layers_and_materials(self):
        """ARCHITECTURE 4 and 8.1: four layers, four materials with their type and colour, one key at -100000."""
        self.use_sphere()
        ob = self.api.ensure(self.ctx)
        self.assertEqual({layer.name for layer in ob.data.layers}, set(LABELS.values()))
        for layer in ob.data.layers:
            self.assertEqual([f.frame_number for f in layer.frames], [-100000], layer.name)
            self.assertFalse(layer.lock, 'the guides stay editable (8.5)')
        self.assertFalse(ob.hide_select, 'the guides stay editable (8.5)')
        materials = {m.get('retopro_guide_type'): m for m in ob.data.materials}
        self.assertEqual((len(ob.data.materials), set(materials)), (4, set(KINDS)))
        for kind, material in materials.items():
            self.assertEqual(material.name, 'RetoPro ' + LABELS[kind])
            np.testing.assert_allclose(tuple(material.grease_pencil.color), COLOURS[kind], atol=1e-5, err_msg=kind)

    def test_names_do_not_decide(self):
        """ARCHITECTURE 4: things are found by pointer or custom property, never by name. The user's stay untouched."""
        own = bpy.data.materials.new('RetoPro Flow')
        doodle = bpy.data.objects.new('Head_retopro_guides', bpy.data.grease_pencils.new('Head_retopro_guides'))
        self.ctx.scene.collection.objects.link(doodle)
        self.use_sphere()
        ob = self.api.ensure(self.ctx)
        self.assertNotEqual(ob, doodle)
        self.assertEqual((len(doodle.data.layers), len(doodle.data.materials), doodle.retopro.role), (0, 0, 'NONE'))
        self.assertNotIn(own, list(ob.data.materials))
        for material in ob.data.materials:
            material.name = 'Renamed'
        before = len(bpy.data.materials)
        self.use(assets.cube(4), name='Box')
        self.assertEqual(set(self.api.ensure(self.ctx).data.materials), set(ob.data.materials))
        self.assertEqual(len(bpy.data.materials), before)

    def test_goes_into_the_first_collection_of_the_source(self):
        """ARCHITECTURE 4: new objects go into the first collection of the source."""
        source = self.use_sphere()
        root = self.ctx.scene.collection
        folder = bpy.data.collections.new('Sculpts')
        root.children.link(folder)
        folder.objects.link(source)
        root.objects.unlink(source)
        self.assertEqual(list(self.api.ensure(self.ctx).users_collection), [folder])

    def test_mirror_display(self):
        """ARCHITECTURE 8.1: a Mirror modifier with the source as mirror object, visible only while mirror_x is on."""
        source = self.use_sphere()
        self.props.mirror_x = True             # before the guide object exists
        ob = self.api.ensure(self.ctx)
        mirrors = [m for m in ob.modifiers if m.type == 'GREASE_PENCIL_MIRROR']
        self.assertEqual(len(mirrors), 1)
        self.assertEqual((mirrors[0].object, mirrors[0].use_axis_x), (source, True))
        self.assertFalse(mirrors[0].use_axis_y or mirrors[0].use_axis_z)
        for state in (True, False, True):
            self.props.mirror_x = state
            self.assertEqual(mirrors[0].show_viewport, state)

    def test_visibility_per_type(self):
        """PLAN 3: visibility per type. ARCHITECTURE 5.1: show_flow, show_loop, show_density, show_seam."""
        self.use_sphere()
        ob = self.api.ensure(self.ctx)
        materials = {m.get('retopro_guide_type'): m for m in ob.data.materials}

        def visible():
            return {k for k in KINDS if not ob.data.layers[LABELS[k]].hide and not materials[k].grease_pencil.hide}
        self.assertEqual(visible(), set(KINDS))
        for kind in KINDS:
            setattr(self.props, 'show_' + kind.lower(), False)
            self.assertEqual(visible(), set(KINDS) - {kind})
            setattr(self.props, 'show_' + kind.lower(), True)
        self.assertEqual(visible(), set(KINDS))

    def test_each_source_has_its_own_guides(self):
        """ARCHITECTURE 8.1: one guide object per source. The lookups are about the current source (8.4)."""
        first = self.use_sphere()
        self.add('FLOW', face_line((-.4, 0), (.4, 0)))
        guides = self.guide_object()
        self.use(assets.cube(6), name='Box')
        self.assertEqual(self.api.counts(self.ctx)['FLOW'], 0)
        self.assertNotEqual(self.api.ensure(self.ctx), guides)
        self.pick_source(first)
        self.assertEqual((self.api.counts(self.ctx)['FLOW'], self.guide_object()), (1, guides))

    def test_deleted_guides_are_not_replaced_by_a_copy(self):
        """ARCHITECTURE 4 and 5.3: a deleted guide object is gone, and its Shift-D copy belongs to the user."""
        self.use_sphere()
        self.add('FLOW', face_line((-.4, 0), (.4, 0)))
        ob = self.guide_object()
        copy = ob.copy()
        copy.data = ob.data.copy()
        self.ctx.scene.collection.objects.link(copy)
        self.delete_like_user(ob)
        self.assertFalse(self.api.has_strokes(self.ctx))
        self.assertEqual((self.api.stroke_ids(self.ctx), self.extract()), (set(), []))
        new = self.api.ensure(self.ctx)
        self.assertNotIn(new, (ob, copy))
        self.add('LOOP', face_ring(0, 0, .3), closed=True)
        self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 1, 'DENSITY': 0, 'SEAM': 0})
        self.assertEqual(sum(len(layer.frames[0].drawing.strokes) for layer in copy.data.layers), 1)


# -- adding and counting ---------------------------------------------------------------------------------------------

class Strokes(GuidesSpec):
    def test_nothing_drawn(self):
        """ARCHITECTURE 8.4: the lookups work without strokes, without a guide object and without a source."""
        def check():
            self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(KINDS, 0))
            self.assertIs(self.api.has_strokes(self.ctx), False)
            self.assertEqual(self.api.stroke_ids(self.ctx), set())
            self.assertIs(self.api.is_drawing(self.ctx), False)
            self.assertEqual(self.api.off_centre_loops(self.ctx), 0)
        check()
        source = self.use_sphere()
        check()
        self.assertIsNone(self.guide_object(), 'looking must not create the guide object')
        self.assertEqual(self.extract(), [])
        self.api.ensure(self.ctx)
        check()
        self.assertEqual((self.extract(), self.api.loop_radii(self.ctx)), ([], {}))
        self.delete_like_user(source)
        check()

    def test_add_stroke(self):
        """ARCHITECTURE 8.2, 8.4: ids are unique; type by material and layer; the values are stored per stroke."""
        self.use_sphere()
        ids = [self.add(kind, face_line((-.4, v), (.4, v)), strength=.7, influence=3, density=.4, radius_world=.2)
               for kind, v in zip(KINDS, (-.3, -.1, .1, .3))]
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(self.api.stroke_ids(self.ctx), set(ids))
        self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(KINDS, 1))
        for kind, stroke_id in zip(KINDS, ids):
            stroke = self.stored(stroke_id)
            self.assertEqual((stroke.kind, stroke.layer), (kind, LABELS[kind]))
            self.assertFalse(stroke.hidden, 'the stroke must be visible')
            np.testing.assert_allclose((stroke.strength, stroke.influence, stroke.density), (.7, 3, .4), atol=1e-5)
        self.assertGreater(self.guide_object()['retopro_next_id'], max(ids))

    def test_defaults_of_add_stroke(self):
        """ARCHITECTURE 8.4: strength 1, influence 5, density 0.5, open. The settings of the screen do not count."""
        self.use_sphere()
        self.props.strength, self.props.influence, self.props.density = .2, 2, .9
        stroke = self.stored(self.add('FLOW', face_line((-.4, 0), (.4, 0))))
        np.testing.assert_allclose((stroke.strength, stroke.influence, stroke.density), (1, 5, .5), atol=1e-5)
        self.assertFalse(stroke.cyclic)

    def test_has_strokes_of_some_kinds(self):
        """ARCHITECTURE 8.4: has_strokes(context, kinds)."""
        self.use_sphere()
        self.add('SEAM', face_line((-.4, 0), (.4, 0)))
        self.assertIs(self.api.has_strokes(self.ctx), True)
        self.assertIs(self.api.has_strokes(self.ctx, ('SEAM', 'FLOW')), True)
        self.assertIs(self.api.has_strokes(self.ctx, ('FLOW', 'LOOP', 'DENSITY')), False)

    def test_points_lie_where_they_were_given(self):
        """ARCHITECTURE 8.4: add_stroke takes world-space points, also on a moved, turned and scaled source."""
        matrix = PLACED @ Matrix.Diagonal((2, 1.5, 2, 1))
        self.use_sphere(matrix)
        points = transform(matrix, face_line((-.4, -.2), (.4, .3)))
        stroke = self.stored(self.add('FLOW', points))
        self.assertLess(nearest(points, stroke.points).max(), 1e-4)

    def test_the_material_decides_the_type(self):
        """ARCHITECTURE 8.1: the material decides a stroke's type, because it is what the artist sees."""
        self.use_sphere()
        self.draw_raw('SEAM', face_line((-.4, 0), (.4, 0)), layer='Flow')
        self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 0, 'DENSITY': 0, 'SEAM': 1})
        self.assertEqual(self.one().kind, 'SEAM')

    def test_saved_in_the_file(self):
        """PLAN 3: strokes are saved in the .blend. Section 13, A3: save and reload."""
        self.use_sphere(PLACED)
        self.add('FLOW', transform(PLACED, face_line((-.4, .3), (.4, .1))), strength=.6, influence=4)
        self.add('LOOP', transform(PLACED, face_ring(0, -.3, .25)), closed=True)
        self.add('DENSITY', transform(PLACED, face_line((-.3, 0), (.3, 0))), density=.3, radius_world=.25)
        self.add('SEAM', transform(PLACED, face_line((-.4, -.7), (.4, -.7))))
        ids, before = self.api.stroke_ids(self.ctx), self.extract()
        key = self.api.fingerprint(self.ctx, KINDS)
        self.reload()
        self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(KINDS, 1))
        self.assertEqual(self.api.stroke_ids(self.ctx), ids)
        self.assertEqual(self.api.fingerprint(self.ctx, KINDS), key)
        after = self.extract()
        self.assertEqual(self.describe(after), self.describe(before))
        for a, b in zip(before, after):
            np.testing.assert_allclose(a.points, b.points, atol=1e-5)
            np.testing.assert_allclose((a.strength, a.radius, a.size_multiplier),
                                       (b.strength, b.radius, b.size_multiplier), atol=1e-6)

    def test_clear(self):
        """PLAN 3: clear all. ARCHITECTURE 7.2 and 7.3: guides_clear for one type or ALL, only of this source."""
        self.use(assets.cube(6), name='Box')
        self.add('FLOW', [(-.5, -1, 0), (.5, -1, 0)])
        box, others = self.source, self.api.stroke_ids(self.ctx)
        source = self.use_sphere()
        for kind, v in zip(KINDS, (-.3, -.1, .1, .3)):
            self.add(kind, face_line((-.4, v), (.4, v)))
        self.draw_raw('FLOW', face_line((-.4, .5), (.4, .5)))          # not stamped yet
        self.props.show_loop = False                                   # hidden strokes are strokes, too
        with self.assert_source_untouched(source):
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='FLOW'), {'FINISHED'})
            self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 1, 'DENSITY': 1, 'SEAM': 1})
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='LOOP'), {'FINISHED'})
            self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 0, 'DENSITY': 1, 'SEAM': 1})
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='ALL'), {'FINISHED'})
        self.assertEqual((self.api.has_strokes(self.ctx), self.extract()), (False, []))
        self.pick_source(box)
        self.assertEqual(self.api.stroke_ids(self.ctx), others)

    def test_operators_refuse_politely(self):
        """ARCHITECTURE 1, rule 8: expected problems are messages, never tracebacks. No source, then a deleted one."""
        def check():
            with self.viewport():
                for operator in ('guides_draw', 'guides_erase'):
                    self.assertNotEqual(self.attempt(operator)[0], {'FINISHED'}, operator)
                for operator in ('guides_finish', 'guides_clear'):
                    self.attempt(operator)
            self.api.finish_drawing(self.ctx)
            self.assertEqual((self.ctx.mode, self.props.session_json, self.runtime.drawing), ('OBJECT', '', None))
            self.assertFalse(self.api.is_drawing(self.ctx))
        check()
        source = self.use_sphere()
        self.api.ensure(self.ctx)
        self.delete_like_user(source)
        check()


# -- stamping --------------------------------------------------------------------------------------------------------

class Stamping(GuidesSpec):
    def values(self) -> list:
        return [(round(s.strength, 4), round(s.influence, 4), round(s.density, 4)) for s in self.drawn()]

    def test_a_stroke_gets_the_settings_it_was_drawn_with(self):
        """ARCHITECTURE 8.3: changing a setting stamps the strokes drawn before with the old values."""
        self.use_sphere()
        self.props.strength, self.props.influence, self.props.density = .5, 4, .75
        for name, old, new in (('strength', (.5, 4, .75), .25), ('influence', (.25, 4, .75), 2),
                               ('density', (.25, 2, .75), .3125)):
            with self.subTest(name):
                self.draw_raw('FLOW', face_line((-.4, 0), (.4, 0)))
                self.assertEqual(self.drawn()[-1].id, 0)
                setattr(self.props, name, new)
                self.assertGreater(self.drawn()[-1].id, 0)
                self.assertEqual(self.values()[-1], old)
                np.testing.assert_allclose(
                    [getattr(self.props, 'shadow_' + n) for n in ('strength', 'influence', 'density')],
                    [getattr(self.props, n) for n in ('strength', 'influence', 'density')], atol=1e-6)
        self.assertEqual(self.values(), [(.5, 4, .75), (.25, 4, .75), (.25, 2, .75)], 'older strokes keep theirs')

    def test_occasions(self):
        """ARCHITECTURE 8.3: also when the marker changes, when drawing finishes and when extract is called."""
        self.use_sphere()
        self.props.strength = .5
        for name, action in (('marker', lambda: setattr(self.props, 'active_kind', 'SEAM')),
                             ('finish', self.finish_session), ('extract', self.extract)):
            with self.subTest(name):
                self.draw_raw('FLOW', face_line((-.4, 0), (.4, 0)))
                action()
                self.assertGreater(self.drawn()[-1].id, 0)
                self.assertEqual(self.values()[-1], (.5, 5, .5))
        self.assertEqual(len(self.api.stroke_ids(self.ctx)), 3)

    def test_cut_and_copied_strokes(self):
        """ARCHITECTURE 8.3: a repeated id keeps its values and gets a new id."""
        self.use_sphere()
        first = self.add('FLOW', face_line((-.4, 0), (-.1, 0)), strength=.25, influence=3)
        self.draw_raw('FLOW', face_line((.1, 0), (.4, 0)), stroke_id=first,
                      values={'retopro_strength': .25, 'retopro_influence': 3, 'retopro_density': .5})
        self.assertEqual([s.id for s in self.drawn()], [first, first])
        strokes = self.extract()
        ids = {s.id for s in self.drawn()}
        self.assertEqual(len(ids), 2)
        self.assertIn(first, ids)
        self.assertEqual({s.id for s in strokes}, ids)
        self.assertEqual(self.values(), [(.25, 3, .5)] * 2)

    def test_ids_are_not_used_twice(self):
        """ARCHITECTURE 8.2: ids come from a counter on the guide object, so a deleted stroke's id does not return."""
        self.use_sphere()
        old = {self.add('FLOW', face_line((-.4, v), (.4, v))) for v in (0, .1)}
        self.assertEqual(bpy.ops.retopro.guides_clear(kind='FLOW'), {'FINISHED'})
        self.assertNotIn(self.add('FLOW', face_line((-.4, 0), (.4, 0))), old)


# -- extraction ------------------------------------------------------------------------------------------------------

class Extract(GuidesSpec):
    def test_values_of_each_type(self):
        """ARCHITECTURE 8.4 step 6, contract 5: FLOW and LOOP in quads, DENSITY in world units, SEAM radius 0."""
        self.use_sphere()
        lines = dict(zip(KINDS, (-.45, -.15, .15, .45)))
        ids = {k: self.add(k, face_line((-.4, v), (.4, v)), strength=.7, influence=3, density=.4, radius_world=.2)
               for k, v in lines.items()}
        strokes = {s.kind: s for s in self.extract()}
        self.assertEqual(set(strokes), set(KINDS))
        for kind, s in strokes.items():
            with self.subTest(kind):
                self.assertIsInstance(s, addon_module('core.exchange').Stroke)
                self.assertEqual((s.id, s.member_ids, bool(s.closed), bool(s.mirrored)),
                                 (ids[kind], (ids[kind],), False, False))
                self.assertAlmostEqual(s.strength, .7, 5)
                radius, in_edges, size = {'DENSITY': (.2, False, .4), 'SEAM': (0, None, 1)}.get(kind, (3, True, 1))
                self.assertAlmostEqual(s.radius, radius, 4)
                self.assertAlmostEqual(s.size_multiplier, size, 5)
                if in_edges is not None:
                    self.assertEqual(bool(s.radius_in_edges), in_edges)
                self.assertEqual((s.points.dtype, s.normals.dtype), (np.float32, np.float32))
                self.assertEqual((s.points.shape[1:], s.normals.shape), ((3,), s.points.shape))
                self.assertLess(nearest(s.points, face_line((-.4, lines[kind]), (.4, lines[kind]), 400)).max(), .01)

    def test_on_the_surface_with_outward_normals(self):
        """ARCHITECTURE 8.4 step 5, contract 5: on the surface, unit normals that point outward. Also when the source
        is turned, scaled unevenly or mirrored by a negative scale (contract 3)."""
        for scale in ((1, 1, 1), (2, 1.5, 2), (-1, 1, 1)):
            with self.subTest(scale=scale):
                matrix = PLACED @ Matrix.Diagonal((*scale, 1))
                self.use_sphere(matrix)
                self.add('FLOW', transform(matrix, face_line((-.5, -.3), (.5, .4))))
                s = self.one(.05)
                self.assertLess(self.off_surface(s.points), 1e-4)
                np.testing.assert_allclose(np.linalg.norm(s.normals, axis=1), 1, atol=1e-4)
                outward = s.points - np.array(matrix.translation)
                self.assertGreater(np.einsum('ij,ij->i', s.normals, outward).min(), 0)

    def test_even_spacing(self):
        """ARCHITECTURE 8.4 step 4: evenly resampled. Contract 5: at most about half a quad edge apart, and `spacing`
        is 0.4 quad edges (9.2), so at most 1.25 `spacing`."""
        self.use_sphere()
        t = np.linspace(0, 1, 60) ** 3         # the hand gets faster
        points = face(-.6 + 1.2 * t, .2 * np.sin(4 * t))
        self.add('FLOW', points)
        for spacing in (.02, .05, .1):
            with self.subTest(spacing=spacing):
                s = self.one(spacing)
                step = np.linalg.norm(np.diff(s.points, axis=0), axis=1)
                self.assertLess(step.max(), 1.25 * spacing)
                self.assertGreater(step.min(), .5 * step.max())
                self.assertAlmostEqual(length(s.points) / length(points), 1, delta=.03)
                self.assertLess(nearest(points[[0, -1]], s.points).max(), spacing)

    def test_smoothing_is_light(self):
        """ARCHITECTURE 8.4 step 5: two binomial passes. Noise of single points shrinks (to about half), shape stays."""
        self.use_sphere()
        noise = np.random.default_rng(1).normal(0, .01, 61)
        self.add('FLOW', face(np.linspace(-.6, .6, 61), noise))
        self.assertLess(self.one(.02).points[2:-2, 2].std(), .8 * noise.std())
        self.wipe()
        self.add('LOOP', face_ring(0, 0, .25), closed=True)
        radius = np.linalg.norm(self.one(.03).points[:, [0, 2]], axis=1)
        self.assertGreater(radius.min(), .24)
        self.assertLess(radius.max(), .26)

    def test_closed_strokes(self):
        """ARCHITECTURE 8.4 step 4, contract 5: a cyclic stroke is closed, has at least 24 points, no repeated point."""
        self.use_sphere()
        self.add('LOOP', face_ring(0, 0, .1), closed=True)
        for spacing in (.02, .2):
            s = self.one(spacing)
            self.assertTrue(s.closed)
            self.assertGreaterEqual(len(s.points), 24)
            step = np.linalg.norm(s.points - np.roll(s.points, 1, 0), axis=1)
            self.assertGreater(step[0], .5 * np.median(step), 'the first point must not come again at the end')

    def test_nearly_closed_strokes(self):
        """ARCHITECTURE 8.4 step 4: LOOP, FLOW and SEAM close when the ends are within 1.5 spacing, DENSITY does not,
        and nothing closes that is not longer than 6 spacing."""
        self.use_sphere()
        gap = math.degrees(.03 / .25)          # an arc of 0.03: one spacing
        for kind, r, open_angle, closed in (('LOOP', .25, gap, True), ('FLOW', .25, gap, True),
                                            ('SEAM', .25, gap, True), ('DENSITY', .25, gap, False),
                                            ('FLOW', .25, 4 * gap, False), ('FLOW', .025, 60, False)):
            with self.subTest(kind=kind, r=r, open_angle=open_angle):
                self.wipe()
                self.add(kind, face_ring(0, 0, r, 0, 360 - open_angle), radius_world=.1)
                strokes = self.extract(.03)
                self.assertEqual(len(strokes), 1, self.describe(strokes))
                self.assertEqual(bool(strokes[0].closed), closed)

    def lifted(self, height: float) -> np.ndarray:
        """A line on the sphere whose middle fifth floats above it."""
        points = face_line((-.6, 0), (.6, 0), 101)
        points[40:61] *= 1 + height
        return points

    def test_points_off_the_surface(self):
        """ARCHITECTURE 8.4 step 2: points farther than max(spacing, 2% of the diagonal) are dropped, which cuts the
        stroke into runs that share an id. The diagonal is 3.46, so the limit is 0.069."""
        self.use_sphere()
        for height, spacing, runs in ((.05, .02, 1), (.09, .02, 2), (.09, .12, 1), (.15, .12, 2)):
            with self.subTest(height=height, spacing=spacing):
                self.wipe()
                stroke_id = self.add('FLOW', self.lifted(height))
                strokes = self.extract(spacing)
                self.assertEqual([(s.id, s.member_ids) for s in strokes], [(stroke_id, (stroke_id,))] * runs)
                self.assertLess(max(self.off_surface(s.points) for s in strokes), 1e-4)
                if runs == 2:
                    middle = np.vstack([s.points for s in strokes])[:, 0]
                    self.assertGreater(np.abs(middle).min(), .1, 'the floating part must not come back')

    def test_a_stroke_in_the_air_gives_nothing(self):
        """ARCHITECTURE 8.4 step 2: nothing is left of a stroke that is nowhere near the surface."""
        self.use_sphere()
        self.add('LOOP', face_ring(0, 0, .3) * 1.5, closed=True)
        self.assertEqual(self.extract(), [])

    def test_without_a_living_source(self):
        """ARCHITECTURE 5.3 and 1, rule 8: a deleted source is an expected failure.

        AMBIGUOUS: the documents do not say what extract does then. Accepted: no strokes, or a JobError with a text."""
        source = self.use_sphere()
        self.add('FLOW', face_line((-.4, 0), (.4, 0)))
        self.delete_like_user(source)
        try:
            self.assertEqual(self.extract(), [])
        except addon_module('core.job').JobError as ex:
            self.assertTrue(str(ex))

    def test_dots(self):
        """Contract 5: every record has at least 2 points, 4 when closed. A click without a drag must not break that."""
        self.use_sphere()
        self.draw_raw('FLOW', face([0], [0]))
        self.draw_raw('LOOP', np.repeat(face([.3], [0]), 5, 0))
        self.add('FLOW', face_line((-.4, .3), (.4, .3)))
        strokes = self.extract()
        self.assertIn('FLOW', [s.kind for s in strokes])
        for s in strokes:
            self.assertGreaterEqual(len(s.points), 4 if s.closed else 2)
            self.assertTrue(np.isfinite(s.points).all() and np.isfinite(s.normals).all())

    def test_kinds(self):
        """ARCHITECTURE 8.4: `kinds` selects the types. Hidden types are extracted as well."""
        self.use_sphere()
        for kind, v in zip(KINDS, (-.45, -.15, .15, .45)):
            self.add(kind, face_line((-.4, v), (.4, v)))
        for kinds in (('FLOW', 'LOOP', 'DENSITY'), ('SEAM', 'LOOP', 'FLOW'), ('SEAM',)):
            self.assertEqual({s.kind for s in self.extract(kinds=kinds)}, set(kinds))
        for kind in KINDS:
            setattr(self.props, 'show_' + kind.lower(), False)
        self.assertEqual({s.kind for s in self.extract()}, set(KINDS))

    def test_works_while_the_objects_are_hidden(self):
        """ARCHITECTURE 7.2: the UV step hides source and guides, and its unwrap calls extract (9.3)."""
        self.use_sphere()
        self.add('SEAM', face_line((-.4, 0), (.4, 0)))
        before = self.one()
        addon_module('core.scene').set_stage(self.ctx, source=False, low=True, guides=False)
        after = self.one()
        np.testing.assert_allclose(after.points, before.points, atol=1e-5)
        self.assertFalse(self.source.visible_get() or self.guide_object().visible_get(), 'they stay hidden')

    def test_follows_the_source(self):
        """ARCHITECTURE 8.1: the guides are parented to the source, so strokes follow it."""
        self.use_sphere()
        self.add('FLOW', face_line((-.4, 0), (.4, .3)))
        before = self.one().points
        move = PLACED @ Matrix.Scale(2, 4)
        self.source.matrix_world = move
        self.ctx.view_layer.update()
        self.assertLess(nearest(transform(move, before), self.one(.06).points).max(), .04)

    def test_layer_transform(self):
        """ARCHITECTURE 8.4 step 1: points are converted with the matrix of the object and of the layer."""
        self.use_sphere()
        self.add('FLOW', face_line((-.3, 0), (.3, .3)))
        before = self.one().points
        self.guide_object().data.layers['Flow'].rotation = (0, 0, .5)
        self.ctx.view_layer.update()
        self.assertLess(nearest(transform(Matrix.Rotation(.5, 4, 'Z'), before), self.one().points).max(), .02)

    def test_every_frame(self):
        """ARCHITECTURE 8.1: guides exist at every frame."""
        self.use_sphere()
        self.add('FLOW', face_line((-.4, 0), (.4, 0)))
        for frame in (-500, 0, 1, 50):
            self.ctx.scene.frame_set(frame)
            self.assertEqual((len(self.extract()), self.api.counts(self.ctx)['FLOW']), (1, 1), f'frame {frame}')

    def test_uses_the_evaluated_original(self):
        """ARCHITECTURE 8.4 step 2: strokes snap to the evaluated original, never to the fixed copy (9.1)."""
        source = self.use_sphere()
        push = source.modifiers.new('Push', 'DISPLACE')
        push.strength, push.mid_level = .05, 0
        copy = assets.to_object('Head_retopro_fixed', assets.sphere(3)[0] * .97, assets.sphere(3)[1])
        copy.retopro.role, copy.retopro.source = 'PREPARED', source
        self.settings.source.prepared = copy
        with self.assert_source_untouched(source):
            self.add('FLOW', face_line((-.4, 0), (.4, 0)))
            radius = np.linalg.norm(self.one().points, axis=1)
        np.testing.assert_allclose(radius, 1.05, atol=.003)

    def test_round_trip_through_the_guides_file(self):
        """ARCHITECTURE 13, A3, Done: the output of extract passes write_guides and read_guides unchanged. SEAM is not
        written (contract 5)."""
        self.use_sphere(PLACED)

        def put(points):
            return transform(PLACED, points)
        self.add('FLOW', put(face_line((.1, .6), (.6, .3))), strength=.6, influence=4)
        self.add('LOOP', put(face_ring(.4, 0, .2)), closed=True)
        self.add('DENSITY', put(face_line((-.2, -.6), (.3, -.5))), density=.3, radius_world=.25)
        self.add('SEAM', put(face_line((-.6, .3), (-.1, .6))))
        exchange, path = addon_module('core.exchange'), self.tmp('guides.rpguides')
        strokes = self.extract(mirror=True)
        written = [s for s in strokes if s.kind != 'SEAM']
        self.assertTrue(any(s.mirrored for s in written) and any(s.closed for s in written))
        self.assertLess(len(written), len(strokes))
        self.assertEqual(exchange.write_guides(path, strokes), len(written))
        back = exchange.read_guides(path)
        self.assertEqual(len(back), len(written))
        for a, b in zip(written, back):
            for name in ('id', 'kind', 'closed', 'mirrored', 'radius_in_edges'):
                self.assertEqual(getattr(a, name), getattr(b, name), name)
            for name in ('strength', 'radius', 'size_multiplier'):
                self.assertAlmostEqual(getattr(a, name), getattr(b, name), 5, name)
            np.testing.assert_array_equal(a.points, b.points)
            np.testing.assert_array_equal(a.normals, b.normals)

    def test_density_radius(self):
        """ARCHITECTURE 8.2: the density radius is the mean point radius times the scale of the object."""
        matrix = PLACED @ Matrix.Scale(2, 4)
        self.use_sphere(matrix)
        stroke_id = self.add('DENSITY', transform(matrix, face_line((-.3, 0), (.3, 0))), radius_world=.3)
        self.assertAlmostEqual(self.one(.06).radius, .3, 3)
        self.assertAlmostEqual(self.stored(stroke_id).radius.mean() * 2, .3, 3)
        for point in self.guide_object().data.layers['Density'].frames[0].drawing.strokes[0].points:
            point.radius *= 1.5                # the artist makes the stroke wider
        self.assertAlmostEqual(self.one(.06).radius, .45, 3)

    def test_density_stroke_without_a_radius(self):
        """Contract 5: DENSITY with radius 0 rejects the whole job.

        AMBIGUOUS: add_stroke has radius_world=0.0 as its default, and the documents do not say what that means for a
        DENSITY stroke. The reading here: some positive radius is used, never 0."""
        self.use_sphere()
        self.add('DENSITY', face_line((-.3, 0), (.3, 0)))
        self.assertGreater(self.one().radius, 0)

    def test_source_and_strokes_are_only_read(self):
        """ARCHITECTURE 2 and PLAN 6: the original mesh is only read, and extract leaves stamped strokes as they are."""
        source = self.use_sphere(PLACED)
        with self.assert_source_untouched(source):
            self.add('LOOP', transform(PLACED, face_ring(.3, 0, .2)), closed=True)
            self.add('FLOW', transform(PLACED, face_line((-.4, .4), (.4, .4))))
            before = self.drawn()
            self.extract(mirror=True)
            after = self.drawn()
        self.assertEqual([s.id for s in after], [s.id for s in before])
        for a, b in zip(before, after):
            np.testing.assert_array_equal(a.points, b.points)
            np.testing.assert_array_equal(a.radius, b.radius)


# -- joining ---------------------------------------------------------------------------------------------------------

class Joining(GuidesSpec):
    """ARCHITECTURE 8.4 step 3. On the capsule: radius 0.5, circumference 3.14, diagonal 4.24."""

    def assert_ring(self, strokes, ids, circumference: float = math.pi, spacing: float = .04) -> None:
        self.assertEqual(len(strokes), 1, self.describe(strokes))
        s = strokes[0]
        self.assertTrue(s.closed)
        self.assertEqual((s.id, set(s.member_ids), len(s.member_ids)), (min(ids), set(ids), len(ids)))
        self.assertAlmostEqual(length(s.points, True) / circumference, 1, delta=.05)
        self.assertLess(np.linalg.norm(s.points - np.roll(s.points, 1, 0), axis=1).max(), 1.5 * spacing)
        self.assertLess(self.off_surface(s.points), 1e-3)

    def test_halves_become_a_ring(self):
        """ARCHITECTURE 8.4 step 3: the cases of the prototype: gaps of 36 degrees, noise with opposite directions,
        overlapping halves, three thirds. For LOOP and SEAM."""
        self.use_capsule()
        cases = {
            '36 degree gaps': [arm(-162, -18), arm(18, 162)],
            'gaps, second half drawn backwards': [arm(-165, -15), arm(165, 15)],
            'noisy, opposite directions': [arm(-172, -8, noise=.008), arm(172, 8, noise=.008)],
            'touching ends': [arm(-178, -2), arm(2, 178)],
            'overlapping halves': [arm(-195, 15), arm(-10, 190)],
            'three thirds': [arm(-50, 50), arm(70, 170), arm(290, 190)],
        }
        for kind in ('LOOP', 'SEAM'):
            for name, parts in cases.items():
                with self.subTest(name, kind=kind):
                    self.wipe()
                    ids = [self.add(kind, p) for p in parts]
                    self.assert_ring(self.extract(.04, mirror=False), ids)

    def test_values_of_a_joined_stroke(self):
        """ARCHITECTURE 8.4 step 3: the values of the longest member, the smallest id, all ids in member_ids."""
        self.use_capsule()
        ids = [self.add('LOOP', arm(-150, -30), strength=.9, influence=7),
               self.add('LOOP', arm(-10, 190), strength=.4, influence=3)]
        s = self.one(.04, mirror=False)
        self.assertEqual((s.id, set(s.member_ids)), (min(ids), set(ids)))
        self.assertAlmostEqual(s.strength, .4, 5)
        self.assertAlmostEqual(s.radius, 3, 5)
        self.assertTrue(s.radius_in_edges)

    def test_other_types_are_not_joined(self):
        """ARCHITECTURE 8.4 step 3: only LOOP and SEAM strokes, and only with strokes of the same kind."""
        self.use_capsule()
        for kinds in (('FLOW', 'FLOW'), ('DENSITY', 'DENSITY'), ('LOOP', 'SEAM'), ('LOOP', 'FLOW')):
            with self.subTest(kinds=kinds):
                self.wipe()
                ids = [self.add(k, p, radius_world=.1) for k, p in zip(kinds, (arm(-170, -10), arm(10, 170)))]
                strokes = self.extract(.04, mirror=False)
                self.assertEqual({s.id: s.member_ids for s in strokes}, {i: (i,) for i in ids})
                self.assertFalse(any(s.closed for s in strokes))

    def assert_joined(self, expected: bool, *lines, spacing: float) -> None:
        self.wipe()
        ids = [self.add('LOOP', line) for line in lines]
        strokes = self.extract(spacing, mirror=False)
        members = sorted(sorted(s.member_ids) for s in strokes)
        self.assertEqual(members, [sorted(ids)] if expected else [[i] for i in sorted(ids)])
        self.assertFalse(any(s.closed for s in strokes))

    def test_touching_ends(self):
        """ARCHITECTURE 8.4 step 3, touching: a gap of at most 3 spacing and a turn of at most 100 degrees. "Two lip
        lines that meet at a sharper corner stay two strokes"."""
        self.use(assets.thin_plate(20), name='Plate')
        for turn, expected in ((0, True), (85, True), (115, False), (150, False)):
            with self.subTest(turn=turn):
                a = math.radians(turn)
                self.assert_joined(expected, flat([(-.7, 0), (0, 0)]), flat(
                    [(.04, 0), (.04 + .7 * math.cos(a), .7 * math.sin(a))]), spacing=.02)

    def test_gaps(self):
        """ARCHITECTURE 8.4 step 3, gap: at most a quarter of the shorter stroke, and both ends within 45 degrees of the
        direction of the gap."""
        self.use(assets.thin_plate(20), name='Plate')
        first = flat([(-.9, 0), (-.1, 0)])     # length 0.8
        for name, second, expected in (
                ('straight ahead', [(.02, 0), (.62, 0)], True),                      # 0.12 <= 0.15
                ('shorter stroke counts', [(.02, 0), (.32, 0)], False),              # 0.12 > 0.075
                ('too wide', [(.12, 0), (.72, 0)], False),                           # 0.22 > 0.15
                ('30 degrees aside', [(.004, .06), (.604, .06)], True),
                ('60 degrees aside', [(-.04, .104), (.56, .104)], False)):
            with self.subTest(name):
                self.assert_joined(expected, first, flat(second), spacing=.02)

    def test_gap_is_limited_by_the_diagonal(self):
        """ARCHITECTURE 8.4 step 3, with ring_gap at 0.10: at most a tenth of the diagonal, 0.346 on the unit sphere."""
        self.use_sphere()
        self.props.ring_gap = .10

        def half(side, gap):
            a = side * np.radians(np.linspace(-90 + gap / 2, 90 - gap / 2, 120))
            return np.stack([side * np.cos(a), np.sin(a), 0 * a], 1)
        for gap, joined in ((15, True), (26, False)):              # chords 0.261 and 0.450, a quarter is above 0.67
            with self.subTest(gap=gap):
                self.wipe()
                ids = [self.add('LOOP', half(side, gap)) for side in (1, -1)]
                strokes = self.extract(.05, mirror=False)
                if joined:
                    self.assert_ring(strokes, ids, 2 * math.pi, .05)
                else:
                    self.assertEqual([(s.closed, len(s.member_ids)) for s in strokes], [(False, 1)] * 2)

    def test_ring_gap(self):
        """ARCHITECTURE 5.1 and 8.4 step 3, ring: both gaps at most min(0.6 L, ring_gap * D), by default 0.25 D."""
        self.assertAlmostEqual(self.props.bl_rna.properties['ring_gap'].default, .25, 6)
        self.use_sphere()                      # D = 3.464, so 0.25 D = 0.866; chords 0.717 and 0.983

        def half(side, gap, tall=1.0):
            a = side * np.radians(np.linspace(-90 + gap / 2, 90 - gap / 2, 120))
            r = math.sqrt(1 - tall * tall)     # radius of a ring at the height `tall`
            return np.stack([side * r * np.cos(a), r * np.sin(a), 0 * a + tall], 1)
        for name, gap, tall, setting, joined in (
                ('default', 42, 0, None, True), ('default, too wide', 58.9, 0, None, False),
                ('larger', 58.9, 0, .30, True), ('smaller', 42, 0, .20, False),
                # radius 0.5: strokes of 0.785 and 0.96, so 0.6 L is 0.47 and 0.58; gaps 0.707 and 0.574
                ('limited by the length', 90, math.sqrt(.75), 1.0, False), ('within it', 70, math.sqrt(.75), 1.0, True)):
            with self.subTest(name):
                self.wipe()
                self.props.ring_gap = .25 if setting is None else setting
                ids = [self.add('LOOP', half(side, gap, tall)) for side in (1, -1)]
                strokes = self.extract(.03, mirror=False)
                if joined:
                    self.assertEqual([(s.closed, set(s.member_ids)) for s in strokes], [(True, set(ids))])
                else:
                    self.assertEqual([(s.closed, len(s.member_ids)) for s in strokes], [(False, 1)] * 2)

    def test_overlaps(self):
        """ARCHITECTURE 8.4 step 3, overlap: at most half of the shorter stroke; the overlap is cut away."""
        self.use(assets.thin_plate(20), name='Plate')
        first = flat([(-.7, 0), (.1, 0)])      # both 0.8 long, 0.02 apart
        self.assert_joined(True, first, flat([(-.1, .02), (.7, .02)]), spacing=.03)
        self.assertAlmostEqual(length(self.one(.03, mirror=False).points), 1.4, delta=.05)
        self.assert_joined(False, first, flat([(-.5, .02), (.3, .02)]), spacing=.03)

    def test_neighbours_stay_apart(self):
        """ARCHITECTURE 8.4 step 3: brows, nested arcs and neighbouring eye lines stay apart."""
        self.use_sphere()
        u = np.linspace(.15, .55, 40)
        arch = .35 + .1 * np.sin((u - .15) / .4 * math.pi)
        for name, lines in {
                'brows': [face(u, arch), face(-u, arch)],
                'nested arcs': [face_ring(0, 0, .2, -90, 90), face_ring(0, 0, .32, -90, 90)],
                'nested arcs, one backwards': [face_ring(0, 0, .2, -90, 90), face_ring(0, 0, .32, 90, -90)],
                'eye lines': [face_line((-.5, .1), (-.12, .1)), face_line((.12, .1), (.5, .1))]}.items():
            with self.subTest(name):
                self.assert_joined(False, *lines, spacing=.03)

    def test_wrists_stay_apart(self):
        """ARCHITECTURE 8.4 step 3: neighbouring wrists. Halves stay apart, and full pairs become one ring each."""
        co, tris = assets.capsule()
        left, right = (-.6, 0), (.6, 0)        # 0.2 between the arms
        both = np.vstack([co + (*left, 0), co + (*right, 0)]).astype(np.float32)
        self.use((both, np.vstack([tris, tris + len(co)])), name='Arms')
        self.assert_joined(False, arm(-170, -10, centre=left), arm(-170, -10, centre=right), spacing=.04)
        front = [s.id for s in self.extract(.04, mirror=False)]
        back = [self.add('LOOP', arm(10, 170, centre=c)) for c in (left, right)]
        strokes = self.extract(.04, mirror=False)
        self.assertEqual([s.closed for s in strokes], [True, True], self.describe(strokes))
        for s in strokes:
            side = np.sign(s.points[:, 0])
            self.assertEqual(abs(side.sum()), len(side), 'a ring lies on one arm')
        self.assertEqual(sorted(i for s in strokes for i in s.member_ids), sorted(front + back))
        self.assertEqual({len(s.member_ids) for s in strokes}, {2})


# -- mirroring -------------------------------------------------------------------------------------------------------

class Mirroring(GuidesSpec):
    """ARCHITECTURE 8.4 step 7. The plane is x = 0 of the source."""

    def pair(self, spacing: float = .03, **options):
        """The original and its only copy."""
        strokes = self.extract(spacing, **{'mirror': True, **options})
        self.assertEqual(sorted(bool(s.mirrored) for s in strokes), [False, True], self.describe(strokes))
        return sorted(strokes, key=lambda s: bool(s.mirrored))

    def assert_no_copy(self, spacing: float = .03) -> None:
        strokes = self.extract(spacing, mirror=True)
        self.assertTrue(strokes)
        self.assertFalse([s for s in strokes if s.mirrored], self.describe(strokes))

    def test_copy(self):
        """ARCHITECTURE 8.4 step 7: a stroke on one side gets a mirrored copy with the same id and values."""
        self.use_sphere()
        stroke_id = self.add('FLOW', face_line((.2, -.3), (.6, .4)), strength=.7, influence=3)
        original, copy = self.pair()
        for s in (original, copy):
            self.assertEqual((s.id, s.member_ids, s.kind, bool(s.closed), bool(s.radius_in_edges)),
                             (stroke_id, (stroke_id,), 'FLOW', False, True))
            np.testing.assert_allclose((s.strength, s.radius), (.7, 3), atol=1e-5)
        self.assertLess(nearest(original.points * (-1, 1, 1), copy.points).max(), .02)
        self.assertLess(copy.points[:, 0].max(), 0)
        self.assertGreater(np.einsum('ij,ij->i', copy.normals, copy.points).min(), .9)

    def test_when(self):
        """ARCHITECTURE 8.4: mirror=None means guides.mirror_x or generate.symmetry_x; True and False decide."""
        self.use_sphere()
        self.add('FLOW', face_line((.2, -.3), (.6, .4)))
        for guides, generate, mirror, expected in ((0, 0, None, 1), (1, 0, None, 2), (0, 1, None, 2), (1, 1, None, 2),
                                                   (1, 1, False, 1), (0, 0, True, 2)):
            self.props.mirror_x, self.settings.generate.symmetry_x = bool(guides), bool(generate)
            self.assertEqual(len(self.extract(mirror=mirror)), expected, (guides, generate, mirror))

    def test_local_axis_of_the_source(self):
        """ARCHITECTURE 5.1: strokes are mirrored across the source's local X, also when it is turned and scaled."""
        matrix = PLACED @ Matrix.Diagonal((2, 1.5, 2, 1))
        self.use_sphere(matrix)
        self.add('FLOW', transform(matrix, face_line((.2, -.3), (.6, .4))))
        original, copy = (transform(matrix.inverted(), s.points) for s in self.pair(.05))
        self.assertLess(nearest(original * (-1, 1, 1), copy).max(), .02)

    def test_copy_lies_on_an_uneven_sculpt(self):
        """ARCHITECTURE 8.4 step 7: each run is mirrored and snapped to the surface."""
        co, tris = assets.sphere(5)
        co = co * np.where(co[:, :1] < 0, 1 - .06 * np.minimum(1, -co[:, :1] / .2), 1)
        self.use((co.astype(np.float32), tris))
        self.add('FLOW', face_line((.3, -.3), (.6, .4)))
        copy = self.pair()[1]
        self.assertLess(self.off_surface(copy.points), 1e-3)
        self.assertLess(np.linalg.norm(copy.points, axis=1).max(), .96)

    def test_a_stroke_across_the_plane(self):
        """ARCHITECTURE 8.4 step 7 and 13, A3: an open flow stroke with 80% of its length at negative x arrives with its
        full length on the positive side. The original is returned unsplit."""
        self.use_sphere()
        points = face_line((-.6, -.4), (.15, .35), 200)            # crosses x = 0 at 80%
        stroke_id = self.add('FLOW', points)
        strokes = self.extract(.03, mirror=True)
        self.assertEqual({s.id for s in strokes}, {stroke_id})
        originals = [s for s in strokes if not s.mirrored]
        self.assertEqual(len(originals), 1, self.describe(strokes))
        self.assertAlmostEqual(length(originals[0].points) / length(points), 1, delta=.03)
        self.assertFalse(any(s.closed for s in strokes))
        right = np.vstack([s.points[s.points[:, 0] >= 0] for s in strokes])
        wanted = points * np.where(points[:, :1] < 0, (-1, 1, 1), (1, 1, 1))
        self.assertLess(nearest(wanted, right).max(), .045)

    def test_no_copy_of_centred_strokes(self):
        """ARCHITECTURE 8.4 step 7 and 13, A3: no copy of a ring centred on the plane, of a centre line, or of a stroke
        that the artist drew on both sides. A ring that is off by less than 4 spacing counts as centred."""
        self.use_sphere()
        for name, kind, lines, closed in (
                ('centred ring', 'LOOP', [face_ring(0, -.3, .25)], True),
                ('hand-drawn ring', 'LOOP', [face_ring(.02, -.3, .25)], True),
                ('centred seam ring', 'SEAM', [face_ring(0, -.3, .25)], True),
                ('centre line', 'FLOW', [face_line((0, -.6), (0, .6))], False),
                ('centre line, 2 spacing off', 'FLOW', [face_line((.06, -.6), (.06, .6))], False),
                ('both eyes', 'LOOP', [face_ring(.35, .3, .15), face_ring(-.37, .3, .15)], True),
                ('both cheeks', 'FLOW', [face_line((.3, -.4), (.6, .4)), face_line((-.33, -.4), (-.6, .4))], False)):
            with self.subTest(name):
                self.wipe()
                for line in lines:
                    self.add(kind, line, closed=closed)
                self.assert_no_copy()
                self.assertEqual(self.api.off_centre_loops(self.ctx), 0)

    def test_limits_of_leaving_out(self):
        """ARCHITECTURE 8.4 step 7: a line farther than 2.5 spacing from the plane is no centre line, and only strokes
        of the same kind count as drawn on both sides."""
        self.use_sphere()
        self.add('FLOW', face_line((.1, -.6), (.1, .6)))           # 3.3 spacing off; its copy is 6.7 spacing away
        self.pair()
        self.wipe()
        self.add('LOOP', face_ring(.35, .3, .15), closed=True)
        self.add('FLOW', face_ring(-.35, .3, .15), closed=True)
        strokes = self.extract(mirror=True)
        self.assertEqual(sorted((s.kind, bool(s.mirrored), bool(s.closed)) for s in strokes),
                         [('FLOW', False, True), ('FLOW', True, True), ('LOOP', False, True), ('LOOP', True, True)])

    def test_half_a_ring_closes(self):
        """ARCHITECTURE 8.4 step 7 and 13, A3: half a ring drawn up to the plane becomes one closed ring, for LOOP and
        SEAM. FLOW strokes are never joined."""
        self.use_sphere()
        for kind in ('LOOP', 'SEAM'):
            for name, start, end in (('to the plane', 0, 180), ('almost to the plane', 5, 175)):
                with self.subTest(name, kind=kind):
                    self.wipe()
                    stroke_id = self.add(kind, face_ring(0, -.3, .25, start, end))
                    s = self.one(.03, mirror=True)
                    self.assertTrue(s.closed)
                    self.assertEqual((s.id, set(s.member_ids)), (stroke_id, {stroke_id}))
                    self.assertAlmostEqual(length(s.points, True) / length(face_ring(0, -.3, .25), True), 1, delta=.05)
                    self.assertAlmostEqual(s.points[:, 0].min(), -.25, delta=.01)
                    self.assertAlmostEqual(s.points[:, 0].max(), .25, delta=.01)
        self.wipe()
        self.add('FLOW', face_ring(0, -.3, .25, 0, 180))
        self.assertFalse(any(s.closed for s in self.pair()))

    def test_off_centre_loop(self):
        """ARCHITECTURE 8.4 step 7: a closed LOOP that crosses the plane gets no copy, and is counted when that copy
        would not have been a duplicate. off_centre_loops is cached by extract and by finish_drawing."""
        self.use_sphere()
        self.props.mirror_x = True
        self.add('LOOP', face_ring(.15, -.3, .25), closed=True)
        self.assert_no_copy(.02)
        self.assertEqual(self.api.off_centre_loops(self.ctx), 1)
        self.assertEqual(bpy.ops.retopro.guides_clear(kind='ALL'), {'FINISHED'})
        self.finish_session()
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0)
        self.add('LOOP', face_ring(-.15, .3, .25), closed=True)
        self.finish_session()
        self.assertEqual(self.api.off_centre_loops(self.ctx), 1)

    def test_closed_flow_across_the_plane(self):
        """ARCHITECTURE 8.4 step 7: a copy is closed only if the original was closed and does not cross. The exception
        for crossing rings is about LOOP only."""
        self.use_sphere()
        self.add('FLOW', face_ring(.15, -.3, .25), closed=True)
        strokes = self.extract(.02, mirror=True)
        copies = [s for s in strokes if s.mirrored]
        self.assertEqual(len(strokes) - len(copies), 1)
        self.assertTrue(copies)
        self.assertFalse(any(s.closed for s in copies))


# -- fingerprint, radii, adherence -----------------------------------------------------------------------------------

class Lookups(GuidesSpec):
    def test_fingerprint(self):
        """ARCHITECTURE 8.4: points, kind, per-stroke values and mirror_x count, for the given kinds only."""
        self.use_sphere()
        guides = ('FLOW', 'LOOP', 'DENSITY')
        self.add('FLOW', face_line((-.4, 0), (.4, 0)))
        seen = [self.api.fingerprint(self.ctx, guides)]
        self.assertIsInstance(seen[0], str)
        self.assertTrue(seen[0])

        def same(what):
            self.assertEqual(self.api.fingerprint(self.ctx, guides), seen[-1], what)

        def different(what):
            seen.append(self.api.fingerprint(self.ctx, guides))
            self.assertEqual(len(set(seen)), len(seen), what)
        same('nothing changed')
        self.extract()
        same('extract is not a change')
        self.props.strength, self.props.show_flow = .3, False
        same('settings for new strokes and visibility are not a change')
        self.add('SEAM', face_line((-.4, .2), (.4, .2)))
        same('another kind')
        self.add('LOOP', face_ring(0, -.4, .2), closed=True)
        different('a new stroke')
        drawing = self.guide_object().data.layers['Flow'].frames[0].drawing
        drawing.strokes[0].points[3].position = tuple(face(-.3, .05))
        different('a moved point')
        drawing.attributes['retopro_strength'].data[0].value = .5
        different('a value of a stroke')
        ob = self.guide_object()
        drawing.strokes[0].material_index = next(i for i, m in enumerate(ob.data.materials)
                                                 if m.get('retopro_guide_type') == 'LOOP')
        different('the kind of a stroke')
        self.props.mirror_x = True
        different('mirror_x')

    def test_loop_radii(self):
        """ARCHITECTURE 8.4: world length / 2 pi of each closed LOOP stroke, by id."""
        self.use_capsule(Matrix.Scale(2, 4))
        ring = self.add('LOOP', arm(0, 358) * 2, closed=True)
        self.add('LOOP', arm(0, 90, z=1) * 2)
        self.add('FLOW', arm(0, 358, z=-1) * 2, closed=True)
        radii = self.api.loop_radii(self.ctx)
        self.assertEqual(set(radii), {ring})
        self.assertAlmostEqual(radii[ring], 1.0, delta=.02)

    def test_loop_radii_of_two_halves(self):
        """ARCHITECTURE 9.2 uses loop_radii to warn about loops that are too small before the run.

        AMBIGUOUS: "per closed LOOP stroke" does not say whether two halves that extract joins count. A ring round a
        limb is always drawn as halves (8.4 step 3), so the warning would miss it otherwise: they should
        count as one."""
        self.use_capsule()
        ids = {self.add('LOOP', arm(-170, -10)), self.add('LOOP', arm(10, 170))}
        radii = self.api.loop_radii(self.ctx)
        self.assertEqual(len(radii), 1)
        self.assertLessEqual(set(radii), ids)
        self.assertAlmostEqual(next(iter(radii.values())), .5, delta=.03)

    def test_show_adherence(self):
        """ARCHITECTURE 4 and 8.4: partly and not_followed are tinted magenta, {} clears. The type, the values and the
        fingerprint stay, or the finished result would be out of date at once (9.2)."""
        self.use_sphere()
        names = ('followed', 'partly', 'not_followed', 'ignored')
        ids = {n: self.add('FLOW', face_line((-.4, v), (.4, v))) for n, v in zip(names, (-.4, -.1, .2, .5))}
        key, before = self.api.fingerprint(self.ctx, KINDS), self.extract()

        def colour(name):
            return self.stored(ids[name]).colour
        self.api.show_adherence(self.ctx, {ids['followed']: 'followed', ids['partly']: 'partly',
                                           ids['not_followed']: 'not_followed', 987654: 'not_followed'})
        np.testing.assert_allclose(colour('followed'), COLOURS['FLOW'][:3], atol=.01)
        np.testing.assert_allclose(colour('ignored'), COLOURS['FLOW'][:3], atol=.01)      # not in the dict
        self.assertLess(np.abs(colour('not_followed') - MAGENTA).max(), .2)
        # AMBIGUOUS: section 8.4 says that `partly` is tinted, section 4 gives a colour only for "not followed".
        self.assertGreater(np.abs(colour('partly') - COLOURS['FLOW'][:3]).max(), .1)
        self.assertEqual(self.api.counts(self.ctx)['FLOW'], 4)
        self.assertEqual(self.api.fingerprint(self.ctx, KINDS), key)
        self.assertEqual(self.describe(self.extract()), self.describe(before))
        self.api.show_adherence(self.ctx, {ids['not_followed']: 'followed'})
        np.testing.assert_allclose(colour('not_followed'), COLOURS['FLOW'][:3], atol=.01)
        self.api.show_adherence(self.ctx, {ids['partly']: 'not_followed'})
        self.api.show_adherence(self.ctx, {})
        for name in names:
            np.testing.assert_allclose(colour(name), COLOURS['FLOW'][:3], atol=.01, err_msg=name)

    def test_adherence_without_strokes(self):
        """ARCHITECTURE 1, rule 8: nothing to tint is not an error."""
        self.api.show_adherence(self.ctx, {})
        self.use_sphere()
        self.api.show_adherence(self.ctx, {1: 'not_followed'})
        self.assertFalse(self.api.has_strokes(self.ctx))


# -- drawing with the stock brush ------------------------------------------------------------------------------------

class Drawing(GuidesSpec):
    """ARCHITECTURE 8.5. The strokes come from bpy.ops.grease_pencil.brush_stroke: the real brush, without a mouse."""

    def test_four_markers(self):
        """PLAN 3: four colour-coded markers. ARCHITECTURE 13, A3: real brush strokes for all four types."""
        source = self.use_sphere()
        self.props.strength, self.props.influence, self.props.density = .5, 4, .75
        lines = {k: face_line((-.4, v), (.4, v), 40) for k, v in zip(KINDS, (-.45, -.15, .15, .45))}
        with self.assert_source_untouched(source), self.viewport() as view:
            self.look(view)
            for kind, line in lines.items():
                self.start(kind)
                self.assertEqual(self.props.active_kind, kind)
                self.brush(view, line)
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
        self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(KINDS, 1))
        for stroke in self.drawn():
            with self.subTest(stroke.kind):
                self.assertEqual(stroke.layer, LABELS[stroke.kind])
                self.assertFalse(stroke.hidden, 'a blank brush draws invisible strokes')
                self.assertGreater(len(stroke.points), 25, 'the brush must not simplify')
                self.assertLess(nearest(stroke.points, lines[stroke.kind]).max(), .05)
                # AMBIGUOUS: 8.3 stamps every stroke with all values, 5.1 says that strength and influence are for new
                # Flow and Loop strokes and density for new Density strokes. Only what belongs to the type is checked.
                if stroke.kind in ('FLOW', 'LOOP'):
                    np.testing.assert_allclose((stroke.strength, stroke.influence), (.5, 4), atol=1e-5)
                elif stroke.kind == 'DENSITY':
                    self.assertAlmostEqual(stroke.density, .75, 5)
        self.assertEqual({s.kind for s in self.extract()}, set(KINDS))
        self.assertLess(max(self.off_surface(s.points) for s in self.extract()), 1e-3)

    def test_state_while_drawing(self):
        """ARCHITECTURE 8.5: active and selected objects, layer and material of the marker, and the tool settings."""
        source = self.use_sphere()
        settings = self.ctx.tool_settings
        with self.viewport():
            for kind in KINDS:
                with self.subTest(kind):
                    self.start(kind)
                    ob = self.guide_object()
                    self.assertEqual(self.ctx.view_layer.objects.active, ob)
                    self.assertEqual(set(self.ctx.selected_objects), {source, ob})
                    self.assertEqual(ob.data.layers.active.name, LABELS[kind])
                    self.assertEqual(ob.active_material.get('retopro_guide_type'), kind)
            self.assertEqual(settings.gpencil_stroke_placement_view3d, 'SURFACE')
            self.assertAlmostEqual(settings.gpencil_surface_offset, .001 * self.diagonal(), 5)
            self.assertTrue(settings.use_gpencil_project_only_selected)
            self.assertFalse(settings.use_gpencil_automerge_strokes)
            self.assertFalse(settings.use_keyframe_insert_auto)
            self.assertTrue(self.api.is_drawing(self.ctx))

    def test_brush(self):
        """ARCHITECTURE 4 and 8.5: the brush `RetoPro Marker`, its settings, and its size per marker in local units."""
        matrix = Matrix.Scale(2, 4)
        self.use_sphere(matrix)
        self.props.density_radius = .05
        with self.viewport():
            for kind, size in (('FLOW', .012), ('LOOP', .012), ('SEAM', .012), ('DENSITY', 2 * .05)):
                with self.subTest(kind):
                    self.start(kind)
                    brush = self.ctx.tool_settings.gpencil_paint.brush
                    self.assertTrue(brush.name.startswith('RetoPro Marker'), brush.name)
                    self.assertEqual(brush.use_locked_size, 'SCENE')
                    self.assertAlmostEqual(brush.unprojected_size / self.diagonal(), size, 4)
            self.start('DENSITY')
            brush = self.ctx.tool_settings.gpencil_paint.brush
            self.props.density_radius = .1
            self.assertAlmostEqual(brush.unprojected_size / self.diagonal(), .2, 4)
            self.assertEqual(brush.gpencil_settings.stroke_type, 'STROKE')
            self.assertAlmostEqual(brush.gpencil_settings.hardness, 1, 5)
            self.assertAlmostEqual(brush.gpencil_settings.active_smooth_factor, .35, 5)
            self.assertEqual(brush.gpencil_settings.simplify_factor, 0)
            self.assertFalse(brush.gpencil_settings.use_settings_postprocess)
            self.assertFalse(brush.use_pressure_size or brush.use_pressure_strength, 'pen pressure is ignored (8.2)')
            self.assertEqual(len([b for b in bpy.data.brushes if b.name.startswith('RetoPro Marker')]), 1)

    def test_changing_the_marker_property(self):
        """ARCHITECTURE 8.1 and 8.3: switching the marker sets layer and material and stamps what was drawn before."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            self.assertEqual(self.drawn()[0].id, 0, 'Blender does not tell the addon about a new stroke')
            self.props.active_kind = 'SEAM'
            self.assertGreater(self.drawn()[0].id, 0)
            self.brush(view, face_line((-.4, .3), (.4, .3), 40))
            bpy.ops.retopro.guides_finish()
        self.assertEqual([(s.kind, s.layer) for s in self.drawn()], [('FLOW', 'Flow'), ('SEAM', 'Seam')])

    def test_settings_changed_between_strokes(self):
        """ARCHITECTURE 8.3 and 13, A3: stamping when settings change between strokes."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            for strength, v in ((.75, -.3), (.5, 0), (.25, .3)):
                self.props.strength = strength
                self.brush(view, face_line((-.4, v), (.4, v), 40))
            bpy.ops.retopro.guides_finish()
        self.assertEqual([round(s.strength, 4) for s in self.drawn()], [.75, .5, .25])
        self.assertEqual(len(self.api.stroke_ids(self.ctx)), 3)

    def test_painted_width_is_the_density_radius(self):
        """ARCHITECTURE 5.1, 8.2, 8.5: density_radius is a share of the diagonal, and the painted width is exactly the
        affected area. Pen pressure changes nothing. The source is scaled by 2."""
        matrix = Matrix.Scale(2, 4)
        self.use_sphere(matrix)
        self.props.density_radius = .05
        with self.viewport() as view:
            self.look(view, distance=10)
            self.start('DENSITY')
            self.brush(view, 2 * face_line((-.4, 0), (.4, 0), 40), pressure=lambda t: .1 + .9 * t)
            bpy.ops.retopro.guides_finish()
        stroke = self.drawn()[0]
        self.assertLess(np.ptp(stroke.radius), .02 * stroke.radius.mean())
        self.assertLess(np.ptp(stroke.opacity), .02)
        world_diagonal = 2 * self.diagonal()
        self.assertAlmostEqual(self.one(.06).radius / world_diagonal, .05, delta=.003)

    def test_turned_and_scaled_source(self):
        """ARCHITECTURE 13, A3: scaled and rotated source."""
        matrix = PLACED @ Matrix.Diagonal((2, 1.5, 2, 1))
        self.use_sphere(matrix)
        line = transform(matrix, face_line((-.4, -.2), (.4, .3), 40))
        with self.viewport() as view:
            self.look(view, matrix.to_3x3() @ Vector((0, -1, 0)), 10)
            self.start('FLOW')
            self.brush(view, line)
            bpy.ops.retopro.guides_finish()
        self.assertLess(nearest(self.drawn()[0].points, line).max(), .1)
        self.assertLess(self.off_surface(self.drawn()[0].points), .04)
        self.assertAlmostEqual(length(self.one(.05).points) / length(line), 1, delta=.06)

    def test_occluder(self):
        """ARCHITECTURE 8.5 and 13, A3: an object in front of the sculpt does not catch the strokes."""
        self.use_sphere()
        wall = assets.to_object('Wall', *assets.cube(2, (2, .01, 2)))
        wall.location = (0, -1.8, 0)
        wall.select_set(True)
        self.ctx.view_layer.update()
        line = face_line((-.4, 0), (.4, 0), 40)
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, line)
            bpy.ops.retopro.guides_finish()
        self.assertLess(self.off_surface(self.drawn()[0].points), .05)

    def test_off_the_silhouette(self):
        """ARCHITECTURE 8.4 step 2 and 13, A3: a stroke that runs off the silhouette ends there."""
        self.use_sphere()
        x = np.linspace(.2, 1.6, 80)
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, np.stack([x, 0 * x - 1, 0 * x], 1))
            bpy.ops.retopro.guides_finish()
        strokes = self.extract(.03)
        self.assertTrue(strokes)
        self.assertEqual(len({s.id for s in strokes}), 1)
        points = np.vstack([s.points for s in strokes])
        self.assertLess(self.off_surface(points), 1e-3)
        self.assertLess(points[:, 0].min(), .25)
        self.assertLess(points[:, 1].max(), .3, 'nothing may land on the far side')

    def test_two_views_of_a_limb(self):
        """ARCHITECTURE 13, A3: two half rings drawn from opposite views of a capsule give one closed stroke with both
        ids in member_ids."""
        self.use_capsule()
        with self.viewport() as view:
            self.start('LOOP')
            for side, half in (((0, -1, 0), arm(-168, -12)), ((0, 1, 0), arm(12, 168))):
                self.look(view, side, 2)       # close, because the depth is read per pixel
                self.brush(view, half)
            bpy.ops.retopro.guides_finish()
        ids = self.api.stroke_ids(self.ctx)
        self.assertEqual(len(ids), 2)
        s = self.one(.04)
        self.assertTrue(s.closed)
        self.assertEqual((s.id, set(s.member_ids)), (min(ids), ids))
        self.assertAlmostEqual(length(s.points, True) / math.pi, 1, delta=.05)

    def test_autokey(self):
        """ARCHITECTURE 8.1: auto-key is off while drawing, so the guides exist at every frame. It is on again later."""
        self.use_sphere()
        self.ctx.tool_settings.use_keyframe_insert_auto = True
        self.ctx.scene.frame_set(10)
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            self.ctx.scene.frame_set(20)
            self.brush(view, face_line((-.4, .3), (.4, .3), 40))
            bpy.ops.retopro.guides_finish()
        self.assertTrue(self.ctx.tool_settings.use_keyframe_insert_auto)
        for layer in self.guide_object().data.layers:
            self.assertEqual([f.frame_number for f in layer.frames], [-100000])
        self.ctx.scene.frame_set(1)
        self.assertEqual(len(self.extract()), 2)

    def test_erase(self):
        """PLAN 3: erase. ARCHITECTURE 7.3: guides_erase works under temp_override; 8.3: halves keep their values."""
        self.use_sphere()
        self.add('FLOW', face_line((-.5, 0), (.5, 0), 120), strength=.25, influence=3)
        count = sum(len(s.points) for s in self.drawn())
        with self.viewport() as view:
            self.look(view)
            self.assertEqual(bpy.ops.retopro.guides_erase(), {'FINISHED'})
            self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.brush(view, face_line((0, -.3), (0, .3), 40))
            left = self.drawn()
            self.assertLess(sum(len(s.points) for s in left), count)
            self.assertLessEqual(self.api.counts(self.ctx)['FLOW'], 2, 'the drag must not draw')
            self.start('LOOP')                 # drawing works again
            self.brush(view, face_line((-.4, .5), (.4, .5), 40))
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
        self.assertEqual(self.api.counts(self.ctx)['LOOP'], 1)
        flow = [s for s in self.drawn() if s.kind == 'FLOW']
        self.assertEqual(len({s.id for s in flow}), len(flow))
        self.assertTrue(all((round(s.strength, 4), round(s.influence, 4)) == (.25, 3) for s in flow))
        self.assertEqual((self.ctx.mode, self.api.is_drawing(self.ctx)), ('OBJECT', False))

    def test_stock_eraser(self):
        """ARCHITECTURE 8.5: Ctrl-drag erases in the stock tool, because the guide object stays editable."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.5, 0), (.5, 0), 60))
            before = sum(len(s.points) for s in self.drawn())
            self.assertGreater(before, 0)
            self.brush(view, face_line((0, -.3), (0, .3), 40), brush_toggle='ERASE')
            self.assertLess(sum(len(s.points) for s in self.drawn()), before)
            bpy.ops.retopro.guides_finish()

    def test_undo_of_a_stroke(self):
        """ARCHITECTURE 13, A3: undo of a stroke. Background Blender needs the undo steps to be pushed by hand."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            bpy.ops.ed.undo_push(message='First stroke')
            self.brush(view, face_line((-.4, .3), (.4, .3), 40))
            bpy.ops.ed.undo_push(message='Second stroke')
            self.assertEqual(self.api.counts(self.ctx)['FLOW'], 2)
            bpy.ops.ed.undo()
        self.assertEqual(self.api.counts(self.ctx)['FLOW'], 1)
        self.assertTrue(self.api.is_drawing(self.ctx))
        self.api.finish_drawing(self.ctx)
        self.assertEqual((len(self.extract()), self.ctx.mode), (1, 'OBJECT'))

    def test_clearing_everything_removes_the_brush(self):
        """ARCHITECTURE 8.5: the marker brush is removed when guides are cleared entirely."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            bpy.ops.retopro.guides_finish()
            self.assertTrue([b for b in bpy.data.brushes if b.name.startswith('RetoPro Marker')])
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='ALL'), {'FINISHED'})
            self.assertFalse([b for b in bpy.data.brushes if b.name.startswith('RetoPro Marker')])
            self.start('LOOP')                 # and it comes back when it is needed
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            bpy.ops.retopro.guides_finish()
        self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 1, 'DENSITY': 0, 'SEAM': 0})

    def test_clearing_while_drawing(self):
        """ARCHITECTURE 7.2: Clear is on the screen while drawing, too. Drawing goes on or ends cleanly."""
        self.use_sphere()
        with self.viewport() as view:
            self.look(view)
            for kind in ('FLOW', 'ALL'):
                self.start('FLOW')
                self.brush(view, face_line((-.4, 0), (.4, 0), 40))
                self.assertEqual(bpy.ops.retopro.guides_clear(kind=kind), {'FINISHED'})
                self.assertFalse(self.api.has_strokes(self.ctx))
                self.api.finish_drawing(self.ctx)
                self.assertEqual((self.ctx.mode, self.api.is_drawing(self.ctx)), ('OBJECT', False))


# -- what drawing changes is put back --------------------------------------------------------------------------------

class Restoring(GuidesSpec):
    def user_setup(self, view):
        """A user with settings and a brush of his own, another active object and his own Grease Pencil drawing."""
        scene, layer = self.ctx.scene, self.ctx.view_layer
        doodle = bpy.data.objects.new('Doodle', bpy.data.grease_pencils.new('Doodle'))
        prop = assets.to_object('Prop', *assets.cube(2))
        prop.location = (5, 0, 0)
        scene.collection.objects.link(doodle)
        layer.update()
        layer.objects.active = doodle
        bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
        bpy.ops.wm.tool_set_by_id(name='builtin.brush')
        bpy.ops.brush.asset_activate(
            asset_library_type='ESSENTIALS',
            relative_asset_identifier='brushes/essentials_brushes-gp_draw.blend/Brush/Pencil')
        bpy.ops.object.mode_set(mode='OBJECT')
        settings = self.ctx.tool_settings
        settings.gpencil_stroke_placement_view3d = 'CURSOR'
        settings.gpencil_surface_offset = .123
        settings.use_gpencil_project_only_selected = False
        settings.use_gpencil_automerge_strokes = True
        settings.use_keyframe_insert_auto = True
        for obj in (doodle, prop):
            obj.select_set(True)
        layer.objects.active = prop

    def user_state(self) -> dict:
        """Everything that `guides_draw` may change: all tool settings, the brush, selection, active object, mode."""
        paint = self.ctx.tool_settings.gpencil_paint
        reference = paint.brush_asset_reference
        return {**dump(self.ctx.tool_settings, path='tool_settings', depth=3),
                'brush': (reference.asset_library_type, reference.relative_asset_identifier.replace('\\', '/')),
                'active': getattr(self.ctx.view_layer.objects.active, 'name', None),
                'selected': sorted(o.name for o in self.ctx.view_layer.objects if o.select_get()),
                'mode': self.ctx.mode}

    @staticmethod
    def changes(before: dict, after: dict) -> dict:
        return {k: (before.get(k), after.get(k)) for k in {**before, **after} if before.get(k) != after.get(k)}

    def assert_restored(self, before: dict) -> None:
        self.assertEqual(self.changes(before, self.user_state()), {}, '(before, after)')
        self.assertEqual((self.runtime.drawing, self.props.session_json), (None, ''))
        self.assertFalse(self.api.is_drawing(self.ctx))

    @contextlib.contextmanager
    def drawing_session(self):
        """The user's setup, then one stroke. Yields the state before, with drawing still going on."""
        self.use_sphere()
        with self.viewport() as view:
            self.user_setup(view)
            self.look(view)
            before = self.user_state()
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            self.assertNotEqual(self.user_state(), before)
            yield before

    def test_finish(self):
        """ARCHITECTURE 8.5 and 13, A3: everything is restored on finish, by the operator and by the api."""
        with self.drawing_session() as before:
            self.start('DENSITY')              # another marker does not overwrite the record
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
            self.assert_restored(before)
            self.start('LOOP')
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
            self.api.finish_drawing(self.ctx)  # once more does nothing
            self.assert_restored(before)

    def test_record(self):
        """ARCHITECTURE 8.5 and 5.3: one dict of strings and numbers, in runtime.drawing and in session_json."""
        with self.drawing_session():
            record = self.runtime.drawing
            self.assertIsInstance(record, dict)
            self.assertTrue(record)
            self.assertEqual(json.loads(self.props.session_json), json.loads(json.dumps(record)))
            self.api.finish_drawing(self.ctx)
        self.assertEqual((self.runtime.drawing, self.props.session_json), (None, ''))

    def test_is_drawing(self):
        """ARCHITECTURE 8.5: true while either record is not empty, or our guide object is active and in draw mode."""
        self.use_sphere()
        self.props.session_json = '{"mode": "OBJECT"}'
        self.assertTrue(self.api.is_drawing(self.ctx))
        self.props.session_json = ''
        self.runtime.drawing = {'mode': 'OBJECT'}
        self.assertTrue(self.api.is_drawing(self.ctx))
        self.runtime.drawing = None
        self.assertFalse(self.api.is_drawing(self.ctx))
        self.finish_session()

    def test_somebody_elses_drawing_is_left_alone(self):
        """ARCHITECTURE 8.5: finish_drawing leaves draw mode only when our guide object is in it."""
        self.use_sphere()
        with self.viewport() as view:
            self.user_setup(view)
            self.ctx.view_layer.objects.active = bpy.data.objects['Doodle']
            bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
            self.assertFalse(self.api.is_drawing(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')
            bpy.ops.object.mode_set(mode='OBJECT')

    def test_left_by_hand(self):
        """ARCHITECTURE 8.5 and 13, A3: the user leaves the mode by hand. The record stays until drawing is finished."""
        with self.drawing_session() as before:
            bpy.ops.object.mode_set(mode='OBJECT')
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
        self.assertGreater(self.drawn()[0].id, 0, 'the strokes are stamped')

    def test_reload_while_drawing(self):
        """ARCHITECTURE 5.1, 8.5 and 13, A3: save and reload while drawing. Only session_json is left then."""
        with self.drawing_session() as before:
            self.reload()
        self.assertIsNone(self.runtime.drawing)
        self.assertTrue(self.props.session_json)
        self.assertTrue(self.api.is_drawing(self.ctx))
        with self.viewport():
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
        self.assertEqual(self.api.counts(self.ctx)['FLOW'], 1)

    def undo_past_the_start(self, *, first_time: bool) -> tuple[dict, dict]:
        """Draw, undo that, finish. Returns the user's state before and after."""
        self.use_sphere()
        if not first_time:
            self.add('FLOW', face_line((-.4, -.3), (.4, -.3)))
        with self.viewport() as view:
            self.user_setup(view)
            self.look(view)
            before = self.user_state()
            bpy.ops.ed.undo_push(message='Before drawing')
            self.start('FLOW')
            bpy.ops.ed.undo_push(message='Draw')
            bpy.ops.ed.undo()
            self.assertEqual(self.props.session_json, '')
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assertEqual((self.runtime.drawing, self.props.session_json), (None, ''))
            self.assertFalse(self.api.is_drawing(self.ctx))
            return before, self.user_state()

    def test_undo_past_the_start(self):
        """ARCHITECTURE 8.5 and 13, A3: undo empties session_json, but Blender keeps the changed tool settings. Here
        the guide object was there before, so everything can be restored in the usual way."""
        before, after = self.undo_past_the_start(first_time=False)
        self.assertEqual(self.changes(before, after), {}, '(before, after)')

    def test_undo_past_the_very_first_start(self):
        """ARCHITECTURE 8.5 and 13, A3: the same, but the undo also takes away the new guide object."""
        before, after = self.undo_past_the_start(first_time=True)
        self.assertEqual({k: v for k, v in self.changes(before, after).items() if 'brush' not in k}, {})

    def test_undo_past_the_very_first_start_restores_the_brush(self):
        """ARCHITECTURE 8.5 and 13, A3: everything is restored, the previous brush as well.

        AMBIGUOUS: Blender activates a Grease Pencil brush only in draw mode, and after this undo there is no guide
        object left to enter it with. The reading here: "everything" includes the brush, so that the marker does not
        stay in the user's own drawings."""
        before, after = self.undo_past_the_start(first_time=True)
        self.assertEqual(after['brush'], before['brush'])

    def test_from_sculpt_mode(self):
        """ARCHITECTURE 8.5: the record holds the mode.

        AMBIGUOUS: the text does not say what happens with the recorded mode. The reading here: like everything else in
        the record it is restored, so an artist who came from Sculpt Mode is back in it."""
        source = self.use_sphere()
        with self.viewport() as view:
            self.user_setup(view)
            for obj in self.ctx.selected_objects:
                obj.select_set(False)
            source.select_set(True)
            self.ctx.view_layer.objects.active = source
            bpy.ops.object.mode_set(mode='SCULPT')
            before = self.user_state()
            self.start('FLOW')
            self.assertEqual(source.mode, 'OBJECT')
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
            self.assert_restored(before)

    def test_restores_what_still_exists(self):
        """ARCHITECTURE 8.5: finish_drawing restores what still exists. The active object of before was deleted."""
        with self.drawing_session() as before:
            bpy.ops.object.mode_set(mode='OBJECT')
            self.delete_like_user(bpy.data.objects['Prop'])
            self.api.finish_drawing(self.ctx)
            after = self.user_state()
        self.assertEqual((self.runtime.drawing, self.props.session_json, self.ctx.mode), (None, '', 'OBJECT'))
        self.assertIn('Doodle', after['selected'])
        self.assertEqual({k: v for k, v in after.items() if k.startswith('tool_settings') or k == 'brush'},
                         {k: v for k, v in before.items() if k.startswith('tool_settings') or k == 'brush'})

    def test_source_deleted_while_drawing(self):
        """ARCHITECTURE 5.3 and 8.4: finish_drawing is safe at any time, also when the source is gone."""
        with self.drawing_session() as before:
            bpy.ops.object.mode_set(mode='OBJECT')
            self.delete_like_user(self.source)
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_preferences(self):
        """PLAN 6 and ARCHITECTURE 12.6: Blender's preferences are never modified, around draw and finish."""
        source = self.use_sphere()
        with self.assert_preferences_untouched(), self.assert_source_untouched(source), self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            self.assertEqual(bpy.ops.retopro.guides_erase(), {'FINISHED'})
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
            self.assertEqual(bpy.ops.retopro.guides_clear(kind='ALL'), {'FINISHED'})


# -- the screen ------------------------------------------------------------------------------------------------------

class Screen(GuidesSpec):
    def screen(self) -> list:
        self.settings.wizard.step = 'GUIDES'
        self.settings.wizard.furthest = max(1, self.settings.wizard.furthest)
        return self.draw_wizard()

    @staticmethod
    def operators(drawn, name: str) -> list:
        return [d for d in drawn if d.what == 'retopro.' + name]

    def test_elements(self):
        """PLAN 3 and ARCHITECTURE 7.2: four markers, Draw, Erase, Mirror X, visibility per type, Clear, the tip."""
        self.use_sphere()
        drawn = self.screen()
        offered = set()
        for d in drawn:
            if d.what == 'active_kind':
                offered |= {d.args['value']} if 'value' in d.args else set(KINDS)
            elif d.what == 'retopro.guides_draw' and 'kind' in d.props:
                offered.add(d.props['kind'])
        self.assertEqual(offered, set(KINDS))
        self.assertTrue(self.operators(drawn, 'guides_draw'))
        self.assertFalse(self.operators(drawn, 'guides_finish'), 'Finish is shown only while drawing')
        self.assertTrue(self.operators(drawn, 'guides_erase'))
        names = {d.what for d in drawn}
        self.assertLessEqual({'mirror_x', 'show_flow', 'show_loop', 'show_density', 'show_seam'}, names)
        self.assertIn('Few strokes work best: rings at eyes and mouth, one line down each limb', screen_text(drawn))

    def test_clear_buttons(self):
        """ARCHITECTURE 7.2: Clear for this type and for all."""
        self.use_sphere()
        for kind in KINDS:
            self.props.active_kind = kind
            offered = {d.props.get('kind', 'ALL') for d in self.operators(self.screen(), 'guides_clear')}
            self.assertLessEqual({kind, 'ALL'}, offered)

    def test_settings_of_the_active_marker_only(self):
        """ARCHITECTURE 7.2: settings of the active marker only."""
        self.use_sphere()
        for kind, wanted in dict(FLOW={'strength', 'influence'}, LOOP={'strength', 'influence'},
                                 DENSITY={'density', 'density_radius'}, SEAM=set()).items():
            self.props.active_kind = kind
            shown = {d.what for d in self.screen() if d.call in ('prop', 'prop_enum')}
            self.assertEqual(shown & {'strength', 'influence', 'density', 'density_radius'}, wanted, kind)

    def test_tip_about_limbs(self):
        """ARCHITECTURE 7.2: the tip about the two halves of a ring, for Loop and Seam."""
        self.use_sphere()
        tip = ('Rings around limbs: draw the front half, turn the view, draw the back half. The halves join by '
               'themselves')
        for kind in KINDS:
            self.props.active_kind = kind
            check = self.assertIn if kind in ('LOOP', 'SEAM') else self.assertNotIn
            check(tip, screen_text(self.screen()))

    def test_off_centre_warning(self):
        """ARCHITECTURE 7.2 and 8.4 step 7: the warning about a loop that crosses the mirror plane off-centre."""
        self.use_sphere()
        self.props.mirror_x = True
        self.assertNotIn(OFF_CENTRE, screen_text(self.screen()))
        self.add('LOOP', face_ring(.15, -.3, .25), closed=True)
        self.finish_session()
        self.assertIn(OFF_CENTRE, screen_text(self.screen()))
        self.wipe()
        self.finish_session()
        self.assertNotIn(OFF_CENTRE, screen_text(self.screen()))

    def test_no_off_centre_warning_without_mirroring(self):
        """ARCHITECTURE 8.4 step 7: the check belongs to mirroring.

        AMBIGUOUS: the documents do not say what off_centre_loops returns while both mirror_x and symmetry_x are off.
        The reading here: 0, because there is no mirror plane then."""
        self.use_sphere()
        self.add('LOOP', face_ring(.15, -.3, .25), closed=True)
        self.finish_session()
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0)
        self.assertNotIn(OFF_CENTRE, screen_text(self.screen()))

    def test_while_drawing(self):
        """ARCHITECTURE 7.2: Finish instead of Draw while is_drawing. All states draw through the checking layout."""
        self.use_sphere()
        with self.viewport():
            self.start('LOOP')
        drawn = self.screen()
        self.assertTrue(self.operators(drawn, 'guides_finish'))
        self.assertFalse([d for d in self.operators(drawn, 'guides_draw') if d.text == 'Draw'])
        with self.viewport():
            bpy.ops.retopro.guides_finish()
        self.assertFalse(self.operators(self.screen(), 'guides_finish'))

    def test_can_be_skipped(self):
        """PLAN 3: Guides can be skipped. ARCHITECTURE 7.2: the blocker is always empty; 6.8: stale is always ''."""
        def check():
            self.assertEqual((self.step.blocker(self.ctx), self.step.stale(self.ctx)), ('', ''))
        check()
        source = self.use_sphere()
        check()
        self.settings.wizard.step = 'GUIDES'
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'GENERATE')
        self.api.ensure(self.ctx)
        self.delete_like_user(source)
        check()

    def test_enter_and_leave(self):
        """ARCHITECTURE 7.2: enter shows source and guides and hides the low; leave finishes drawing and stamps."""
        source = self.use_sphere()
        low = self.make_low(source, 200, uv=False)
        ob = self.api.ensure(self.ctx)
        source.hide_set(True)
        ob.hide_set(True)
        self.step.enter(self.ctx)
        self.assertEqual([o.visible_get() for o in (source, ob, low)], [True, True, False])
        self.settings.wizard.step = 'GUIDES'
        self.props.strength = .5
        with self.viewport() as view:
            self.look(view)
            self.start('FLOW')
            self.brush(view, face_line((-.4, 0), (.4, 0), 40))
            self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual((self.ctx.mode, self.api.is_drawing(self.ctx)), ('OBJECT', False))
        self.assertEqual((self.drawn()[0].id > 0, round(self.drawn()[0].strength, 4)), (True, .5))

    def test_enter_and_leave_without_a_source(self):
        """ARCHITECTURE 5.3 and 7.1: the hooks cope with a missing or deleted source."""
        self.step.enter(self.ctx)
        self.step.leave(self.ctx)
        source = self.use_sphere()
        self.api.ensure(self.ctx)
        self.delete_like_user(source)
        self.step.enter(self.ctx)
        self.step.leave(self.ctx)
        self.assertEqual(self.ctx.mode, 'OBJECT')

    def test_draw_writes_nothing(self):
        """ARCHITECTURE 7.1: draw and blocker write nothing: no new data, no stamping. In every state of the scene."""
        def snapshot():
            return ({name: len(getattr(bpy.data, name)) for name in
                     ('objects', 'materials', 'brushes', 'grease_pencils', 'meshes', 'images')},
                    [(s.id, s.kind, s.strength) for s in self.drawn()], self.runtime.message, self.runtime.drawing)

        def check():
            before = snapshot()
            for kind in KINDS:
                self.props.active_kind = kind
                stamped = snapshot()           # a new marker stamps; drawing the panel must not
                self.assertTrue(self.screen())
                self.step.blocker(self.ctx)
                self.assertEqual(snapshot(), stamped)
            return before
        check()
        source = self.use_sphere()
        self.assertEqual(check(), snapshot(), 'no guide object is created')
        self.props.active_kind = 'SEAM'
        self.draw_raw('FLOW', face_line((-.4, 0), (.4, 0)))
        self.screen()
        self.assertEqual(self.drawn()[0].id, 0, 'drawing the panel must not stamp')
        self.delete_like_user(self.guide_object())
        check()
        self.delete_like_user(source)
        check()

    def test_draw_is_cheap(self):
        """ARCHITECTURE 7.1 and 8.4: under 2 ms. The cheap lookups together, with 300 strokes on 82k triangles."""
        self.use_sphere(level=6)
        for i in range(300):
            self.draw_raw(KINDS[i % 4], face_line((-.5, i / 400 - .4), (.5, i / 400 - .4), 100))
        best = 1.0
        for _ in range(30):
            begin = time.perf_counter()
            self.step.blocker(self.ctx)
            self.api.counts(self.ctx)
            self.api.has_strokes(self.ctx)
            self.api.stroke_ids(self.ctx)
            self.api.is_drawing(self.ctx)
            self.api.off_centre_loops(self.ctx)
            best = min(best, time.perf_counter() - begin)
        self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(KINDS, 75))
        self.assertLess(best, .002)
