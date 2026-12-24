# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation between the steps."""
from __future__ import annotations

import traceback

import bpy
from bpy.props import EnumProperty

from ..core import runtime, steps
from ..core.constants import STEP_IDS
from ..core.job import JobError
from ..core.scene import settings
from . import status
from .props import STEP_ITEMS


def _run_hook(hook, context, action: str) -> str:
    """Call `leave` or `enter` of a step. Returns '' or the text for the user when it failed."""
    try:
        hook(context)
    except Exception as ex:
        if isinstance(ex, (JobError, OSError, ValueError)) and str(ex):     # expected: the text says it all
            return f"{action} failed: {ex}"
        traceback.print_exc()
        return f"{action} failed. Internal error: {type(ex).__name__}: {ex}"
    return ""


def _navigate(operator, context, target: str) -> None:
    """Leave the current step and enter `target`. A hook that fails is reported but never traps the user."""
    wizard = settings(context).wizard
    definitions = steps.steps()
    current = definitions[steps.index(wizard.step)]
    following = definitions[steps.index(target)]

    runtime.clear_message()
    problems = [_run_hook(current.leave, context, f"Leaving {current.label}")]
    wizard.step = target
    wizard.furthest = max(wizard.furthest, steps.index(target))
    problems.append(_run_hook(following.enter, context, f"Opening {following.label}"))
    text = ". ".join(p for p in problems if p)
    if text:
        runtime.set_message('ERROR', text)
        operator.report({'WARNING'}, text)              # not 'ERROR': that would raise in scripts
    steps.refresh_stale(context)
    runtime.tag_redraw()


class _Navigation:
    # With UNDO, because the step is part of the scene: otherwise undoing the first action on a screen would also
    # jump back to the previous screen.
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context) -> bool:
        reason = "Wait for the running job, or cancel it" if runtime.active is not None else cls.locked(context)
        if reason:
            cls.poll_message_set(reason)
        return not reason

    @classmethod
    def locked(cls, context) -> str:
        """'' or the reason why this button cannot be used."""
        return ""


class RETOPRO_OT_step_goto(_Navigation, bpy.types.Operator):
    bl_idname = "retopro.step_goto"
    bl_label = "Go to Step"

    step: EnumProperty(name="Step", items=STEP_ITEMS)

    @classmethod
    def description(cls, context, properties) -> str:
        i = steps.index(properties.step)
        _id, label, text = STEP_ITEMS[i]
        text = f"{i + 1}. {label}: {text}"
        state = status.read(context)
        reason = "" if i == state.position else state.locked(i)
        note = reason or runtime.stale_in(context.scene).get(properties.step)
        return f"{text}.\n{note}" if note else text

    def execute(self, context) -> set[str]:
        state = status.read(context)
        target = steps.index(self.step)
        if target == state.position:
            return {'CANCELLED'}
        reason = state.locked(target)
        if reason:
            self.report({'WARNING'}, reason)
            return {'CANCELLED'}
        _navigate(self, context, self.step)
        return {'FINISHED'}


class RETOPRO_OT_step_next(_Navigation, bpy.types.Operator):
    bl_idname = "retopro.step_next"
    bl_label = "Next"
    bl_description = "Go to the next step"

    @classmethod
    def locked(cls, context) -> str:
        current = settings(context).wizard.step
        if current == STEP_IDS[-1]:
            return "This is the last step"
        return status.ask_blocker(steps.steps()[steps.index(current)], context)[0]

    def execute(self, context) -> set[str]:
        _navigate(self, context, STEP_IDS[steps.index(settings(context).wizard.step) + 1])
        return {'FINISHED'}


class RETOPRO_OT_step_back(_Navigation, bpy.types.Operator):
    bl_idname = "retopro.step_back"
    bl_label = "Back"
    bl_description = "Go to the previous step"

    @classmethod
    def locked(cls, context) -> str:
        return "This is the first step" if settings(context).wizard.step == STEP_IDS[0] else ""

    def execute(self, context) -> set[str]:
        _navigate(self, context, STEP_IDS[steps.index(settings(context).wizard.step) - 1])
        return {'FINISHED'}


class RETOPRO_OT_dismiss_message(bpy.types.Operator):
    bl_idname = "retopro.dismiss_message"
    bl_label = "Dismiss"
    bl_description = "Hide this message"
    bl_options = {'INTERNAL'}

    def execute(self, _context) -> set[str]:
        runtime.clear_message()
        runtime.tag_redraw()
        return {'FINISHED'}


CLASSES = (RETOPRO_OT_step_goto, RETOPRO_OT_step_next, RETOPRO_OT_step_back, RETOPRO_OT_dismiss_message)
