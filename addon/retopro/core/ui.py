# SPDX-License-Identifier: GPL-3.0-or-later
"""Small drawing helpers for the wizard and its steps."""
from __future__ import annotations

import textwrap

from bpy.types import UILayout


def draw_text(layout: UILayout, context, text: str, icon: str = 'NONE', alert: bool = False) -> None:
    """A text of any length as several labels, because Blender cuts off a label that is too long."""
    region = context.region
    width = region.width if region is not None and region.type == 'UI' else 280
    scale = context.preferences.system.ui_scale or 1.0          # 0 in background mode
    characters = max(16, int((width / scale - 60) / 6.2))       # about 6 pixels per character, minus margins and icon
    column = layout.column(align=True)
    column.alert = alert
    for i, line in enumerate(textwrap.wrap(text, characters) or [""]):
        column.label(text=line, icon=icon if i == 0 else ('NONE' if icon == 'NONE' else 'BLANK1'))
