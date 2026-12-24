"""blender -b --python-exit-code 1 --python tests/run_tests.py   (extension must be enabled in prefs)"""
import importlib, os, sys, time, types, unittest
import bpy, numpy as np
from mathutils import Matrix

PKG = next(a.module for a in bpy.context.preferences.addons if a.module.endswith(".retopro_proto"))
mod = lambda n: importlib.import_module(f"{PKG}.{n}")
runtime, engines, mesh_io, op_remesh, ui = map(mod, ("runtime", "engines", "mesh_io", "op_remesh", "ui"))
Ev = lambda t: types.SimpleNamespace(type=t, value='PRESS')


class FakeLayout:
    """Records draw() and rejects unknown UILayout functions, parameters, icons, operators and props."""
    R = bpy.types.UILayout.bl_rna
    ICONS = {e.identifier for e in R.functions['label'].parameters['icon'].enum_items}
    def __init__(self, log, path=(), state=None): self.__dict__.update(log=log, path=path, st=dict(enabled=True, active=True), parent=state)
    def __setattr__(self, k, v):
        assert k in self.R.properties, k
        self.st[k] = v
    def live(self): return self.st['enabled'] and (self.parent is None or self.parent.live())
    def __getattr__(self, name):
        def call(*a, **kw):
            f = self.R.functions[name]
            known = {p.identifier for p in f.parameters}
            assert set(kw) <= known, (name, set(kw) - known)
            assert kw.get('icon', 'NONE') in self.ICONS, kw['icon']
            if name == 'prop': assert a[1] in a[0].bl_rna.properties, a[1]
            if name == 'operator': getattr(getattr(bpy.ops, a[0].split('.')[0]), a[0].split('.')[1]).get_rna_type()
            self.log.append((name, a[1] if name == 'prop' else (a[0] if a else kw.get('text')), self.live(), kw))
            kid = lambda: FakeLayout(self.log, self.path + (name,), self)
            return (kid(), kid()) if name == 'panel' else kid()
        return call

def draw():
    log = []
    ui.RETOPRO_PT_main.draw(types.SimpleNamespace(layout=FakeLayout(log)), bpy.context)
    return log

class T(unittest.TestCase):
    def setUp(self):
        for o in list(bpy.data.objects): bpy.data.objects.remove(o)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24)
        self.src = bpy.context.object
        self.s = bpy.context.scene.retopro
        self.s.source, self.s.engine, self.s.debug_fail = self.src, 'NATIVE', 'none'
        self.s.debug_steps, self.s.debug_step_ms = 5, 10
    def world(self, ob):
        dg = bpy.context.evaluated_depsgraph_get(); return mesh_io.read_object_triangles(ob, dg)
    def tearDown(self):
        self.assertIsNone(runtime.job)
        self.assertEqual([d for d in os.listdir(bpy.app.tempdir) if d.startswith("retopro_")], [])

    def test_execute_roundtrip_transform_and_modifier(self):
        for sx in (2.0, -2.0):
            with self.subTest(scale_x=sx):
                self.src.matrix_world = Matrix.LocRotScale((3, -2, 1), Matrix.Rotation(.7, 3, 'Y'), (sx, .5, 1))
                if not self.src.modifiers: self.src.modifiers.new("d", 'DISPLACE').strength = .2
                bpy.context.view_layer.update()
                self.assertEqual(bpy.ops.retopro.remesh(), {'FINISHED'})
                low = op_remesh.find_result(bpy.context)
                bpy.context.view_layer.update()
                a, ta = self.world(self.src); b, tb = self.world(low)
                self.assertLess(np.abs(a - b).max(), 1e-5)
                np.testing.assert_array_equal(np.sort(ta, 1), np.sort(tb, 1))
                vol = lambda c, t: np.einsum('ij,ij->i', c[t[:, 0]] - c.mean(0), np.cross(c[t[:, 1]] - c.mean(0), c[t[:, 2]] - c.mean(0))).sum()
                self.assertGreater(vol(a, ta), 0); self.assertGreater(vol(b, tb), 0)
        self.assertEqual(sum(o.retopro.is_generated for o in bpy.data.objects), 1)   # replaced, not duplicated

    def test_execute_engine_error_and_crash(self):
        for mode, text in (('error', "Parameterization failed"), ('crash', "SIGABRT")):
            self.s.debug_fail = mode
            with self.assertRaisesRegex(RuntimeError, text): bpy.ops.retopro.remesh()
            self.assertIn(text, runtime.last_error)

    def test_poll(self):
        self.s.source = None
        self.assertFalse(bpy.ops.retopro.remesh.poll())
        with self.assertRaisesRegex(RuntimeError, "Pick a high-res"): bpy.ops.retopro.remesh()

    # In -b, INVOKE_DEFAULT silently runs execute() and no events are dispatched. So run the scenario
    # inside a patched execute(): `op` is a real operator instance, only modal_handler_add is faked.
    def as_modal(self, scenario):
        cls, orig, out = op_remesh.RETOPRO_OT_remesh, op_remesh.RETOPRO_OT_remesh.execute, {}
        def execute(op, context):
            try:
                wm = context.window_manager; calls = []
                fake_wm = types.SimpleNamespace(event_timer_add=wm.event_timer_add, event_timer_remove=wm.event_timer_remove,
                                                windows=wm.windows, modal_handler_add=calls.append)
                self.ctx = types.SimpleNamespace(window_manager=fake_wm, window=context.window, scene=context.scene,
                    workspace=context.workspace, evaluated_depsgraph_get=context.evaluated_depsgraph_get)
                self.assertEqual(op.invoke(self.ctx, Ev('LEFTMOUSE')), {'RUNNING_MODAL'})
                self.assertEqual(calls, [op]); self.assertIsNotNone(op._timer)
                scenario(op)
            except BaseException as ex: out['ex'] = ex; op._cleanup(context)
            return {'FINISHED'}
        cls.execute = execute
        try: bpy.ops.retopro.remesh()
        finally: cls.execute = orig
        if 'ex' in out: raise out['ex']
    def pump(self, op, timeout=60):
        seen, t0 = [], time.time()
        while time.time() - t0 < timeout:
            r = op.modal(self.ctx, Ev('TIMER'))
            if runtime.job: seen.append(runtime.job.progress)
            if r != {'PASS_THROUGH'}: return r, seen
            time.sleep(.01)
        self.fail("timeout")

    def test_modal_success_and_ui(self):
        log = draw(); self.assertIn(('operator', 'retopro.remesh', True), [l[:3] for l in log])
        self.assertIn(('label', 'Generate the retopology first', False), [l[:3] for l in log])   # bake greyed out
        self.s.debug_steps, self.s.debug_step_ms = 20, 20
        def go(op):
            self.assertEqual(op.modal(self.ctx, Ev('MOUSEMOVE')), {'PASS_THROUGH'})
            self.assertFalse(bpy.ops.retopro.remesh.poll())                     # no second job
            self.assertIn('progress', [l[0] for l in draw()])
            r, seen = self.pump(op)
            self.assertEqual(r, {'FINISHED'}); self.assertGreater(len(set(seen)), 5); self.assertEqual(seen, sorted(seen))
            self.assertIsNone(op._timer)
        self.as_modal(go)
        self.assertIsNotNone(op_remesh.find_result(bpy.context))
        self.assertNotIn('Generate the retopology first', [l[1] for l in draw()])

    def test_modal_cancel_paths(self):
        for how in ('esc', 'button', 'cancel()'):
            self.s.debug_steps, self.s.debug_step_ms = 100, 100
            def go(op):
                proc = op._job._proc
                op.modal(self.ctx, Ev('TIMER')); self.assertIsNone(proc.poll())
                t = time.time()
                if how == 'esc': r = op.modal(self.ctx, Ev('ESC'))
                elif how == 'button': bpy.ops.retopro.cancel(); r = op.modal(self.ctx, Ev('TIMER'))
                else: op.cancel(self.ctx); r = {'CANCELLED'}
                self.assertEqual(r, {'CANCELLED'}); self.assertIsNotNone(proc.poll()); print("cancel", how, round(time.time() - t, 3), "s")
            self.as_modal(go)
            self.assertIsNone(op_remesh.find_result(bpy.context))

    def test_modal_source_deleted(self):
        def go(op):
            bpy.data.objects.remove(self.src)
            r, _ = self.pump(op); print("source deleted ->", r, runtime.last_error)
            self.assertEqual(r, {'CANCELLED'})
        with self.assertRaisesRegex(RuntimeError, "was deleted"): self.as_modal(go)

    def test_quadriflow_subprocess(self):
        self.s.engine, self.s.target_faces = 'QUADRIFLOW', 500
        t = time.time(); self.assertEqual(bpy.ops.retopro.remesh(), {'FINISHED'})
        me = op_remesh.find_result(bpy.context).data
        print("quadriflow subprocess", round(time.time() - t, 2), "s", len(me.polygons), "faces, all quads:", all(len(p.vertices) == 4 for p in me.polygons))

    def test_1M_quadriflow_and_cancel(self):
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__))); from gen import blob
        self.s.source = self.src = blob(mesh_io, 500); self.s.engine, self.s.target_faces = 'QUADRIFLOW', 5000
        t = time.time(); self.assertEqual(bpy.ops.retopro.remesh(), {'FINISHED'})
        low = op_remesh.find_result(bpy.context); co = self.world(low)[0]
        print("1M quadriflow via addon", round(time.time() - t, 2), "s", len(low.data.polygons), "faces, max |co|", round(float(np.abs(co).max()), 3), flush=True)
        self.assertLess(np.abs(co).max(), 1.3); self.assertGreater(np.abs(co).max(), .9)
        def go(op):
            t = time.time()
            while time.time() - t < 3: op.modal(self.ctx, Ev('TIMER')); time.sleep(.05)
            proc = op._job._proc; self.assertIsNone(proc.poll()); t = time.time()
            self.assertEqual(op.modal(self.ctx, Ev('ESC')), {'CANCELLED'}); self.assertIsNotNone(proc.poll())
            print("cancel mid-solve", round(time.time() - t, 3), "s", flush=True)
        self.as_modal(go)

    def test_user_dir(self):
        d = bpy.utils.extension_path_user(PKG, path="bin", create=True); print("user dir", d); self.assertTrue(os.path.isdir(d))

    def test_exec_bit_repaired(self):
        p = engines.native_engine_path(); os.chmod(p, 0o644)
        self.assertTrue(os.access(engines.native_engine_path(), os.X_OK))

res = unittest.main(durations=0, argv=["x", "-v"], exit=False).result
sys.stdout.flush(); sys.exit(0 if res.wasSuccessful() else 1)
