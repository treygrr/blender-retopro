"""Runs an engine process. No bpy import, so it is unit-testable with plain Python."""
import json, os, queue, signal, stat, subprocess, threading, collections


class EngineJob:
    RUNNING, DONE, FAILED, CANCELLED = "RUNNING", "DONE", "FAILED", "CANCELLED"

    def __init__(self, argv, env=None):
        self.argv = [str(a) for a in argv]
        self.progress, self.message = 0.0, "Starting"
        self.state, self.error = self.RUNNING, ""
        self._events = queue.SimpleQueue()
        self._log = collections.deque(maxlen=60)
        self._engine_error = ""
        self._done_event = False
        self._proc = subprocess.Popen(
            self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
            start_new_session=(os.name == "posix"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):                         # worker thread: must never touch bpy
        with self._proc.stdout as out:
            for line in out:
                self._events.put(line.rstrip("\n"))

    def _drain(self):
        changed = False
        while not self._events.empty():
            line = self._events.get()
            try:
                ev = json.loads(line) if line.startswith("{") else None
            except ValueError:
                ev = None
            if not isinstance(ev, dict) or "event" not in ev:
                self._log.append(line)
                continue
            changed = True
            self.message = str(ev.get("message", ""))
            if ev["event"] == "error":
                self._engine_error = self.message
            else:
                self._done_event |= ev["event"] == "done"
                self.progress = min(1.0, max(self.progress, float(ev.get("progress", 0.0))))
        return changed

    def poll(self):
        """Call from the main thread. Returns True if something visible changed."""
        if self.state != self.RUNNING:
            return False
        changed = self._drain()
        code = self._proc.poll()
        if code is None:
            return changed
        self._reader.join(timeout=2.0)
        self._drain()
        if code == 0 and self._done_event and not self._engine_error:
            self.state, self.progress = self.DONE, 1.0
        else:
            self.state = self.FAILED
            why = self._engine_error
            if not why:
                why = (f"Engine crashed ({signal.Signals(-code).name})" if code < 0 and os.name == "posix"
                       else f"Engine exited with code {code}")
            self.error = why
        return True

    def cancel(self, grace=0.5):
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(grace)
            except subprocess.TimeoutExpired:
                self._proc.kill(); self._proc.wait()
        self.state = self.CANCELLED

    @property
    def log(self):
        return "\n".join(self._log)
