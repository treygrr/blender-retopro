# SPDX-License-Identifier: GPL-3.0-or-later
"""Everything that Generate and Bake have in common: start, wait, cancel, finish, clean up."""
from __future__ import annotations

import os
import tempfile
import traceback

import bpy
from bpy.props import BoolProperty, StringProperty

from . import runtime
from .job import Job, JobError, JobSpec

TICK = 0.1      # seconds between two looks at the child process
_EXPECTED = (JobError, OSError, ValueError)     # ExchangeError is a ValueError
# The timer and the workspace of the operator that waits for its job: [timer, workspace name], or empty. Kept here as
# well as on the operator, because Blender frees a running operator without calling its cancel() when the extension is
# switched off or updated, and then only `unregister` can remove the two (see `release`).
_waiting: list = []


def _describe(ex: Exception) -> str:
    """Text for the user. Expected failures speak for themselves, everything else also goes to the console."""
    if isinstance(ex, _EXPECTED) and str(ex):
        return str(ex)
    traceback.print_exception(ex)
    return f"Internal error: {ex or type(ex).__name__}"


def _mode_name(mode: str) -> str:
    if mode.startswith('EDIT'):
        return "Edit Mode"
    return f"{mode.replace('_', ' ').title()} Mode"


class JobOperator:
    """Mixin for operators that run a child process: `class X(JobOperator, bpy.types.Operator)`.

    `execute` blocks (scripts, tests, background mode). `invoke` and `modal` keep Blender responsive.
    Use `bl_options = {'UNDO'}` without 'REGISTER', or the redo panel could start a blocking rerun.
    """
    job_kind = ''           # 'generate' or 'bake'
    job_label = ''          # "Generating retopology"

    confirmed: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})        # set by retopro.confirm_job

    _job: Job | None = None
    _active = None          # our entry in runtime.active
    _timer = None
    _workdir = ''
    _scene_uid = 0
    _scene_name = ''
    _workspace = ''         # name of the workspace whose status bar shows our text
    _shown_second = -1

    # ------------------------------------------------------------------ to be written by the operator
    @classmethod
    def job_blocker(cls, context) -> str:
        """'' when the job may run, else the reason why not. Called on every redraw."""
        return ''

    def job_confirm(self, context) -> str:
        """'' or a warning that the user has to agree to before the job starts."""
        return ''

    def job_start(self, context, workdir: str) -> JobSpec:
        """Write the input files into `workdir` and return the command."""
        raise NotImplementedError

    def job_finish(self, context, job: Job, workdir: str) -> str:
        """Import the result and return the text for the user."""
        raise NotImplementedError

    def job_failed(self, context, job: Job) -> str:
        """'' or a text that replaces `job.error`."""
        return ''

    # --------------------------------------------------------------------------------- operator calls
    @classmethod
    def poll(cls, context) -> bool:
        if runtime.active is not None:
            reason = "A RetoPro job is already running"
        elif context.mode != 'OBJECT':
            reason = "Switch to Object Mode"
        else:
            reason = cls.job_blocker(context)
        if reason:
            cls.poll_message_set(reason)
        return not reason

    def execute(self, context) -> set[str]:
        """Blocking path. Never asks."""
        try:
            self._begin(context)
            self._job.wait()
            return self._conclude(context)
        except Exception as ex:
            return self._fail(_describe(ex))
        finally:
            self._cleanup(context)

    def invoke(self, context, event) -> set[str]:
        running = False
        try:
            question = '' if self.confirmed else self.job_confirm(context)
            if question:
                # A dialog of this operator would call execute(), the blocking path. So another operator asks.
                bpy.ops.retopro.confirm_job('INVOKE_DEFAULT', operator=type(self).bl_idname, message=question)
                return {'CANCELLED'}
            self._begin(context)
            if self._job.state == Job.FAILED:           # it could not even be launched
                return self._conclude(context)
            wm = context.window_manager
            self._timer = wm.event_timer_add(TICK, window=context.window)
            wm.modal_handler_add(self)
            # Blender keeps this text per workspace, and the user may be in another one when the job ends.
            self._workspace = context.workspace.name
            _waiting[:] = [self._timer, self._workspace]
            context.workspace.status_text_set(f"RetoPro: {self.job_label}  |  Esc: Cancel")
            running = True
            return {'RUNNING_MODAL'}
        except Exception as ex:
            return self._fail(_describe(ex))
        finally:
            if not running:
                self._cleanup(context)

    def modal(self, context, event) -> set[str]:
        result = {'CANCELLED'}
        try:
            result = self._step(context, event)
        except Exception as ex:
            result = self._fail(_describe(ex))
        finally:
            if 'PASS_THROUGH' not in result:
                self._cleanup(context)
        return result

    def cancel(self, context) -> None:
        """Blender ends the operator itself: the window was closed or another file is loaded."""
        if self._active is not None and runtime.active is self._active:
            # The job belongs to the window in which it was started, and the windows that stay open would show nothing
            # at all. After a file was loaded, `load_post` removes the message again.
            runtime.set_message('WARNING', f"{self.job_label} was stopped because its window was closed")
        self._cleanup(context)

    # -------------------------------------------------------------------------------------- internals
    def _begin(self, context) -> None:
        if runtime.active is not None:
            raise JobError("A RetoPro job is already running")
        runtime.clear_message()
        runtime.cancel_requested = False
        self._scene_uid, self._scene_name = context.scene.session_uid, context.scene.name
        # Systems clean their temporary folders while programs run, and the session's folder is empty between jobs.
        folder = bpy.app.tempdir
        try:
            os.makedirs(folder, exist_ok=True)
            self._workdir = tempfile.mkdtemp(prefix=f"retopro_{self.job_kind}_", dir=folder)
        except OSError as ex:
            raise JobError(f"RetoPro cannot write to Blender's temporary folder '{folder}': "
                           f"{ex.strerror or ex}") from ex
        spec = self.job_start(context, self._workdir)
        self._job = Job(spec)
        self._active = runtime.active = runtime.ActiveJob(self._job, self.job_kind, self.job_label, self._workdir)
        runtime.tag_redraw()

    def _step(self, context, event) -> set[str]:
        job = self._job
        escape = event.type == 'ESC' and getattr(event, 'value', 'PRESS') == 'PRESS'
        if escape or runtime.cancel_requested or runtime.active is not self._active:
            job.cancel()
            text = f"{self.job_label} was cancelled"
            runtime.set_message('INFO', text)
            self.report({'INFO'}, text)
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}                     # the user can go on working
        if job.poll() or int(job.elapsed) != self._shown_second:
            self._shown_second = int(job.elapsed)
            runtime.tag_redraw()
        if job.state == Job.RUNNING:
            return {'PASS_THROUGH'}
        if job.state == Job.DONE:
            waiting = self._waiting_for(context)
            if waiting:
                if job.message != waiting:
                    job.message = waiting
                    runtime.tag_redraw()
                return {'PASS_THROUGH'}
        return self._conclude(context)

    def _waiting_for(self, context) -> str:
        """'' or what the user has to do before the result can be received."""
        if context.scene.session_uid != self._scene_uid:
            scene = next((s for s in bpy.data.scenes if s.session_uid == self._scene_uid), None)
            if scene is None:
                raise JobError(f"The scene '{self._scene_name}' was deleted while the job was running")
            return f"Go back to scene {scene.name} to receive the result"
        if context.mode != 'OBJECT':                    # assigning mesh data in Edit Mode is silently ignored
            return f"Leave {_mode_name(context.mode)} to receive the result"
        return ''

    def _conclude(self, context) -> set[str]:
        """The process has ended: import its result or explain the failure."""
        job = self._job
        if job.state != Job.DONE:
            text = job.error
            try:
                text = self.job_failed(context, job) or text
            except Exception as ex:
                text = f"{_describe(ex)} ({job.error})"
            if job.log:
                print(f"RetoPro: last output of the failed job:\n{job.log}")
            return self._fail(text)
        text = self.job_finish(context, job, self._workdir)
        if text:
            # A partial result is never presented as a success, but an 'ERROR' report would raise in scripts.
            runtime.set_message('ERROR' if job.partial else 'INFO', text)
            self.report({'WARNING' if job.partial else 'INFO'}, text)
        from . import steps
        steps.refresh_stale(context)
        return {'FINISHED'}

    def _fail(self, text: str) -> set[str]:
        runtime.set_message('ERROR', text)
        self.report({'ERROR'}, text)
        return {'CANCELLED'}

    def _clear_status(self, context) -> None:
        started_in, self._workspace = self._workspace, ''
        clear_status(context, started_in)

    def _cleanup(self, context) -> None:
        """Leave nothing behind. Runs at the end of every path and may run twice."""
        job, self._job = self._job, None
        timer, self._timer = self._timer, None
        workdir, self._workdir = self._workdir, ''
        if job is not None:
            try:
                job.cancel()                            # does nothing when it has ended
            except Exception:                           # the rest must happen, or no job could ever start again
                traceback.print_exc()
        if self._active is not None and runtime.active is self._active:
            runtime.active = None
            runtime.cancel_requested = False
        self._active = None
        runtime.remove_workdir(workdir)
        try:
            if timer is not None:
                _waiting.clear()
                context.window_manager.event_timer_remove(timer)
                self._clear_status(context)
            runtime.tag_redraw()
        except Exception:                               # the window may be closing
            traceback.print_exc()


def clear_status(context, started_in: str) -> None:
    """Remove our text from the status bar of the current workspace and of the one named `started_in`.

    `status_text_set` always acts on the workspace of the context, whatever object it is called on, so the workspace
    in which the job was started needs a context of its own."""
    if context.workspace is not None:
        context.workspace.status_text_set(None)
    first = bpy.data.workspaces.get(started_in) if started_in else None
    if first is not None and first != context.workspace:
        with bpy.context.temp_override(workspace=first):
            bpy.context.workspace.status_text_set(None)


class RETOPRO_OT_cancel_job(bpy.types.Operator):
    bl_idname = "retopro.cancel_job"
    bl_label = "Cancel"
    bl_description = "Stop the running RetoPro job. Earlier results are kept"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, _context) -> bool:
        return runtime.active is not None

    def execute(self, _context) -> set[str]:
        runtime.cancel_requested = True                 # the job operator sees it on its next timer event
        return {'FINISHED'}


class RETOPRO_OT_confirm_job(bpy.types.Operator):
    bl_idname = "retopro.confirm_job"
    bl_label = "Continue?"
    bl_description = "Ask before a job replaces something, then start it"
    bl_options = {'INTERNAL'}

    operator: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    message: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event) -> set[str]:
        return context.window_manager.invoke_confirm(
            self, event, title="Continue?", message=self.message, confirm_text="Continue", icon='WARNING')

    def execute(self, _context) -> set[str]:
        category, _, name = self.operator.partition('.')
        if category != 'retopro' or not name:
            self.report({'WARNING'}, f"'{self.operator}' is not a RetoPro job")
            return {'CANCELLED'}
        try:
            getattr(bpy.ops.retopro, name)('INVOKE_DEFAULT', confirmed=True)
        except RuntimeError as ex:                      # its poll failed, or in background mode the job itself
            self.report({'WARNING'}, str(ex).strip())
            return {'CANCELLED'}
        return {'FINISHED'}


CLASSES = (RETOPRO_OT_cancel_job, RETOPRO_OT_confirm_job)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def release(context) -> None:
    """Remove the timer and the status bar text of an operator that Blender has freed without calling its cancel():
    that is how a running job operator ends when the extension is switched off or updated. Does nothing otherwise."""
    if not _waiting:
        return
    timer, started_in = _waiting
    _waiting.clear()
    try:
        context.window_manager.event_timer_remove(timer)
    except Exception:                                   # the window of the timer may be gone
        traceback.print_exc()
    try:
        clear_status(context, started_in)
    except Exception:
        traceback.print_exc()


def unregister() -> None:
    # The job operators are unregistered before this module (generate and bake come first), so a job that was
    # running has lost its operator by now; `scene.unregister` has killed its process.
    release(bpy.context)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
