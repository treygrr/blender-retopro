# SPDX-License-Identifier: GPL-3.0-or-later
"""The six wizard steps and the rules for moving between them."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from bpy.types import Context, UILayout

from . import runtime
from .constants import STEP_IDS
from .scene import settings


@dataclass(frozen=True)
class StepDef:
    """One screen of the wizard. Each feature package provides one as `step.STEP`."""
    id: str
    label: str                                  # short, for the step indicator
    title: str
    hint: str
    icon: str
    draw: Callable[[UILayout, Context], None]
    blocker: Callable[[Context], str]           # '' when the step is complete, else why Next is locked
    enter: Callable[[Context], None]
    leave: Callable[[Context], None]
    stale: Callable[[Context], str]             # '' or a notice: the result no longer matches its inputs


def steps() -> tuple[StepDef, ...]:
    """The six steps, in order."""
    from ..bake import step as bake
    from ..generate import step as generate
    from ..guides import step as guides
    from ..result import step as result
    from ..source import step as source
    from ..uv import step as uv
    return source.STEP, guides.STEP, generate.STEP, uv.STEP, bake.STEP, result.STEP


def index(step_id: str) -> int:
    """Position of a step, 0 to 5."""
    return STEP_IDS.index(step_id)


def reachable(context, step_id: str) -> bool:
    """True when the user may jump to the step: it was reached before and all earlier steps are complete."""
    i = index(step_id)
    return i <= settings(context).wizard.furthest and not any(s.blocker(context) for s in steps()[:i])


def complete(context, step_id: str) -> bool:
    """True when the user has been past the step and it is still complete."""
    i = index(step_id)
    return i < settings(context).wizard.furthest and not steps()[i].blocker(context)


def invalidate_after(context, step_id: str) -> None:
    """The result of a step was replaced: the steps after it have to be reached again."""
    wizard = settings(context).wizard
    i = index(step_id)
    if wizard.furthest > i:
        wizard.furthest = i
    notices = runtime.stale_in(context.scene)       # nothing when they are those of another scene
    for later in STEP_IDS[i + 1:]:
        notices.pop(later, None)


def refresh_stale(context) -> None:
    """Ask all steps up to the furthest one whether their result is out of date. May be slow: never call it in draw."""
    notices = {}
    for step in steps()[:settings(context).wizard.furthest + 1]:
        try:
            text = step.stale(context)
        except Exception as ex:                 # a broken check must not block the wizard
            print(f"RetoPro: could not check whether step {step.id} is out of date: {ex!r}")
            text = ''
        if text:
            notices[step.id] = text
    runtime.stale = notices
    runtime.stale_scene = context.scene.session_uid
