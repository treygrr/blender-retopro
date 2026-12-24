import os, shutil, tempfile, time
import bpy
from . import engines, mesh_io, runtime
from .engine_job import EngineJob


def find_result(context):
    src = context.scene.retopro.source
    if src is None:
        return None
    return next((o for o in context.scene.objects if o.retopro.is_generated and o.retopro.source == src), None)


class RETOPRO_OT_remesh(bpy.types.Operator):
    bl_idname = "retopro.remesh"
    bl_label = "Generate Retopology"
    bl_description = "Generate a quad mesh from the high-res object"
    bl_options = {'REGISTER', 'UNDO'}

    _timer = None
    _job = None
    _tmp = ""

    @classmethod
    def poll(cls, context):
        if runtime.job is not None:
            cls.poll_message_set("A RetoPro job is already running")
            return False
        if context.scene.retopro.source is None:
            cls.poll_message_set("Pick a high-res mesh first")
            return False
        if context.mode != 'OBJECT':
            cls.poll_message_set("Switch to Object mode")
            return False
        return True

    # -- shared -------------------------------------------------------------
    def _start(self, context):
        s = context.scene.retopro
        self._source_uid, self._source_name = s.source.session_uid, s.source.name
        self._matrix = s.source.matrix_world.copy()
        self._tmp = tempfile.mkdtemp(prefix="retopro_", dir=bpy.app.tempdir)
        src, self._dst = os.path.join(self._tmp, "in.rpm"), os.path.join(self._tmp, "out.rpm")
        co, tris = mesh_io.read_object_triangles(s.source, context.evaluated_depsgraph_get())
        if not len(tris):
            raise ValueError("The high-res object has no faces")
        mesh_io.write_rpm(src, co, tris, range(0, tris.size + 1, 3))
        build = engines.native_argv if s.engine == 'NATIVE' else engines.quadriflow_argv
        self._job = runtime.job = EngineJob(build(src, self._dst, s))
        runtime.cancel_requested, runtime.last_error = False, ""

    def _finish(self, context):
        # Never hold bpy references across modal events: undo or deletion invalidates them.
        source = next((o for o in bpy.data.objects if o.session_uid == self._source_uid), None)
        if source is None:
            raise ValueError(f"'{self._source_name}' was deleted while the job was running")
        me = mesh_io.build_mesh(source.name + "_retopo", *mesh_io.read_rpm(self._dst),
                                matrix_world=self._matrix)
        old = find_result(context)
        if old is not None:
            old_me, old.data = old.data, me
            old.matrix_world = self._matrix
            if old_me.users == 0:
                bpy.data.meshes.remove(old_me)
            ob = old
        else:
            ob = bpy.data.objects.new(me.name, me)
            (source.users_collection or (context.scene.collection,))[0].objects.link(ob)
            ob.matrix_world = self._matrix
        ob.retopro.is_generated, ob.retopro.source = True, source
        self.report({'INFO'}, f"Retopology: {len(me.polygons)} faces")

    def _cleanup(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._job is not None and self._job.state == EngineJob.RUNNING:
            self._job.cancel()
        runtime.job = self._job = None
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = ""
        if context.workspace:
            context.workspace.status_text_set(None)
        runtime.tag_redraw(context)

    def _fail(self, context, message):
        runtime.last_error = message
        if self._job and self._job.log:
            print("RetoPro engine log:\n" + self._job.log)
        self._cleanup(context)
        self.report({'ERROR'}, message)
        return {'CANCELLED'}

    # -- blocking path: scripts, tests, background mode ----------------------
    def execute(self, context):
        try:
            self._start(context)
            while self._job.state == EngineJob.RUNNING:
                self._job.poll()
                time.sleep(0.02)
            if self._job.state != EngineJob.DONE:
                return self._fail(context, self._job.error)
            self._finish(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        self._cleanup(context)
        return {'FINISHED'}

    # -- interactive path ----------------------------------------------------
    def invoke(self, context, _event):
        try:
            self._start(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        context.workspace.status_text_set("RetoPro: generating retopology  |  ESC: Cancel")
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'ESC' or runtime.cancel_requested:
            self._cleanup(context)
            self.report({'WARNING'}, "Retopology cancelled")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}                       # viewport stays usable
        if self._job.poll():
            runtime.tag_redraw(context)
        if self._job.state == EngineJob.RUNNING:
            return {'PASS_THROUGH'}
        if self._job.state != EngineJob.DONE:
            return self._fail(context, self._job.error)
        try:
            self._finish(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        self._cleanup(context)
        return {'FINISHED'}

    def cancel(self, context):                            # window closed / file loaded / quit
        self._cleanup(context)


class RETOPRO_OT_cancel(bpy.types.Operator):
    bl_idname = "retopro.cancel"
    bl_label = "Cancel"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, _context):
        return runtime.job is not None

    def execute(self, _context):
        runtime.cancel_requested = True
        return {'FINISHED'}


CLASSES = (RETOPRO_OT_remesh, RETOPRO_OT_cancel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    if runtime.job is not None:
        runtime.job.cancel(); runtime.job = None
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
