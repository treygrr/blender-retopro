# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs one child process and follows its events (ENGINE_CONTRACT sections 6 to 9). No bpy."""
from __future__ import annotations

import collections
import json
import math
import os
import queue
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .constants import PROTOCOL

LOG_LINES = 200
READER_GRACE = 2.0      # seconds to wait for the pipes to drain after the process has ended
_NAMES = {'retopro-engine': "The RetoPro engine", 'quadriflow-worker': "QuadriFlow", 'bake-worker': "The bake process"}


class JobError(Exception):
    """An expected failure. str() is shown to the user."""


@dataclass
class JobSpec:
    """What to run and which files prove that it worked."""
    argv: list[str]
    report: str
    output: str | None
    env: dict[str, str] = field(default_factory=dict)      # the complete environment; empty inherits ours


class Job:
    """A running or finished child process. Only `poll`, `cancel` and `wait` change its state."""
    RUNNING = 'RUNNING'
    DONE = 'DONE'
    FAILED = 'FAILED'
    CANCELLED = 'CANCELLED'

    def __init__(self, spec: JobSpec) -> None:
        self.spec = spec
        self.state: str = self.RUNNING
        self.progress: float = 0.0
        self.message: str = "Starting"
        self.warnings: list[dict] = []
        self.capabilities: list[str] = []
        self.started: bool = False
        self.error: str = ""
        self.error_code: str = ""
        self.report: dict | None = None
        self.partial: bool = False
        self._tool = ""
        self._child_error: dict | None = None
        self._done_event = False
        self._exit_seen = 0.0
        self._begin = time.monotonic()
        self._end = 0.0
        self._log: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self._lines: queue.SimpleQueue = queue.SimpleQueue()      # (is_stdout, line)
        self._readers: list[threading.Thread] = []
        self._proc: subprocess.Popen | None = None
        argv = [str(a) for a in spec.argv]
        try:
            self._proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=spec.env or None, start_new_session=(os.name == 'posix'),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, ValueError, IndexError) as ex:
            name = os.path.basename(argv[0]) if argv else "the process"
            reason = getattr(ex, 'strerror', None) or str(ex)
            self._fail(f"{name} could not be started: {reason}", 'not_started')
            return
        for is_stdout, pipe in ((True, self._proc.stdout), (False, self._proc.stderr)):
            reader = threading.Thread(target=self._read, args=(is_stdout, pipe), daemon=True)
            reader.start()
            self._readers.append(reader)

    # ------------------------------------------------------------------------------------- queries
    @property
    def elapsed(self) -> float:
        """Seconds since the start; stands still when the job has ended."""
        return (self._end or time.monotonic()) - self._begin

    @property
    def log(self) -> str:
        """The last lines that were not events, stderr included."""
        return "\n".join(self._log)

    # ------------------------------------------------------------------------------------- control
    def poll(self) -> bool:
        """Call from the main thread. True when something visible changed."""
        if self.state != self.RUNNING:
            return False
        changed = self._drain()
        if self.state != self.RUNNING:                 # the protocol check stopped it
            return True
        code = self._proc.poll()
        if code is None:
            return changed
        # The process is gone, but its last lines may still be on their way through the pipes.
        if any(reader.is_alive() for reader in self._readers):
            self._exit_seen = self._exit_seen or time.monotonic()
            if time.monotonic() - self._exit_seen < READER_GRACE:
                return changed
        self._drain()
        if self.state == self.RUNNING:
            self._judge(code)
        return True

    def cancel(self, grace: float = 0.5) -> None:
        """Kill the child. A job that has already ended keeps its state."""
        if self.state != self.RUNNING:
            return
        self._kill(grace)
        self._finish(self.CANCELLED)

    def wait(self, timeout: float | None = None) -> str:
        """Block until the job has ended or `timeout` seconds have passed, and return the state."""
        limit = None if timeout is None else time.monotonic() + timeout
        while self.state == self.RUNNING:
            self.poll()
            if self.state != self.RUNNING or (limit is not None and time.monotonic() >= limit):
                break
            time.sleep(0.01)
        return self.state

    # ------------------------------------------------------------------------------------ internals
    def _read(self, is_stdout: bool, pipe) -> None:
        # Reader thread: only fills the queue, never touches bpy or the job's state.
        try:
            with pipe:
                for line in pipe:
                    self._lines.put((is_stdout, line))
        except (OSError, ValueError):
            pass

    def _drain(self) -> bool:
        changed = False
        for _ in range(self._lines.qsize()):           # not "until empty": a chatty child could keep us here
            is_stdout, raw = self._lines.get()
            line = raw.decode('utf-8', 'replace').rstrip("\r\n")
            if not line:
                continue
            event = None
            if is_stdout and line.startswith("{"):
                try:
                    event = json.loads(line)
                except ValueError:
                    pass
            if isinstance(event, dict) and isinstance(event.get("event"), str):
                changed |= self._handle(event)
                if self.state != self.RUNNING:
                    return True
            else:
                self._log.append(line)
        return changed

    def _handle(self, event: dict) -> bool:
        kind = event["event"]
        if kind == "start":
            self.started = True
            self._tool = str(event.get("tool", ""))
            names = event.get("capabilities")
            self.capabilities = [str(n) for n in names] if isinstance(names, list) else []
            if event.get("protocol") != PROTOCOL:
                self._kill()
                self._fail(f"{self._subject()} does not match this version of the addon. Reinstall RetoPro",
                           'protocol_mismatch')
            return True
        if kind == "progress":
            self._advance(event)
            return True
        if kind == "warning":
            self._add_warning(event)
            return True
        if kind == "error":
            self._child_error = self._child_error or event
            return False
        if kind == "done":
            self._done_event = True
            self._advance(event)
            return True
        return False                                   # unknown events are allowed

    def _advance(self, event: dict) -> None:
        value = event.get("progress")
        if isinstance(value, (int, float)) and math.isfinite(value):
            self.progress = min(1.0, max(self.progress, float(value)))
        if event.get("message"):
            self.message = str(event["message"])

    def _add_warning(self, warning: dict) -> None:
        entry = {"code": str(warning.get("code", "")), "message": str(warning.get("message", ""))}
        if entry not in self.warnings:
            self.warnings.append(entry)

    def _judge(self, code: int) -> None:
        """The process has ended with `code`: decide what that means (contract section 6.2)."""
        ending = self._describe_exit(code)
        if not self.started:
            self._fail(f"{self._subject()} could not be started: it {ending}", 'not_started')
        elif self._child_error is not None:
            self._fail(str(self._child_error.get("message") or "") or f"{self._subject()} {ending}",
                       str(self._child_error.get("code") or "internal"))
        elif code not in (0, 5):
            self._fail(f"{self._subject()} {ending}", 'crashed' if ending.startswith("crashed") else 'exit_code')
        elif not self._done_event:
            self._fail(f"{self._subject()} {ending} before it was done", 'no_done')
        else:
            report = self._load_report()
            if report is None:
                self._fail(f"{self._subject()} {ending} but its report is missing or damaged", 'no_report')
            elif self.spec.output is not None and not os.path.isfile(self.spec.output):
                self._fail(f"{self._subject()} {ending} but wrote no result", 'no_output')
            else:
                self.report = report
                self.partial = code == 5
                for warning in report.get("warnings") or ():
                    if isinstance(warning, dict):
                        self._add_warning(warning)
                self.progress = 1.0
                self._finish(self.DONE)

    def _load_report(self) -> dict | None:
        try:
            with open(self.spec.report, encoding='utf-8') as fh:
                report = json.load(fh)
        except (OSError, ValueError):
            return None
        return report if isinstance(report, dict) else None

    def _describe_exit(self, code: int) -> str:
        if code < 0:
            try:
                return f"crashed ({signal.Signals(-code).name})"
            except ValueError:
                return f"crashed (signal {-code})"
        if code >= 0x80000000:                         # Windows: an unhandled exception such as 0xC0000005
            return f"crashed (0x{code:08X})"
        return f"exited with code {code}"

    def _subject(self) -> str:
        return _NAMES.get(self._tool) or self._tool or os.path.basename(str(self.spec.argv[0]))

    def _fail(self, message: str, code: str) -> None:
        self.error, self.error_code = message, code
        self._finish(self.FAILED)

    def _finish(self, state: str) -> None:
        self.state = state
        self._end = time.monotonic()

    def _kill(self, grace: float = 0.5) -> None:
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(grace)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
        for reader in self._readers:                   # they end with the pipes; do not wait for a stray grandchild
            reader.join(0.2)
