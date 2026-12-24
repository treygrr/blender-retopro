# SPDX-License-Identifier: GPL-3.0-or-later
"""The one panel of the addon (ARCHITECTURE section 7.1).

Everything here runs on every redraw: no mesh loops, no disk access, no writes.
"""
from __future__ import annotations

import bpy

from ..core import runtime
from ..core.job import Job
from ..core.ui import draw_text
from . import status

_MESSAGE_ICONS = {'INFO': 'INFO', 'WARNING': 'ERROR', 'ERROR': 'CANCEL'}


def _draw_indicator(layout, state: status.Status, stale: dict[str, str]) -> None:
    row = layout.row(align=True)
    row.enabled = runtime.active is None
    row.scale_y = 1.2
    for i, step in enumerate(state.definitions):
        cell = row.row(align=True)
        cell.enabled = i == state.position or state.reachable(i)
        icon = step.icon
        if step.id in stale:
            icon = 'ERROR'
        elif state.complete(i):
            icon = 'CHECKMARK'
        cell.operator("retopro.step_goto", text="", icon=icon, depress=i == state.position).step = step.id


def _draw_message(layout, context) -> None:
    level, text = runtime.message
    if not text:
        return
    row = layout.box().row()
    draw_text(row, context, text, icon=_MESSAGE_ICONS.get(level, 'INFO'), alert=level == 'ERROR')
    row.operator("retopro.dismiss_message", text="", icon='X', emboss=False)


def _draw_broken_step(layout, context, state: status.Status) -> None:
    """An earlier step has become incomplete, for example because the retopo was deleted."""
    i = state.first_open_before(state.position)
    if i >= state.position:
        return
    box = layout.box()
    draw_text(box, context, f"Step {i + 1} ({state.definitions[i].label}) is no longer complete: {state.blockers[i]}",
              icon='ERROR', alert=True)
    # A new result can have reset `furthest` to a step before the broken one. Next leads on from there.
    target = state.definitions[min(i, state.furthest)]
    row = box.row()
    row.enabled = runtime.active is None
    row.operator("retopro.step_goto", text=f"Go to {target.label}", icon='LOOP_BACK').step = target.id


def _draw_job(layout, context) -> None:
    active = runtime.active
    if active is None:
        return
    job = active.job
    box = layout.box()
    box.label(text=f"{active.label} ({int(job.elapsed)} s)")
    if job.state == Job.DONE:
        # The result waits until the user leaves Edit Mode, for example. A progress bar would cut that text off.
        box.progress(text="Finished", factor=1.0, type='BAR')
        draw_text(box, context, job.message, icon='INFO')
    else:
        box.progress(text=job.message or "Starting", factor=job.progress, type='BAR')
    row = box.row()
    row.enabled = not runtime.cancel_requested
    row.operator("retopro.cancel_job", text="Cancelling" if runtime.cancel_requested else "Cancel", icon='X')


def _draw_navigation(layout, context, state: status.Status) -> None:
    last = state.position == len(state.definitions) - 1
    blocker = state.blockers[state.position]
    if blocker and not last:
        draw_text(layout, context, blocker, icon='INFO')
    row = layout.row()
    row.scale_y = 1.3
    row.operator("retopro.step_back", icon='TRIA_LEFT')
    if not last:
        row.operator("retopro.step_next", icon='TRIA_RIGHT')


class RETOPRO_PT_wizard(bpy.types.Panel):
    bl_idname = "RETOPRO_PT_wizard"
    bl_label = "RetoPro"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RetoPro"

    def draw(self, context) -> None:
        layout = self.layout
        state = status.read(context)
        step = state.current
        errors = []

        stale = runtime.stale_in(context.scene)
        _draw_indicator(layout, state, stale)
        layout.label(text=f"{state.position + 1}. {step.title}", icon=step.icon)
        draw_text(layout, context, step.hint)
        notice = stale.get(step.id)
        if notice:
            draw_text(layout.box(), context, notice, icon='ERROR')
        _draw_message(layout, context)
        _draw_broken_step(layout, context, state)

        box = layout.box()
        box.enabled = runtime.active is None
        try:
            step.draw(box, context)
        except Exception as ex:
            errors.append(ex)
            draw_text(layout, context, "Internal error: this screen could not be drawn completely. The system console "
                      "has the details", icon='CANCEL', alert=True)

        _draw_job(layout, context)
        _draw_navigation(layout, context, state)
        errors = [*state.errors, *errors]           # those of the blockers that this redraw asked come first
        if errors:
            raise errors[0]         # only now, so that Back and Cancel are there; Blender prints the traceback


CLASSES = (RETOPRO_PT_wizard,)
