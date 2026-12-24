# SPDX-License-Identifier: GPL-3.0-or-later
"""The child's side of the protocol, for scripts that run in a headless child Blender (ENGINE_CONTRACT section 13)."""
from __future__ import annotations

import json
import math
import os
import sys
import time
import traceback
from collections.abc import Callable

import bpy

from .constants import PROTOCOL, SCHEMA, addon_version
from .exchange import ExchangeError
from .job import JobError

EXIT_OK, EXIT_USAGE, EXIT_REJECTED, EXIT_IO, EXIT_INCOMPLETE, EXIT_INTERNAL = 0, 2, 3, 4, 5, 6
_PROGRESS_INTERVAL = 0.05       # seconds; at most about 20 progress events per second plus message changes


class WorkerFail(Exception):
    """An expected failure with its code and exit code from contract section 7.4."""

    def __init__(self, code: str, exit: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.exit = exit
        self.message = message


def _plain(value):
    """`value` as something JSON can hold: numpy numbers and arrays converted, NaN and infinity as null."""
    if hasattr(value, 'tolist'):
        value = value.tolist()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


def _emit(event: str, **fields) -> None:
    line = json.dumps({"event": event, **_plain(fields)}, ensure_ascii=False)
    try:
        # Blender prints to stdout too, sometimes without a newline, so start on a new line.
        sys.stdout.flush()
        sys.stdout.buffer.write(f"\n{line}\n".encode('utf-8', 'replace'))
        sys.stdout.buffer.flush()
    except (OSError, ValueError):
        os._exit(EXIT_IO)       # nobody reads any more: the parent is gone


class Out:
    """Handed to the worker's `main`. Sends events and writes the report."""

    def __init__(self, tool: str, report_path: str) -> None:
        self._tool = tool
        self._report_path = report_path
        self._warnings: list[dict] = []
        self._begin = time.monotonic()
        self._progress = 0.0
        self._message = ""
        self._last = 0.0
        self.status = ''        # set by finish()

    def progress(self, value: float, message: str) -> None:
        """Report progress 0..1. It never goes down."""
        self._progress = min(1.0, max(self._progress, float(value) if math.isfinite(value) else 0.0))
        now = time.monotonic()
        if message != self._message or now - self._last >= _PROGRESS_INTERVAL:
            self._message, self._last = message, now
            _emit("progress", progress=round(self._progress, 4), message=message)

    def warn(self, code: str, message: str) -> None:
        """Send a warning now and repeat it in the report."""
        self._warnings.append({"code": code, "message": message})
        _emit("warning", code=code, message=message)

    def finish(self, fields: dict, status: str = 'ok') -> None:
        """Write the report and announce the end. All output files must be in place already."""
        report = {"schema": SCHEMA, "tool": self._tool, "version": addon_version(), "status": status,
                  "warnings": self._warnings, "seconds": round(time.monotonic() - self._begin, 3), **fields}
        part = self._report_path + ".part"
        try:
            with open(part, "w", encoding="utf-8") as fh:
                json.dump(_plain(report), fh, ensure_ascii=False, allow_nan=False)
            os.replace(part, self._report_path)
        except OSError as ex:
            raise WorkerFail('write_failed', EXIT_IO, f"Could not write the report: {ex}") from ex
        self.status = status
        _emit("done", progress=1.0, message="Done", status=status)


def _load_job(kind: str) -> dict:
    def bad(text: str) -> WorkerFail:
        return WorkerFail('usage', EXIT_USAGE, text)

    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 1:
        raise bad("Expected one job file after --")
    try:
        with open(args[0], encoding="utf-8") as fh:
            job = json.load(fh)
    except (OSError, ValueError) as ex:
        raise bad(f"Could not read the job file: {ex}") from ex
    if not isinstance(job, dict) or job.get("schema") != SCHEMA:
        raise bad("The job file has an unknown format")
    if job.get("kind") != kind:
        raise bad(f"This worker cannot do a job of kind '{job.get('kind')}'")
    if not isinstance(job.get("report"), str) or not job["report"]:
        raise bad("The job file names no report")
    return job


def _io_code(ex: OSError, job: dict) -> str:
    inputs = {job.get("input"), job.get("library")} - {None}
    return 'read_failed' if ex.filename in inputs else 'write_failed'


def run(main: Callable[[dict, Out], None], kind: str) -> None:
    """Parse the job file, empty the scene, call `main(job, out)` and end the process with the right exit code."""
    tool = f"{kind}-worker"
    _emit("start", protocol=PROTOCOL, tool=tool, version=addon_version(), pid=os.getpid(), capabilities=[])
    job: dict = {}
    try:
        job = _load_job(kind)
        # The factory scene has a cube, a light and a camera, and the cube is hit by bake rays.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        out = Out(tool, job["report"])
        main(job, out)
        if not out.status:
            raise RuntimeError("the worker ended without a result")
        code = EXIT_OK if out.status == 'ok' else EXIT_INCOMPLETE
    except WorkerFail as ex:
        code = ex.exit
        _emit("error", code=ex.code, exit=code, message=ex.message)
    except ExchangeError as ex:
        code = EXIT_REJECTED
        _emit("error", code=ex.code, exit=code, message=str(ex))
    except OSError as ex:
        code = EXIT_IO
        _emit("error", code=_io_code(ex, job), exit=code, message=str(ex))
    except JobError as ex:              # from mesh_bridge: its text is meant for the user
        code = EXIT_INTERNAL
        _emit("error", code='internal', exit=code, message=str(ex))
    except Exception as ex:
        traceback.print_exc()
        code = EXIT_INTERNAL
        _emit("error", code='internal', exit=code, message=f"{type(ex).__name__}: {ex}")
    # All files are in place and the job directory belongs to the parent, so skip Blender's own shutdown: it takes
    # time after a large bake, and a crash in it would turn a finished job into a failed one.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
