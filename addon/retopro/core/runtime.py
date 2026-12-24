# SPDX-License-Identifier: GPL-3.0-or-later
"""State of this Blender session. Never saved, and never holds a bpy object."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

import bpy

from .job import Job


@dataclass
class ActiveJob:
    """The one job that may run at a time."""
    job: Job
    kind: str               # 'generate' or 'bake'
    label: str              # "Generating retopology"
    workdir: str = ""       # its directory, so that it can be removed without the operator


active: ActiveJob | None = None
cancel_requested: bool = False
message: tuple[str, str] = ('', '')         # (level, text); level is 'INFO', 'WARNING' or 'ERROR'
drawing: dict | None = None                 # guides: same content as guides.session_json
stale: dict[str, str] = {}                  # step id -> notice
stale_scene: int = 0                        # session_uid of the scene whose notices `stale` holds; 0: of any scene


def set_message(level: str, text: str) -> None:
    """Show `text` in the wizard until it is dismissed or replaced."""
    global message
    message = (level, text)


def clear_message() -> None:
    global message
    message = ('', '')


def tag_redraw() -> None:
    """Redraw all 3D viewports."""
    wm = getattr(bpy.context, 'window_manager', None)       # absent while Blender starts or loads
    for window in wm.windows if wm else ():
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def stale_in(scene) -> dict[str, str]:
    """The notices that belong to `scene`. They are session data of one scene: another scene of the file has its own
    results, so it must not show them. Its own are found at its next navigation."""
    if stale_scene and scene is not None and scene.session_uid != stale_scene:
        return {}
    return stale


def remove_workdir(path: str) -> None:
    """Delete a job directory, unless RETOPRO_KEEP_JOBS asks to keep it."""
    if path and os.environ.get('RETOPRO_KEEP_JOBS') != '1':
        shutil.rmtree(path, ignore_errors=True)


def stop_active() -> None:
    """Kill the running job, if any, and remove its directory. The operator notices on its next event."""
    global active, cancel_requested
    current, active, cancel_requested = active, None, False
    if current is not None:
        current.job.cancel()
        remove_workdir(current.workdir)


def reset() -> None:
    """Back to the state after a fresh start. Kills a job that is still running."""
    global drawing, stale, stale_scene
    stop_active()
    clear_message()
    drawing = None
    stale = {}
    stale_scene = 0
