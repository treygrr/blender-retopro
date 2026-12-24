# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the two engines, asks for their versions, and builds command lines and environments for all child processes.

There is one engine for each guides core: `retopro-engine` (organic) and `retopro-engine-hard` (hard surface). Every
function that is about an engine takes the name of its core and means the organic one when none is given."""
from __future__ import annotations

import json
import numbers
import os
import shutil
import subprocess
import sys
import tempfile

import bpy

from .constants import CORE_LABELS, CORES, PROTOCOL
from .job import JobError

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))     # the addon folder
PACKAGE = __package__.rpartition('.')[0]                                # core is a sub-package of the addon
PROBE_TIMEOUT = 10.0
OVERRIDES = {'organic': 'RETOPRO_ENGINE_CMD', 'hard': 'RETOPRO_ENGINE_HARD_CMD'}       # core -> environment variable
_FILES = {'organic': "retopro-engine", 'hard': "retopro-engine-hard"}

# What the last check found, per engine. The organic one keeps the names it had while it was the only one.
_status: tuple[str, str] = ('UNKNOWN', "Not checked yet")
_info: dict = {}
_hard_status: tuple[str, str] = ('UNKNOWN', "Not checked yet")
_hard_info: dict = {}


def platform_dir() -> str:
    """Name of this system's folder in bin/."""
    return {'darwin': 'macos', 'win32': 'windows-x64'}.get(sys.platform, 'linux-x64')


def _known(core: str) -> str:
    if core not in CORES:
        raise ValueError(f"There is no engine core {core!r}")
    return core


def engine_file(core: str = 'organic') -> str:
    """File name of the engine with this core in bin/<platform>/."""
    return _FILES[_known(core)] + (".exe" if sys.platform == 'win32' else "")


def _bundled_engine(core: str) -> str:
    name = engine_file(core)
    path = os.path.join(ROOT, "bin", platform_dir(), name)
    if not os.path.isfile(path):
        raise JobError(f"This package has no {CORE_LABELS[core]} engine for your system")
    if os.access(path, os.X_OK):
        return path
    # Blender's extension installer drops the executable bit when it unpacks the zip.
    try:
        os.chmod(path, 0o755)
        return path
    except OSError:
        pass                    # a read-only (system) repository: run a private copy
    return _private_copy(path, os.path.join(bpy.utils.extension_path_user(PACKAGE, path="bin", create=True), name))


def _same_content(a: str, b: str) -> bool:
    """Byte by byte. Not `filecmp`: it remembers its answer for files of the same size and time."""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, 'rb') as one, open(b, 'rb') as other:
            while True:
                block = one.read(1 << 20)
                if block != other.read(1 << 20):
                    return False
                if not block:
                    return True
    except OSError:
        return False


def _private_copy(path: str, copy: str) -> str:
    """Make `copy` an executable copy of the engine `path` and return it.

    A copy that differs is never written over in place: the file may be the program of a job that is running (in
    this Blender or a second one), which Linux refuses to open for writing, and macOS remembers the signature of a
    file it has run and may kill it at its next start when its content has changed. So the new content gets a file
    of its own, complete before it has the final name, and the running program keeps the old one. The content is
    compared, because two packages can have engines of the same size and time."""
    if os.path.isfile(copy) and _same_content(path, copy):
        if not os.access(copy, os.X_OK):
            os.chmod(copy, 0o755)
        return copy
    handle, part = tempfile.mkstemp(prefix=os.path.basename(copy) + ".", suffix=".part", dir=os.path.dirname(copy))
    os.close(handle)
    try:
        shutil.copy2(path, part)
        os.chmod(part, 0o755)
        os.replace(part, copy)
    except OSError:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return copy


def engine_command(core: str = 'organic') -> list[str]:
    """How to start the engine with this core. Raises JobError when this package has none for this system."""
    variable = OVERRIDES[_known(core)]
    override = os.environ.get(variable)
    if not override:
        return [_bundled_engine(core)]
    try:
        command = json.loads(override)
    except ValueError:
        command = None
    if not isinstance(command, list) or not command or not all(isinstance(part, str) for part in command):
        raise JobError(f"{variable} is not a JSON list of strings")
    return command


def _parse_version(text: str) -> dict:
    for line in text.splitlines():
        if line.startswith("{"):
            try:
                info = json.loads(line)
            except ValueError:
                continue
            if isinstance(info, dict) and "protocol" in info:
                return info
    return {}


def _probe(core: str) -> tuple[str, str, dict]:
    try:
        command = engine_command(core)
    except (JobError, OSError, ValueError) as ex:
        return 'MISSING', str(ex), {}
    env = {**os.environ, 'VECLIB_MAXIMUM_THREADS': '1'}
    try:
        done = subprocess.run([*command, "--version"], stdin=subprocess.DEVNULL, capture_output=True, env=env,
                              timeout=PROBE_TIMEOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        return 'BLOCKED', "The engine did not answer", {}
    except (OSError, ValueError) as ex:
        if isinstance(ex, FileNotFoundError) and shutil.which(command[0]) is None and not os.path.exists(command[0]):
            return 'MISSING', f"{command[0]} does not exist", {}
        return 'BLOCKED', getattr(ex, 'strerror', None) or str(ex), {}
    if done.returncode != 0:
        return 'BLOCKED', f"The engine ended with code {done.returncode}", {}
    info = _parse_version(done.stdout.decode('utf-8', 'replace'))
    if not info:
        return 'BLOCKED', "The engine gave no version", {}
    if info["protocol"] != PROTOCOL:
        return 'MISMATCH', f"The engine speaks protocol {info['protocol']}, this addon {PROTOCOL}", {}
    # Each engine names its core (contract 6.1). A program that is another core than its place promises is never run:
    # the user chose the core by its name. One that names none is older than that rule, and its place is all there is
    # to go by.
    named = info.get("core", core)
    if named != core:
        return 'WRONG_CORE', f"The program is the {named} engine, not the {core} one", {}
    return 'OK', f"{info.get('tool', 'engine')} {info.get('version', '?')}", info


def probe_engine(force: bool = False, core: str | None = None) -> tuple[str, str]:
    """Start the engines once with --version and remember (code, text) of each. `force` repeats it. Not for draw.

    With `core` only that engine is asked, and its answer is returned. Without it both are asked, and the answer is
    the organic engine's; `engine_status(core)` has the other one."""
    global _status, _info, _hard_status, _hard_info
    for name in CORES if core is None else (_known(core),):
        if force or engine_status(name)[0] == 'UNKNOWN':
            code, text, info = _probe(name)
            if name == 'hard':
                _hard_status, _hard_info = (code, text), info
            else:
                _status, _info = (code, text), info
    return engine_status(core or CORES[0])


def engine_status(core: str = 'organic') -> tuple[str, str]:
    """The remembered (code, text): UNKNOWN, OK, MISSING, BLOCKED, MISMATCH or WRONG_CORE. Costs nothing."""
    return _hard_status if _known(core) == 'hard' else _status


def engine_available(core: str = 'organic') -> bool:
    """True when the last probe of this engine succeeded."""
    return engine_status(core)[0] == 'OK'


def engine_info(core: str = 'organic') -> dict:
    """The engine's --version line, {} unless its status is OK."""
    return _hard_info if _known(core) == 'hard' else _info


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, numbers.Integral) or type(value).__name__ == 'bool':     # numpy's bool is no Integral
        return str(int(value))
    if isinstance(value, numbers.Real):
        return repr(float(value))
    return ",".join(repr(float(v)) for v in value)


def engine_argv(inp: str, out: str, report: str, guides: str | None, params: dict,
                core: str = 'organic') -> list[str]:
    """Command line of a run. `params` uses option names with underscores; None leaves an option out."""
    argv = [*engine_command(core), "--input", inp, "--output", out, "--report", report]
    if guides:
        argv += ["--guides", guides]
    for name, value in params.items():
        if value is not None:
            argv += ["--" + name.replace("_", "-"), _text(value)]
    return argv


def worker_argv(worker: str, job_path: str) -> list[str]:
    """Command line of a child Blender that runs `workers/<worker>` with a job file."""
    return [bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "6",
            "--python", os.path.join(ROOT, "workers", worker), "--", job_path]


def child_env(workdir: str) -> dict[str, str]:
    """Environment for the engine and the child Blenders. Creates the isolated profile inside the job directory."""
    env = dict(os.environ)
    env['VECLIB_MAXIMUM_THREADS'] = '1'                     # multithreaded Accelerate makes results vary
    profile = os.path.join(workdir, "profile")
    for name in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS'):
        env[f'BLENDER_USER_{name}'] = os.path.join(profile, name.lower())
        os.makedirs(env[f'BLENDER_USER_{name}'], exist_ok=True)
    # A killed child Blender cannot remove its session folder, so that has to be inside the job directory too.
    temp = os.path.join(profile, "tmp")
    os.makedirs(temp, exist_ok=True)
    env.update(TMPDIR=temp, TMP=temp, TEMP=temp)
    return env
