#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a finished RetoPro zip into an empty Blender profile, start both of its engines, and compare their version with
the one in the manifest.

    python3 .github/scripts/check_package.py dist/retopro-0.1.0-macos.zip

The zip must be for this system. Blender is started through tools/blender-isolated.sh, so nobody's own settings are
touched; the environment variable BLENDER names another Blender. The installer's exit code says nothing (it is 0 after a
failure), so what counts is what a second Blender finds in the profile.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[2] / 'tools' / 'blender-isolated.sh'
PROBE = '''
import importlib, json, os, tomllib
import addon_utils, bpy
name = 'bl_ext.user_default.retopro'
found = {'enabled': addon_utils.enable(name, default_set=True) is not None}
if found['enabled']:
    client = importlib.import_module(name + '.core.engine_client')
    with open(os.path.join(os.path.dirname(client.__file__), '..', 'blender_manifest.toml'), 'rb') as fh:
        found['version'] = tomllib.load(fh)['version']
    found['operator'] = hasattr(bpy.types, 'RETOPRO_OT_generate')
    for core in ('organic', 'hard'):
        found[core] = [*client.probe_engine(True, core), client.engine_info(core).get('core'),
                       client.engine_info(core).get('version')]
print('\\\\nFOUND ' + json.dumps(found))
'''.replace('\\\\', '\\')


def blender(profile: str, *args: str) -> str:
    done = subprocess.run(['/bin/sh', str(WRAPPER), *args], env={**os.environ, 'RETOPRO_BLENDER_PROFILE': profile},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300,
                          encoding='utf-8', errors='replace')
    return done.stdout


def main() -> int:
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        print('usage: check_package.py ZIP', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix='retopro-package-') as folder:
        script = Path(folder) / 'probe.py'
        script.write_text(PROBE, encoding='utf-8')
        profile = os.path.join(folder, 'profile')
        log = blender(profile, '--command', 'extension', 'install-file', '-r', 'user_default', '-e',
                      os.path.abspath(sys.argv[1]))
        log += blender(profile, '--python-exit-code', '1', '--python', str(script))
    lines = [line[6:] for line in log.splitlines() if line.startswith('FOUND ')]
    found = json.loads(lines[0]) if lines else {}
    good = found.get('operator') is True and all(
        found[core][0] == 'OK' and found[core][2] == core for core in ('organic', 'hard'))
    print(f'{sys.argv[1]}: {found}' if good else f'{log}\nFAILED: {sys.argv[1]}: {found}')
    others = {core: found[core][3] for core in ('organic', 'hard') if good and found[core][3] != found['version']}
    if others:
        print(f'FAILED: {sys.argv[1]}: the manifest says version {found["version"]}, the engines say {others}. The version '
              'of the engines is kToolVersion in engine/cli/events.h')
    return 0 if good and not others else 1


if __name__ == '__main__':
    sys.exit(main())
