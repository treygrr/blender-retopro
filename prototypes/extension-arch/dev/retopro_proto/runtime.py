"""Session-only state shared by operators and panels. Deliberately not a bpy property."""
job = None            # EngineJob while one is running
cancel_requested = False
last_error = ""


def tag_redraw(context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
