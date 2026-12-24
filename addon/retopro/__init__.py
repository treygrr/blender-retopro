# SPDX-License-Identifier: GPL-3.0-or-later
"""RetoPro: guided quad retopology, unwrapping and baking. This file only fixes the registration order."""
from . import bake, generate, guides, result, source, uv, wizard
from .core import job_operator, prefs, scene

# core.scene comes last: its two root property groups point at the settings classes of all packages.
MODULES = (prefs, job_operator, source, guides, generate, uv, bake, result, wizard, scene)


def register() -> None:
    done = []
    try:
        for module in MODULES:
            module.register()
            done.append(module)
    except Exception:
        # Leave nothing half registered, or the next attempt would fail with "already registered".
        for module in reversed(done):
            module.unregister()
        raise


def unregister() -> None:
    for module in reversed(MODULES):
        module.unregister()
