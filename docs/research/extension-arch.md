# RetoPro: addon architecture for Blender 5.3 (research: extension-arch)

Machine: Apple M2 Max, 96 GB, Blender 5.3.1 (Python 3.13.13, numpy 2.3.4, no scipy). All runs were headless with
`BLENDER_USER_RESOURCES` / `BLENDER_USER_CONFIG` inside `/private/tmp/claude-501/s/798345119775/scratchpad/work/extension-arch` (called `$W` below).

- Prototype extension: `$W/dev/retopro_proto` (576 lines of Python). Tests: `$W/tests/run_tests.py`. Stub engine: `$W/engine_src/dummy_engine.cpp`.
- Logs: `$W/out/clean.log` (fresh config, installed from zip), `$W/out/dev.log` (run from source). Both: 10 of 10 tests pass.
- The native engine here is a STUB that echoes the mesh and prints progress. No AutoRemesher code was run in this study.

Labels: **[RUN]** observed by running. **[READ]** read in Blender's shipped source. **[INFER]** judgement, not tested.

## 1. Recommendation

1. Ship a GPL-3.0-or-later extension with the engine as a **separate executable in `bin/<platform>/`**, not a wheel.
2. Run it with `subprocess`; JSON lines on stdout; a modal operator with a 0.1 s timer polls it.
3. Exchange meshes as a small binary file in world space.
4. Give every engine the same contract. QuadriFlow then runs in a second headless Blender: no UI freeze, instant cancel, no build needed.
5. Make `execute()` the blocking path and `invoke()/modal()` the interactive one, so all logic is testable with `blender -b`.

Why a subprocess rather than a C++ Python module: an engine crash (`abort()`) became an error message and Blender survived **[RUN]**; cancel is a kill;
no Python ABI coupling. Hand-off costs under 1 s per 1M triangles, so in-process speed buys little.

## 2. Packaging [RUN unless noted]

Required keys **[READ `bl_pkg/cli/blender_ext.py:2088-2096`]**: `id, schema_version, name, tagline, version, type, maintainer, license, blender_version_min`.
Optional: `blender_version_max, website, copyright, permissions, tags, platforms, wheels`.

Recommended manifest (validated as the prototype's, with id/name changed for release):
```toml
schema_version = "1.0.0"
id = "retopro"
version = "0.1.0"
name = "RetoPro"
tagline = "Guided quad retopology with normal and height baking"
maintainer = "RetoPro Developers"
type = "add-on"
tags = ["Mesh", "Bake"]
blender_version_min = "5.3.0"
platforms = ["macos-arm64"]          # add windows-x64, linux-x64 when engines exist
license = ["SPDX:GPL-3.0-or-later"]
copyright = ["2026 RetoPro Developers"]
[permissions]
files = "Exchange temporary meshes with the engine and save baked maps"
[build]
paths_exclude_pattern = ["__pycache__/", "/.git/", "/*.zip", ".DS_Store", "/tests/"]
```

Traps found:
- **The installer drops the executable bit.** The zip stores `-rwxr-xr-x`; the installed file is `-rw-r--r--` (Python `ZipFile.extract`, `blender_ext.py:4344`).
  Wheels lose it too. Fix: `chmod` on first use (`engines.py`, tested). The fallback that copies to `extension_path_user()` for read-only repositories is written but its failure branch was not triggered.
- `tagline` and each permission reason: at most **64 characters**; the validator rejected a 68-character one. No trailing period (template guidance).
- `blender_version_min` needs three numbers in strict validation **[READ]**.
- `extension install-file` returned **exit code 0 on failure**. CI must check for `STATUS Installed` or that the operator exists.
- `--factory-startup` does not load installed extensions. Tests need an isolated user config instead.
- A `com.apple.quarantine` attribute on the zip did **not** propagate to the installed engine, and the ad-hoc-signed arm64 binary ran. The attribute was set by hand; no real browser download was tested.
- Wheels: a bundled `.dylib` loaded through `ctypes`, but wheels unpack into `extensions/.local/lib/python3.13/site-packages`, shared by all extensions. That is a further reason to prefer `bin/`.
- `--split-platforms` built one zip per platform, and the wrong-platform zip was refused with a clear message. It filters wheels by platform; whether it filters `bin/<platform>/` folders was not tested. **[INFER]** it does not, so the release script should stage one platform at a time.

Commands:
```sh
export BLENDER_USER_RESOURCES=$W/user_res BLENDER_USER_CONFIG=$W/user_cfg      # isolated
Blender --command extension validate SRC
Blender --command extension build --source-dir SRC --output-dir OUT
Blender --command extension install-file -r user_default -e OUT/retopro-0.1.0.zip
```

### Developer loop
Two forms work: a local repository whose directory is the parent of the source (`repo-add --directory`), or a **symlink** to the source inside a normal local repository.

**Use the symlink.** With the custom-directory repository, removing the extension **deleted the source folder** (tested on a copy). With a symlink, remove deleted only the link, and installing a zip over it replaced the link and left the source intact.
Never enable the same addon from two repositories: classes silently replace each other and unregister raises.

Hot reload that picked up an edit: `addon_utils.disable(M)`, delete `M` and `M.*` from `sys.modules`, `addon_utils.enable(M)`.

## 3. Long-running work

Contract: `engine --input in.rpm --output out.rpm ...`; stdout has one JSON object per line, for example
`{"event":"progress","progress":0.4,"message":"Solving field"}`, ending in `done` or `error`. Anything else goes to a log tail. Success needs exit code 0 **and** `done`.

A reader thread fills a queue and never touches `bpy`; the main thread drains it on each timer tick. stderr is merged into stdout so a full pipe cannot deadlock.

| Behaviour | Result [RUN] |
|---|---|
| Progress increases, result object created | pass |
| ESC / Cancel button / operator `cancel()` | process dead in 0.002 s; temp folder removed; no result object |
| ESC during a 1M-triangle QuadriFlow solve | 0.02 s |
| Engine error event, engine `abort()` | "Parameterization failed", "Engine crashed (SIGABRT)" |
| Source deleted during the job | "'Sphere' was deleted while the job was running" |
| Second job while one runs | blocked by `poll()` |

Rule: do not hold `bpy` references across modal events. Store `session_uid` and look it up again. The first prototype kept the object and failed with "StructRNA of type Object has been removed".

**What headless could not exercise.** In `-b`, `INVOKE_DEFAULT` ran `execute()` and no events are dispatched. Tests therefore call `invoke()` and `modal()` by hand on a real operator instance, with a fake `modal_handler_add` and fake events. The real timer calls ran, but real timer delivery, real ESC, redraw smoothness and the status bar were **not** seen.

## 4. UI in 5.3

Confirmed by introspection: `UILayout.panel(idname, default_closed)` returns (header, body); `panel_prop`; `progress(text, factor, type=BAR|RING)`; `enabled`, `active`, `alert`; `Operator.poll_message_set`; `WorkSpace.status_text_set` (string or draw callback); `Area.header_text_set`; `WindowManager.event_timer_add/remove`, `progress_begin/update/end`.
Note: plain RNA functions such as `event_timer_add` need `bl_rna.functions`; `hasattr` on the type returns False.

Proposed sidebar tab "RetoPro":
1. **High-Res Mesh**: pick object, show triangle count and issues, optional Prepare Mesh.
2. **Flow Guides**: draw, erase, clear, strength.
3. **Generate**: engine, target quads, seed, Generate; becomes a progress bar plus Cancel.
4. **UV and Bake**: unwrap, map size, cage distance, normal, height. Greyed out until step 3 has a result.

Step headers show a checkmark when complete. The prototype implements 1, 3 and a placeholder 4. Its `draw()` was checked with a recording fake layout that rejects unknown functions, arguments, icons, properties and operators. It was never rendered on screen.

Storage [RUN]:

| Data | Where | Why |
|---|---|---|
| Settings | PropertyGroup on Scene | saved; survived save and reload |
| Lineage (`source`, `is_generated`) | PropertyGroup on Object | saved with the mesh, supports many retopos per file |
| Job, progress, last error | Python module `runtime.py` | must not be saved. A WindowManager property reset to 0 on reload and was not affected by undo, so it also works for UI-only values |

## 5. Mesh hand-off [RUN, best of 3]

`.rpm` file: `RPMESH01`, four uint32 (verts, corners, faces, flags), float32 xyz, int32 corner_verts, int32 face_offsets (faces+1).

| Step | 998k tris | 3.996M tris |
|---|---|---|
| Read evaluated mesh, world space | 153 ms | 617 ms |
| of which `loop_triangles.foreach_get("vertices")` | 134 ms | 536 ms |
| Write file (22 / 88 MB) | 3.4 ms | 14.8 ms |
| Read and validate indices | 4.0 ms | 13.8 ms |
| Build mesh with `foreach_set`, plus validate | 436 ms | 1731 ms |
| `from_pydata` with numpy arrays | 1346 ms | 5374 ms |
| `from_pydata` with Python lists | 682 ms | not run |

Writes hit the OS file cache, so these are not disk speeds.

- Fast paths: `attributes["position"].data.foreach_get("vector")` took 0.1 ms against 9.4 ms for `vertices`. For all-triangle meshes `attributes[".corner_vert"]` took 0.7 ms against 134 ms.
- Use float32; float64 buffers were about 5 times slower. Avoid `from_pydata` with numpy arrays.
- `MeshPolygon.loop_total` is read-only. Set only `loop_start`.
- Transforms: export in world space so quads are even under non-uniform scale, then apply the inverse and copy `matrix_world`. Flip winding when the determinant is negative. Round trip with rotation, scale (2, 0.5, 1) and (-2, 0.5, 1) and a Displace modifier: error below 1e-5, volume positive. A zero scale axis has no inverse and should be blocked up front.
- Multires: the evaluated mesh follows the **viewport level** (level 1 gave 48 triangles, level 4 gave 3072). Raise `levels` to `total_levels` for the read, then restore.
- Sculpt mode: the operator requires Object mode. Dyntopo was only toggled, not sculpted on, so whether unsaved strokes are visible to the evaluated mesh is unknown.

## 6. Input preparation [RUN]

`diagnose.py` (numpy only) finds boundary, non-manifold and flipped edges, islands, loose vertices and degenerate triangles in **345 ms at 1M triangles** including the read. It found the defects planted in a dirty test mesh.

| Temporary copy, from 1M triangles | Time | Output |
|---|---|---|
| Voxel, size = dimension/100 | 0.34 s | 87k tris, manifold |
| Voxel, /200 | 0.44 s | 350k tris, manifold |
| Voxel, /400 | 0.74 s | 1.40M tris, manifold |
| Decimate, ratio 0.1 | 2.79 s | 100k tris, manifold |

Use the Remesh **modifier** with `bpy.data.meshes.new_from_object(evaluated)`: no operator context, original untouched. Voxel also repaired the dirty mesh, but kept both islands, and it rounds detail smaller than a voxel. Bake from the original, never from the voxel copy.

### QuadriFlow as the no-build fallback
`bpy.ops.object.quadriflow_remesh` arguments in 5.3.1: `use_mesh_symmetry=True, use_preserve_sharp=False, use_preserve_boundary=False, preserve_attributes=False, smooth_normals=False, mode='FACES' (RATIO|EDGE|FACES), target_ratio=1.0, target_edge_length=0.1, target_faces=4000, mesh_area=-1.0, seed=0`. There is no guide input.

| Input tris | Target | Time | Result |
|---|---|---|---|
| 9.8k | 1000 | 0.28 s | 969 quads |
| 39.6k | 5000 | 1.6 s | 4012 |
| 159k | 5000 | 1.6 s | 4006 |
| 159k | 20000 | 9.7 s | 15442 |
| 998k | 5000 | 12.5 s through the addon | 3549 |

All outputs were 100% quads on one smooth bumpy sphere. That says little about quality on real sculpts.

- **It rejects small edges.** A manifold mesh was refused as "needs to be manifold" because its shortest edge was 3.9e-5. The limit is in absolute units, between 7.7e-5 and 1.9e-4 in my tests. Scaling by 10 fixed it; the worker now rescales automatically. Dense sculpts will hit this often.
- **It is not repeatable**: five processes with the same mesh and seed gave 474, 466, 441, 478 and 467 faces. Tests must assert ranges.
- It undershoots the target, by 3 to 29% here.
- Truly non-manifold input is refused quickly and cleanly.

## 7. Headless tests

```sh
Blender -b --python-exit-code 1 --python tests/run_tests.py     # isolated config, extension enabled
```
- Plain `unittest`; exits non-zero on failure. 10 tests in 18 s, 16 s of which is the 1M-triangle case.
- `engine_job.py` and `diagnose.py` do not import `bpy`, so they can also be tested with ordinary Python.
- `self.report({'ERROR'})` raises `RuntimeError` through `bpy.ops`, so use `assertRaisesRegex`.
- Each test checks that no job and no temp folder is left behind.
- Build test meshes with numpy (`tests/gen.py`). `primitive_uv_sphere_add` at 1000x501 had not finished after 2 minutes.
- Still needed: one short manual checklist, or a scripted windowed run, for the real event loop.

## 8. Module layout

```
retopro/
  blender_manifest.toml
  __init__.py          register/unregister only
  properties.py        Scene settings, Object lineage
  runtime.py           current job, last error, redraw helper
  mesh_io.py           .rpm read/write, read_object_triangles, build_mesh
  diagnose.py          input checks (numpy)
  prepare.py           voxel/decimate temp copy, multires level handling      [not prototyped]
  guides.py            stroke storage, projection, export to the engine       [not prototyped]
  engine_job.py        process, progress, cancel (no bpy)
  engines.py           find binary, repair exec bit, build command lines
  engine_workers/quadriflow_worker.py
  op_source.py  op_guides.py  op_remesh.py  op_bake.py                        [only op_remesh prototyped]
  ui.py                sidebar tab
  bin/macos-arm64/retopro_engine
engine/                C++ fork and CLI (outside the shipped folder)
tests/                 gen.py, run_tests.py
```

## 9. Open items

- Real event loop, timer delivery, panel appearance: not verifiable headless.
- Windows and Linux: nothing run. Process flags for Windows are written but untested.
- Real Gatekeeper behaviour for a browser-downloaded release; notarization may matter if the engine is ever distributed outside Blender's installer.
- Licence: addon as GPL-3.0-or-later and MIT engine code are compatible as I understand it; the engine's bundled dependencies need their own check.
- During the session, `~/Library/Application Support/Blender/5.3/extensions/.cache/compat.dat` (a 120-byte cache in the real user config) was updated at 15:18:14. All my runs exported the isolated paths, and two repeat runs left it unchanged, so I do not think this work caused it; the user's open Blender or another agent is more likely. I could not prove which.

## Appendix: verified source

### engine_job.py
```python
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
```

### mesh_io.py
```python
"""Mesh hand-off. Array functions need only numpy; *_blender functions need bpy."""
import numpy as np

MAGIC = b"RPMESH01"   # little endian; header = magic + 4 x uint32 (verts, corners, faces, flags)


def write_rpm(path, co, corners, offsets):
    co = np.ascontiguousarray(co, np.float32); corners = np.ascontiguousarray(corners, np.int32)
    offsets = np.ascontiguousarray(offsets, np.int32)
    with open(path, "wb") as fh:
        fh.write(MAGIC)
        fh.write(np.array([co.size // 3, corners.size, offsets.size - 1, 0], np.uint32).tobytes())
        for a in (co, corners, offsets):
            fh.write(memoryview(a).cast("B"))


def read_rpm(path):
    with open(path, "rb") as fh:
        if fh.read(8) != MAGIC:
            raise ValueError("not an RPMESH01 file")
        nv, nc, nf, _ = (int(x) for x in np.fromfile(fh, np.uint32, 4))
        co = np.fromfile(fh, np.float32, nv * 3)
        corners = np.fromfile(fh, np.int32, nc)
        offsets = np.fromfile(fh, np.int32, nf + 1)
    if co.size != nv * 3 or corners.size != nc or offsets.size != nf + 1:
        raise ValueError("truncated mesh file")
    if nc and (corners.min() < 0 or corners.max() >= nv or offsets[0] != 0 or offsets[-1] != nc
               or np.any(np.diff(offsets) < 3)):
        raise ValueError("corrupt mesh indices")
    return co.reshape(-1, 3), corners, offsets


def _apply(matrix, co):
    m = np.array(matrix, np.float64)
    return (co.astype(np.float64) @ m[:3, :3].T + m[:3, 3]).astype(np.float32)


def read_object_triangles(obj, depsgraph):
    """World-space verts (n,3) and triangles (m,3) of the evaluated object. Requires Object mode."""
    ob_eval = obj.evaluated_get(depsgraph)
    me = ob_eval.to_mesh()
    try:
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        me.calc_loop_triangles()
        tris = np.empty(len(me.loop_triangles) * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
    finally:
        ob_eval.to_mesh_clear()
    tris = tris.reshape(-1, 3)
    if obj.matrix_world.determinant() < 0.0:
        tris = tris[:, ::-1]          # mirrored object: keep normals pointing outward
    return _apply(obj.matrix_world, co.reshape(-1, 3)), tris


def build_mesh(name, co, corners, offsets, matrix_world=None):
    """New Mesh datablock from flat arrays; world-space input is moved into matrix_world's space."""
    import bpy
    if matrix_world is not None:
        co = _apply(matrix_world.inverted(), co)   # raises ValueError on a singular matrix
        if matrix_world.determinant() < 0.0:
            face = np.repeat(np.arange(offsets.size - 1), np.diff(offsets))
            idx = offsets[face] + offsets[face + 1] - 1 - np.arange(corners.size)
            corners = corners[idx]
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co)); me.loops.add(len(corners)); me.polygons.add(len(offsets) - 1)
    me.vertices.foreach_set("co", np.ascontiguousarray(co, np.float32).ravel())
    me.loops.foreach_set("vertex_index", np.ascontiguousarray(corners, np.int32))
    me.polygons.foreach_set("loop_start", np.ascontiguousarray(offsets[:-1], np.int32))
    me.update(calc_edges=True)
    if me.validate(verbose=False):
        print("RetoPro: result mesh needed repair")
    return me
```

### engines.py
```python
"""Locates engine executables and builds their command lines."""
import os, platform, shutil, stat, sys
import bpy

HERE = os.path.dirname(os.path.realpath(__file__))


def platform_dir():
    system = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    arch = {"arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "x64")
    return f"{system}-{arch}"


def native_engine_path():
    exe = "retopro_engine" + (".exe" if sys.platform == "win32" else "")
    path = os.path.join(HERE, "bin", platform_dir(), exe)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"RetoPro engine is not available for {platform_dir()}")
    if not os.access(path, os.X_OK):
        # Blender's extension installer drops the executable bit when unzipping.
        try:
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:                       # read-only (system) repository: run a private copy
            dst = os.path.join(bpy.utils.extension_path_user(__package__, path="bin", create=True), exe)
            shutil.copyfile(path, dst); os.chmod(dst, 0o755)
            path = dst
    return path


def native_argv(src, dst, settings):
    return [native_engine_path(), "--input", src, "--output", dst,
            "--steps", settings.debug_steps, "--step-ms", settings.debug_step_ms, "--fail", settings.debug_fail]


def quadriflow_argv(src, dst, settings):
    worker = os.path.join(HERE, "engine_workers", "quadriflow_worker.py")
    return [bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "9", "--python", worker, "--",
            src, dst, settings.target_faces, settings.seed]
```

### op_remesh.py
```python
import os, shutil, tempfile, time
import bpy
from . import engines, mesh_io, runtime
from .engine_job import EngineJob


def find_result(context):
    src = context.scene.retopro.source
    if src is None:
        return None
    return next((o for o in context.scene.objects if o.retopro.is_generated and o.retopro.source == src), None)


class RETOPRO_OT_remesh(bpy.types.Operator):
    bl_idname = "retopro.remesh"
    bl_label = "Generate Retopology"
    bl_description = "Generate a quad mesh from the high-res object"
    bl_options = {'REGISTER', 'UNDO'}

    _timer = None
    _job = None
    _tmp = ""

    @classmethod
    def poll(cls, context):
        if runtime.job is not None:
            cls.poll_message_set("A RetoPro job is already running")
            return False
        if context.scene.retopro.source is None:
            cls.poll_message_set("Pick a high-res mesh first")
            return False
        if context.mode != 'OBJECT':
            cls.poll_message_set("Switch to Object mode")
            return False
        return True

    # -- shared -------------------------------------------------------------
    def _start(self, context):
        s = context.scene.retopro
        self._source_uid, self._source_name = s.source.session_uid, s.source.name
        self._matrix = s.source.matrix_world.copy()
        self._tmp = tempfile.mkdtemp(prefix="retopro_", dir=bpy.app.tempdir)
        src, self._dst = os.path.join(self._tmp, "in.rpm"), os.path.join(self._tmp, "out.rpm")
        co, tris = mesh_io.read_object_triangles(s.source, context.evaluated_depsgraph_get())
        if not len(tris):
            raise ValueError("The high-res object has no faces")
        mesh_io.write_rpm(src, co, tris, range(0, tris.size + 1, 3))
        build = engines.native_argv if s.engine == 'NATIVE' else engines.quadriflow_argv
        self._job = runtime.job = EngineJob(build(src, self._dst, s))
        runtime.cancel_requested, runtime.last_error = False, ""

    def _finish(self, context):
        # Never hold bpy references across modal events: undo or deletion invalidates them.
        source = next((o for o in bpy.data.objects if o.session_uid == self._source_uid), None)
        if source is None:
            raise ValueError(f"'{self._source_name}' was deleted while the job was running")
        me = mesh_io.build_mesh(source.name + "_retopo", *mesh_io.read_rpm(self._dst),
                                matrix_world=self._matrix)
        old = find_result(context)
        if old is not None:
            old_me, old.data = old.data, me
            old.matrix_world = self._matrix
            if old_me.users == 0:
                bpy.data.meshes.remove(old_me)
            ob = old
        else:
            ob = bpy.data.objects.new(me.name, me)
            (source.users_collection or (context.scene.collection,))[0].objects.link(ob)
            ob.matrix_world = self._matrix
        ob.retopro.is_generated, ob.retopro.source = True, source
        self.report({'INFO'}, f"Retopology: {len(me.polygons)} faces")

    def _cleanup(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._job is not None and self._job.state == EngineJob.RUNNING:
            self._job.cancel()
        runtime.job = self._job = None
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = ""
        if context.workspace:
            context.workspace.status_text_set(None)
        runtime.tag_redraw(context)

    def _fail(self, context, message):
        runtime.last_error = message
        if self._job and self._job.log:
            print("RetoPro engine log:\n" + self._job.log)
        self._cleanup(context)
        self.report({'ERROR'}, message)
        return {'CANCELLED'}

    # -- blocking path: scripts, tests, background mode ----------------------
    def execute(self, context):
        try:
            self._start(context)
            while self._job.state == EngineJob.RUNNING:
                self._job.poll()
                time.sleep(0.02)
            if self._job.state != EngineJob.DONE:
                return self._fail(context, self._job.error)
            self._finish(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        self._cleanup(context)
        return {'FINISHED'}

    # -- interactive path ----------------------------------------------------
    def invoke(self, context, _event):
        try:
            self._start(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        context.workspace.status_text_set("RetoPro: generating retopology  |  ESC: Cancel")
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'ESC' or runtime.cancel_requested:
            self._cleanup(context)
            self.report({'WARNING'}, "Retopology cancelled")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}                       # viewport stays usable
        if self._job.poll():
            runtime.tag_redraw(context)
        if self._job.state == EngineJob.RUNNING:
            return {'PASS_THROUGH'}
        if self._job.state != EngineJob.DONE:
            return self._fail(context, self._job.error)
        try:
            self._finish(context)
        except (OSError, ValueError) as ex:
            return self._fail(context, str(ex))
        self._cleanup(context)
        return {'FINISHED'}

    def cancel(self, context):                            # window closed / file loaded / quit
        self._cleanup(context)


class RETOPRO_OT_cancel(bpy.types.Operator):
    bl_idname = "retopro.cancel"
    bl_label = "Cancel"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, _context):
        return runtime.job is not None

    def execute(self, _context):
        runtime.cancel_requested = True
        return {'FINISHED'}


CLASSES = (RETOPRO_OT_remesh, RETOPRO_OT_cancel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    if runtime.job is not None:
        runtime.job.cancel(); runtime.job = None
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
```

### ui.py
```python
import bpy
from . import runtime
from .op_remesh import find_result


class RETOPRO_PT_main(bpy.types.Panel):
    bl_idname = "RETOPRO_PT_main"
    bl_label = "RetoPro"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RetoPro"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        s = context.scene.retopro
        result = find_result(context)
        idle = runtime.job is None

        header, body = layout.panel("retopro_source", default_closed=False)
        header.label(text="1. High-Res Mesh", icon='CHECKMARK' if s.source else 'MESH_DATA')
        if body:
            body.enabled = idle
            body.prop(s, "source")

        header, body = layout.panel("retopro_remesh", default_closed=False)
        header.label(text="3. Generate", icon='CHECKMARK' if result else 'MOD_REMESH')
        if body:
            col = body.column()
            col.enabled = idle and s.source is not None
            col.prop(s, "engine")
            col.prop(s, "target_faces")
            col.prop(s, "seed")
            if idle:
                body.operator("retopro.remesh", icon='PLAY')
            else:
                row = body.row(align=True)
                row.progress(factor=runtime.job.progress, type='BAR', text=runtime.job.message)
                row.operator("retopro.cancel", text="", icon='X')
            if runtime.last_error:
                row = body.row(); row.alert = True
                row.label(text=runtime.last_error, icon='ERROR')

        header, body = layout.panel("retopro_bake", default_closed=True)
        header.active = result is not None
        header.label(text="4. Bake", icon='RENDER_STILL')
        if body:
            body.enabled = idle and result is not None
            if result is None:
                body.label(text="Generate the retopology first", icon='INFO')


def register():
    bpy.utils.register_class(RETOPRO_PT_main)


def unregister():
    bpy.utils.unregister_class(RETOPRO_PT_main)
```

### diagnose.py
```python
"""Topology checks on plain triangle arrays (numpy only, no bmesh)."""
import numpy as np


def _components(nv, a, b):
    """Label connected vertices by min-label hooking with pointer jumping."""
    lab = np.arange(nv, dtype=np.int64)
    while True:
        la, lb = lab[a], lab[b]
        m = la != lb
        if not m.any():
            return lab
        lo, hi = np.minimum(la[m], lb[m]), np.maximum(la[m], lb[m])
        np.minimum.at(lab, hi, lo)
        while True:                          # compress
            nxt = lab[lab]
            if np.array_equal(nxt, lab):
                break
            lab = nxt
        a, b = a[m], b[m]


def analyse(co, tris):
    nv = len(co)
    t = tris.astype(np.int64)
    degenerate = (t[:, 0] == t[:, 1]) | (t[:, 1] == t[:, 2]) | (t[:, 2] == t[:, 0])
    e1, e2 = co[t[:, 1]] - co[t[:, 0]], co[t[:, 2]] - co[t[:, 0]]
    area = np.linalg.norm(np.cross(e1.astype(np.float64), e2), axis=1) * .5
    he = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    lo, hi = he.min(1), he.max(1)
    key = lo * nv + hi
    order = np.argsort(key, kind="stable")
    k = key[order]
    first = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    count = np.diff(np.r_[first, len(k)])
    direction = np.where(he[:, 0] < he[:, 1], 1, -1)[order]
    balance = np.add.reduceat(direction, first)
    ulo, uhi = lo[order][first], hi[order][first]
    lab = _components(nv, ulo, uhi)
    used = np.zeros(nv, bool); used[t.ravel()] = True
    return {"verts": nv, "tris": len(t), "boundary_edges": int((count == 1).sum()),
            "nonmanifold_edges": int((count > 2).sum()),
            "flipped_edges": int(((count == 2) & (balance != 0)).sum()),
            "islands": int(len(np.unique(lab[used]))), "loose_verts": int((~used).sum()),
            "degenerate_tris": int((degenerate | (area == 0)).sum()), "area": float(area.sum())}
```

### engine_workers/quadriflow_worker.py
```python
"""Runs Blender's own QuadriFlow in a second, headless Blender: same contract as the native engine."""
import json, os, sys, importlib.util
import bpy
import numpy as np


def ev(kind, progress, message):
    print(json.dumps({"event": kind, "progress": progress, "message": message}), flush=True)


src, dst, faces, seed = sys.argv[sys.argv.index("--") + 1:]
spec = importlib.util.spec_from_file_location(
    "mesh_io", os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "mesh_io.py"))
mesh_io = importlib.util.module_from_spec(spec); spec.loader.exec_module(mesh_io)

ev("progress", 0.05, "Loading mesh")
co, corners, offsets = mesh_io.read_rpm(src)
# QuadriFlow rejects a mesh with any edge shorter than ~1e-4 units, reporting it as "non-manifold".
a, b = co[corners], co[np.roll(corners, -1)]
inner = np.ones(len(corners), bool); inner[offsets[1:] - 1] = False      # skip pairs that span two faces
edge = np.linalg.norm(a[inner].astype(np.float64) - b[inner], axis=1)
if not edge.min() > 0.0:
    ev("error", 0, "The mesh has zero-length edges: use Prepare Mesh first"); sys.exit(3)
scale = max(1.0, 1e-3 / edge.min())
me = mesh_io.build_mesh("in", co * np.float32(scale), corners, offsets)
ob = bpy.data.objects.new("in", me)
bpy.context.collection.objects.link(ob)
bpy.context.view_layer.objects.active = ob
ob.select_set(True)
ev("progress", 0.1, "QuadriFlow solving")
try:
    res = bpy.ops.object.quadriflow_remesh(mode='FACES', target_faces=int(faces), seed=int(seed),
                                          use_mesh_symmetry=False)
except RuntimeError as ex:
    ev("error", 0, str(ex).replace("Error: ", "").strip()); sys.exit(3)
if res != {'FINISHED'}:
    ev("error", 0, "QuadriFlow could not remesh this surface"); sys.exit(3)
me = ob.data
co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
co /= np.float32(scale)
corners = np.empty(len(me.loops), np.int32); me.loops.foreach_get("vertex_index", corners)
starts = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get("loop_start", starts)
mesh_io.write_rpm(dst, co, corners, np.append(starts, len(corners)))
ev("done", 1, "OK")
```
