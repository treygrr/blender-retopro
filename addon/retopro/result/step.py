# SPDX-License-Identifier: GPL-3.0-or-later
from ..bake import api as bake_api
from ..core import runtime, viewport
from ..core.constants import PREVIEW_MODIFIER_NAME
from ..core.scene import find_low, remove_preview_modifier, set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from . import preview
from .props import MODES

_NEEDS = {'NORMAL': 'NORMAL', 'DISPLACEMENT': 'HEIGHT'}     # preview mode -> the map it shows


def draw(layout, context) -> None:
    props = settings(context).result
    manifest = bake_api.last_bake(context)
    maps = manifest['maps'] if manifest else {}
    problems = preview.file_problems(context)

    row = layout.row(align=True)
    for mode, label, _text in MODES:
        cell = row.row(align=True)
        cell.enabled = mode not in _NEEDS or _NEEDS[mode] in maps
        cell.operator("retopro.result_preview", text=label, depress=props.preview_mode == mode).mode = mode
    needed = _NEEDS.get(props.preview_mode)
    if needed and needed not in maps:
        draw_text(layout, context, f"There is no {preview.MAP_LABELS[needed].lower()} map, so no detail is shown",
                  icon='INFO')
    elif props.preview_mode == 'DISPLACEMENT' and 'HEIGHT' not in problems:
        _draw_levels(layout, context, props)

    if 'COLOR' in maps or 'AO' in maps:
        column = layout.column(align=True)
        if 'COLOR' in maps:
            column.prop(props, "use_color")
        if 'AO' in maps:
            column.prop(props, "use_ao")

    if maps:
        column = layout.column(align=True)
        column.label(text="Baked maps")
        for kind, label in preview.MAP_LABELS.items():
            if kind not in maps:
                continue
            if kind in problems:
                column.label(text=f"{label}: file {problems[kind]}", icon='ERROR')
            else:
                size = maps[kind].get('resolution')
                column.label(text=f"{label}: {maps[kind].get('image', '')}" + (f" ({size} px)" if size else ""),
                             icon='IMAGE_DATA')
    layout.operator("retopro.open_output_folder", icon='FILE_FOLDER')
    layout.separator()
    layout.operator("retopro.start_over", icon='LOOP_BACK')


def _draw_levels(layout, context, props) -> None:
    layout.prop(props, "displacement_levels")
    low = find_low(context)
    if low is None:
        return
    modifier = low.modifiers.get(PREVIEW_MODIFIER_NAME)
    if modifier is None and not preview.is_shown(low):
        return                                          # the retopo has a material of the user's own
    used = modifier.levels if modifier is not None else 0
    if used < props.displacement_levels:
        text = f"Level {used} is used, because more would be too heavy for this mesh"
    else:
        text = f"Level {used} is used"
    draw_text(layout, context, text, icon='MOD_SUBSURF')


def blocker(context) -> str:
    return ""


def enter(context) -> None:
    set_stage(context, source=False, low=True, guides=False, low_style='PLAIN')
    shown = preview.apply(context)
    viewport.set_shading(context, type='MATERIAL')      # solid shading shows neither maps nor displacement
    problems = preview.check_files(context)
    if problems:
        runtime.set_message('WARNING', _problem_text(problems))
    elif not shown and find_low(context) is not None:
        runtime.set_message('INFO', "The retopo has a material of your own. Click a preview mode to see the maps "
                                    "instead")


def _problem_text(problems: dict[str, str]) -> str:
    """For example "Normal map file is missing. Map files cannot be read: Height, Colour"."""
    sentences = []
    for problem, plural in ((preview.MISSING, "are missing"), (preview.UNREADABLE, preview.UNREADABLE)):
        labels = [preview.MAP_LABELS.get(kind, kind) for kind, found in problems.items() if found == problem]
        if len(labels) == 1:
            sentences.append(f"{labels[0]} map file {problem}")
        elif labels:
            sentences.append(f"Map files {plural}: {', '.join(labels)}")
    return ". ".join(sentences)


def leave(context) -> None:
    remove_preview_modifier(preview.current_low(context))
    viewport.restore_shading(context)


def stale(context) -> str:
    return ""


STEP = StepDef(id='DONE', label="Done", title="Done", hint="Look at the retopo with its baked maps", icon='MATERIAL',
               draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
