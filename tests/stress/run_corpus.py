# SPDX-License-Identifier: GPL-3.0-or-later
"""Run an engine binary over the stress corpus and write what happened to a table.

    python3 tests/stress/run_corpus.py --engine PATH [--quick] [--only head,shirt] [--out DIR]
    python3 tests/stress/run_corpus.py --check          # test the corpus itself, no engine needed
    python3 tests/stress/run_corpus.py --list

It restarts itself in an isolated headless Blender (tools/blender-isolated.sh), because numpy and the BVH trees are
there. Results: DIR/results.md and DIR/results.json, rewritten after every mesh. See README.md for the columns.

Everything in the table is measured here, on the output file, and does not trust the engine's report. The exit code is
1 when a run broke the contract in a way that no setting excuses (crash, timeout, bad file, silent loss, not
repeatable), otherwise 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

try:
    import bpy
except ImportError:
    bpy = None
if bpy is None:                                                    # started with a plain Python: go into Blender
    profile = tempfile.mkdtemp(prefix='retopro-stress-')
    try:
        code = subprocess.call(
            [os.path.join(ROOT, 'tools', 'blender-isolated.sh'), '--python-exit-code', '1', '--python',
             os.path.realpath(__file__), '--', *sys.argv[1:]],
            env=os.environ | {'RETOPRO_BLENDER_PROFILE': profile})
    except KeyboardInterrupt:
        code = 130
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    sys.exit(code)

sys.dont_write_bytecode = True                                     # Blender ignores PYTHONDONTWRITEBYTECODE
import numpy as np  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from mathutils.kdtree import KDTree  # noqa: E402

for folder in (HERE, os.path.dirname(HERE), os.path.join(os.path.dirname(HERE), 'engine')):
    if folder not in sys.path:
        sys.path.insert(0, folder)
import assets  # noqa: E402
import corpus  # noqa: E402
import guide_metrics as gm  # noqa: E402
import hard_surface  # noqa: E402

exchange = assets.core_module('exchange')

PRESETS = {'CUSTOM': (.5, 0.0, 80), 'ORGANIC': (.7, .2, 90), 'HARD_SURFACE': (.2, 0.0, 60)}      # ARCHITECTURE 9.2
SAMPLES = 20000                                                    # contract 7.3
SIGNALS = {getattr(signal, n).value: n for n in ('SIGSEGV', 'SIGBUS', 'SIGABRT', 'SIGILL', 'SIGFPE', 'SIGTRAP', 'SIGSYS')
           if hasattr(signal, n)}

# A process that dies from a crash signal makes macOS write a crash report into the user's Library. This library is
# loaded into the engine, catches those signals (also on the small stacks of worker threads after a stack overflow),
# prints a backtrace to stderr and leaves with 128 + signal. SIGUSR1 does the same: it is the harmless self-test.
GUARD_SOURCE = r'''
#include <execinfo.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static volatile sig_atomic_t first;
static void leave(int s) { (void)s; _exit(128 + first); }
static void caught(int s) {
    if (first) _exit(128 + first);
    first = s;
    alarm(5);
    static const char text[] = "\ncrash guard: caught a signal\n";
    (void)!write(2, text, sizeof text - 1);
    void* frames[64];
    backtrace_symbols_fd(frames, backtrace(frames, 64), 2);
    _exit(128 + s);
}
static void own_stack(void) {
    stack_t s;
    memset(&s, 0, sizeof s);
    s.ss_size = 1 << 17;
    s.ss_sp = malloc(s.ss_size);
    if (s.ss_sp) sigaltstack(&s, 0);
}
typedef struct { void* (*run)(void*); void* argument; } job;
static void* begin(void* p) { job j = *(job*)p; free(p); own_stack(); return j.run(j.argument); }
static int create(pthread_t* t, const pthread_attr_t* a, void* (*run)(void*), void* argument) {
    job* j = malloc(sizeof *j);
    if (!j) return pthread_create(t, a, run, argument);
    j->run = run; j->argument = argument;
    int e = pthread_create(t, a, begin, j);
    if (e) free(j);
    return e;
}
__attribute__((used)) static struct { const void* mine; const void* theirs; } swap
    __attribute__((section("__DATA,__interpose"))) = { (const void*)create, (const void*)pthread_create };
__attribute__((constructor)) static void install(void) {
    static const int all[] = { SIGSEGV, SIGBUS, SIGABRT, SIGILL, SIGFPE, SIGTRAP, SIGSYS, SIGUSR1 };
    own_stack();
    struct sigaction a;
    memset(&a, 0, sizeof a);
    a.sa_handler = caught;
    a.sa_flags = SA_ONSTACK | SA_NODEFER;
    for (unsigned i = 0; i < sizeof all / sizeof *all; ++i) sigaction(all[i], &a, 0);
    a.sa_handler = leave;
    sigaction(SIGALRM, &a, 0);
}
'''


# -- running the engine ----------------------------------------------------------------------------------------------

class Engine:
    """The binary under test: a private copy, so that a rebuild during the run does no harm."""

    def __init__(self, path: str, out: str, options) -> None:
        self.path = os.path.join(out, 'engine-under-test')
        shutil.copy2(path, self.path)
        os.chmod(self.path, 0o755)
        with open(self.path, 'rb') as fh:
            self.sha256 = hashlib.sha256(fh.read()).hexdigest()
        self.out, self.timeout, self.memory = out, options.timeout, options.memory_limit
        self.env = os.environ | {'VECLIB_MAXIMUM_THREADS': '1'}
        self.guard = self._build_guard() if platform.system() == 'Darwin' else None
        version = subprocess.run([self.path, '--version'], env=self.env, capture_output=True, text=True, timeout=60)
        self.version = json.loads(version.stdout)

    def _build_guard(self):
        source, library = (os.path.join(self.out, 'crash_guard' + e) for e in ('.c', '.dylib'))
        with open(source, 'w') as fh:
            fh.write(GUARD_SOURCE)
        # Both architectures: a program whose inserted library has only the other one is killed with a crash report.
        done = subprocess.run(['/usr/bin/clang', '-arch', 'arm64', '-arch', 'x86_64', '-O1', '-dynamiclib', '-o', library, source],
                              capture_output=True, text=True)
        if done.returncode:
            print('No crash guard:', done.stderr.strip()[-400:])
            return None
        self.env['DYLD_INSERT_LIBRARIES'] = library
        fifo = os.path.join(self.out, 'fifo')                      # reading it blocks until the self-test signal comes
        if os.path.exists(fifo):
            os.remove(fifo)
        os.mkfifo(fifo)
        child = subprocess.Popen([self.path, '--input', fifo, '--output', fifo + '.o', '--report', fifo + '.r'],
                                 env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            child.stdout.readline()                                # the start event: main() is running
            child.send_signal(signal.SIGUSR1)
            child.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
        os.remove(fifo)
        if child.returncode != 128 + signal.SIGUSR1:
            print(f'The crash guard does not work here (exit {child.returncode})')
            del self.env['DYLD_INSERT_LIBRARIES']
            return None
        return library

    def run(self, arguments: list[str], log: str) -> dict:
        """Exit code, events, wall time and peak memory of one run. Never raises for what the engine does."""
        begin = time.perf_counter()
        lines, stopped = [], None
        with open(log, 'wb') as err:
            child = subprocess.Popen([self.path, *arguments], env=self.env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=err,
                                     preexec_fn=None if self.guard else _no_core)
            reader = threading.Thread(target=lambda: lines.extend(child.stdout), daemon=True)
            reader.start()
            checked = 0.0
            while True:
                pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                if pid:
                    break
                now = time.perf_counter() - begin
                if now > self.timeout:
                    stopped = 'timeout'
                elif now - checked > 1:
                    checked = now
                    rss = subprocess.run(['ps', '-o', 'rss=', '-p', str(child.pid)], capture_output=True, text=True).stdout
                    if int(rss.strip() or 0) > self.memory * 1024 ** 2:
                        stopped = 'memory'
                if stopped:
                    child.kill()
                    _, status, usage = os.wait4(child.pid, 0)
                    break
                time.sleep(.005 if now < 1 else .03)
            seconds = time.perf_counter() - begin
            child.returncode = os.waitstatus_to_exitcode(status)
            reader.join(5)
            child.stdout.close()
        events, junk = [], 0
        for line in lines:
            try:
                event = json.loads(line)
                events.append(event if isinstance(event, dict) else {})
            except ValueError:
                junk += bool(line.strip())
        code = child.returncode
        name = None
        if not stopped:
            name = SIGNALS.get(-code if code < 0 else code - 128)
            if code < 0 and not name:
                name = signal.Signals(-code).name
        peak = usage.ru_maxrss / (1024 ** 2 if platform.system() == 'Darwin' else 1024)
        return {'exit': None if stopped else code, 'stopped': stopped, 'signal': name, 'events': events, 'log_lines': junk,
                'seconds': round(seconds, 2), 'peak_mb': round(peak)}


def _no_core():
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


# -- measuring meshes ------------------------------------------------------------------------------------------------

def components(count: int, a, b) -> np.ndarray:
    """Label of each of `count` nodes joined by the pairs (a, b)."""
    label = np.arange(count)
    while len(a):
        x, y = label[a], label[b]
        differ = x != y
        if not differ.any():
            break
        a, b, x, y = a[differ], b[differ], x[differ], y[differ]
        np.minimum.at(label, np.maximum(x, y), np.minimum(x, y))
        while True:
            jump = label[label]
            if np.array_equal(jump, label):
                break
            label = jump
    return label


def topology(co, corners, offsets) -> dict:
    """Counts of a polygon mesh, plus its boundary edges (pairs of vertices) and the loop label of each."""
    size = np.diff(offsets)
    face = np.repeat(np.arange(len(size)), size)
    after = np.arange(1, len(corners) + 1)
    after[offsets[1:][size > 0] - 1] = offsets[:-1][size > 0]
    a, b = corners.astype(np.int64), corners[after].astype(np.int64)
    n = len(co)
    key = np.minimum(a, b) * n + np.maximum(a, b)
    order = np.argsort(key, kind='stable')
    keys, start, times = np.unique(key[order], return_index=True, return_counts=True)
    same = np.unique(a * n + b, return_counts=True)[1]
    pairs = order[start[times == 2]], order[start[times == 2] + 1]
    label = components(len(size), face[pairs[0]], face[pairs[1]])
    more = np.flatnonzero(times > 2)
    for s, t in zip(start[more], times[more]):                    # few: join all faces of a non-manifold edge as well
        label[np.isin(label, label[face[order[s:s + t]]])] = label[face[order[s:s + t]]].min()
    single = keys[times == 1]
    edges = np.stack([single // n, single % n], 1)
    used, index = np.unique(edges, return_inverse=True)
    index = index.reshape(-1, 2)
    loop = components(len(used), index[:, 0], index[:, 1])[index[:, 0]] if len(edges) else np.empty(0, int)
    p = co.astype(float)
    sorted_corners = np.sort(np.where(np.arange(4) < size[:, None], corners[np.minimum(
        offsets[:-1, None] + np.arange(4), max(len(corners) - 1, 0))], -1), 1) if len(corners) else np.empty((0, 4))
    repeated = (np.diff(sorted_corners, axis=1) == 0) & (sorted_corners[:, 1:] >= 0)
    return {'faces': len(size), 'quads': int((size == 4).sum()), 'tris': int((size == 3).sum()),
            'other': int(((size != 3) & (size != 4)).sum()),
            'nonmanifold_edges': int((times > 2).sum()), 'inconsistent_edges': int((same > 1).sum()),
            'duplicate_faces': int(len(size) - len(np.unique(sorted_corners, axis=0))),
            'collapsed_faces': int(repeated.any(1).sum()),
            'boundary_edges': len(edges), 'boundary_loops': len(np.unique(loop)), 'islands': len(np.unique(label)),
            'median_edge': float(np.median(np.linalg.norm(p[keys // n] - p[keys % n], axis=1))) if len(keys) else 0.0,
            '_edges': edges, '_loop': loop}


def fan(corners, offsets) -> np.ndarray:
    """Triangles of polygons, and nothing for faces with fewer than three corners."""
    size = np.diff(offsets)
    out = []
    for k in range(2, int(size.max(initial=0))):
        s = offsets[:-1][size > k]
        out.append(np.stack([corners[s], corners[s + k - 1], corners[s + k]], 1))
    return np.concatenate(out) if out else np.empty((0, 3), np.int32)


def sample(co, tris, count: int, seed: int = 1):
    """Area-weighted random points and their unit normals."""
    p = co[tris].astype(float)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    double = np.linalg.norm(n, axis=1)
    rng = np.random.default_rng(seed)
    pick = np.minimum(np.searchsorted(np.cumsum(double), rng.random(count) * double.sum()), len(tris) - 1)
    r, s = np.sqrt(rng.random(count))[:, None], rng.random(count)[:, None]
    q = p[pick]
    return ((1 - r) * q[:, 0] + r * (1 - s) * q[:, 1] + r * s * q[:, 2],
            n[pick] / np.maximum(double[pick], 1e-300)[:, None], double.sum() / 2)


def segment_distance(points, a, b) -> np.ndarray:
    """Distance from each point to the nearest of the segments a-b."""
    if not len(a):
        return np.full(len(points), np.inf)
    d = b - a
    t = np.clip(((points[:, None] - a) * d).sum(2) / np.maximum((d * d).sum(1), 1e-300), 0, 1)
    return np.linalg.norm(points[:, None] - a - t[..., None] * d, axis=2).min(1)


class Subject:
    """One corpus mesh with everything about the input that is needed many times. Works in a box of size 2."""

    def __init__(self, name: str, size: int, cache: str) -> None:
        self.name, self.size = name, size
        base = os.path.join(cache, f'{name}_{size}_{_source_key()}')
        self.mesh, self.notes_file = base + '.rpmesh', base + '.json'
        guides = base + '.rpguides'
        begin = time.perf_counter()
        if not os.path.exists(self.notes_file):
            co, tris, strokes, notes = corpus.make(name, size)
            exchange.write_mesh(self.mesh, co, tris, np.arange(0, tris.size + 1, 3))
            exchange.write_guides(guides, strokes)
            with open(self.notes_file, 'w') as fh:
                json.dump(notes, fh)
        self.build_seconds = time.perf_counter() - begin
        self.co, corners, _ = exchange.read_mesh(self.mesh)
        self.tris = corners.reshape(-1, 3)
        self.strokes = exchange.read_guides(guides)
        with open(self.notes_file) as fh:
            self.notes = json.load(fh)
        self.area = exchange.surface_area(self.co, self.tris)
        low, high = self.co.min(0).astype(float), self.co.max(0).astype(float)
        self.centre, self.scale = (low + high) / 2, float((high - low).max()) / 2
        unit = self.to_unit(self.co)
        self.diagonal = float(np.linalg.norm(np.ptp(unit, axis=0)))
        ob = assets.to_object('stress_input', unit, self.tris)
        self.tree = BVHTree.FromObject(ob, bpy.context.evaluated_depsgraph_get())
        me = ob.data
        bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(me)
        self.points, self.normals, self.unit_area = sample(unit, self.tris, SAMPLES)
        self.loops = self._openings(unit) if not self.notes['dirty'] else []
        self.guides = guides
        self.sharp = self._sharp_edges(PRESETS['HARD_SURFACE'][2]) if self.notes['preset'] == 'HARD_SURFACE' else None

    def to_unit(self, co):
        return (co.astype(float) - self.centre) / self.scale

    def _sharp_edges(self, angle: float):
        """End points, in world units, of the input edges whose two faces turn by at least `angle` degrees."""
        grid = np.rint(self.to_unit(self.co) * (5e5 / self.diagonal)).astype(np.int64)
        _, first, weld = np.unique(grid, axis=0, return_index=True, return_inverse=True)
        co, t = self.co[first].astype(float), weld.ravel()[self.tris].astype(np.int64)
        n = np.cross(co[t[:, 1]] - co[t[:, 0]], co[t[:, 2]] - co[t[:, 0]])
        length = np.linalg.norm(n, axis=1)
        good = length > 1e-9 * length.max()                        # needles have no usable normal
        t, n = t[good], n[good] / length[good][:, None]
        halves = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), 1)
        face = np.tile(np.arange(len(t)), 3)
        key = halves[:, 0] * len(co) + halves[:, 1]
        order = np.argsort(key, kind='stable')
        keys, start, times = np.unique(key[order], return_index=True, return_counts=True)
        two = times == 2
        f, g = face[order[start[two]]], face[order[start[two] + 1]]
        keys = keys[two][(n[f] * n[g]).sum(1) <= math.cos(math.radians(angle))]
        return (co[keys // len(co)], co[keys % len(co)]) if len(keys) else None

    def _openings(self, unit) -> list:
        """Boundary loops of the welded input: vertices (n, 3) and length of each."""
        grid = np.rint(unit * (5e5 / self.diagonal)).astype(np.int64)
        _, first, weld = np.unique(grid, axis=0, return_index=True, return_inverse=True)
        t = topology(unit[first], weld.ravel()[self.tris].ravel(), np.arange(0, self.tris.size + 1, 3))
        co, out = unit[first], []
        for label in np.unique(t['_loop']):
            e = t['_edges'][t['_loop'] == label]
            out.append((co[np.unique(e)], float(np.linalg.norm(co[e[:, 0]] - co[e[:, 1]], axis=1).sum())))
        return out

    def guides_with_mirror(self, spacing: float, folder: str) -> str:
        """The guides file as the addon writes it with symmetry on (ARCHITECTURE 8.4, step 7)."""
        path = os.path.join(folder, 'guides.rpguides')
        exchange.write_guides(path, self.strokes + mirrored_strokes(self.strokes, self.notes['symmetry'], spacing))
        return path


def _source_key() -> str:
    digest = hashlib.sha256(bpy.app.version_string.encode())
    for module in (corpus, assets, exchange):
        with open(module.__file__, 'rb') as fh:
            digest.update(fh.read())
    return digest.hexdigest()[:10]


def mirrored_strokes(strokes, plane, spacing) -> list:
    """Mirrored copies of all runs on one side of the plane, without those that the artist drew twice. They are not
    snapped to the surface again, which matters only where the mesh itself is not symmetric."""
    normal, d = np.array(plane[:3]), plane[3]
    out = []
    for s in strokes:
        side = s.points.astype(float) @ normal - d
        crosses = side.min() < 0 < side.max()
        if np.abs(side).max() <= 2.5 * spacing or (crosses and s.closed and s.kind == 'LOOP'):
            continue
        cuts = np.flatnonzero(np.diff(side > 0)) + 1 if crosses else []
        for run in np.split(np.arange(len(side)), cuts):
            if len(run) < 2:
                continue
            p = s.points[run] - 2 * side[run, None] * normal
            n = s.normals[run] - 2 * (s.normals[run].astype(float) @ normal)[:, None] * normal
            near = max((np.linalg.norm(p[:, None] - o.points[None], axis=2).min(1) < 4 * spacing).mean()
                       for o in strokes if o.kind == s.kind)
            if near < .7:
                out.append(exchange.Stroke(s.id, s.kind, s.closed and not crosses, True, s.strength, s.radius,
                                           s.radius_in_edges, s.size_multiplier, p.astype(np.float32),
                                           n.astype(np.float32)))
    return out


def measure(subject: Subject, path: str, plane) -> dict:
    """Everything about the output file, by our own means."""
    co, corners, offsets = exchange.read_mesh(path)
    if not np.isfinite(co).all():
        return {'invalid': 'coordinates are not finite'}
    if len(corners) and (corners.min() < 0 or corners.max() >= len(co)):
        return {'invalid': 'a corner index is out of range'}
    if len(offsets) < 2:
        return {'invalid': 'no faces'}
    unit = subject.to_unit(co)
    result = topology(unit, corners, offsets)
    edges, loop, edge = result.pop('_edges'), result.pop('_loop'), result['median_edge']
    tris = fan(corners, offsets)
    result['area_ratio'] = round(exchange.surface_area(co, tris) / subject.area, 4)
    tolerance = max(edge, .01 * subject.diagonal)

    # coverage and lost patches by the definitions of contract 7.3
    tree = BVHTree.FromPolygons(unit.tolist(), tris.tolist())
    either = subject.notes['dirty']                               # some input normals are wrong there
    covered = np.zeros(SAMPLES, bool)
    for i, (p, n) in enumerate(zip(subject.points.tolist(), subject.normals.tolist())):
        _, normal, _, _ = tree.find_nearest(p, tolerance)
        if normal is None:
            continue
        if either or normal.x * n[0] + normal.y * n[1] + normal.z * n[2] > 0:
            covered[i] = True
        else:
            covered[i] = any(m.x * n[0] + m.y * n[1] + m.z * n[2] > 0
                             for _, m, _, _ in tree.find_nearest_range(p, tolerance))
    result['coverage'] = round(float(covered.mean()), 4)
    lost = subject.points[~covered]
    patches = []
    if len(lost):
        kd = KDTree(len(lost))
        for i, p in enumerate(lost):
            kd.insert(p, i)
        kd.balance()
        reach = 4 * math.sqrt(subject.unit_area / SAMPLES)
        pairs = np.array([(i, j) for i, p in enumerate(lost) for _, j, _ in kd.find_range(p, reach) if i < j]).reshape(-1, 2)
        label = components(len(lost), pairs[:, 0], pairs[:, 1])
        for k in np.unique(label):
            share = float((label == k).sum()) / SAMPLES
            if share >= .002:
                middle = lost[label == k].mean(0) * subject.scale + subject.centre
                patches.append({'center': [round(float(x), 6) for x in middle], 'area_ratio': round(share, 4)})
    result['lost_patches'] = sorted(patches, key=lambda x: -x['area_ratio'])

    # surface that is not in the input: webs between fingers, lids over sockets
    if len(tris):
        points, _, _ = sample(unit, tris, 4000)
        far = [subject.tree.find_nearest(p, tolerance)[0] is None for p in points.tolist()]
        result['stray'] = round(float(np.mean(far)), 4)

    # openings
    a, b = unit[edges[:, 0]], unit[edges[:, 1]]
    big = [0, 0]
    small = [0, 0]
    for points, length in subject.loops:
        group = big if length >= 8 * edge else small
        near = segment_distance(points[::max(1, len(points) // 100)], a, b) < 1.5 * edge
        group[0] += bool(near.mean() >= .5)
        group[1] += 1
    result['openings_large'], result['openings_small'] = big, small
    new = 0
    rim = np.vstack([p for p, _ in subject.loops]) if subject.loops else np.empty((0, 3))
    kd = KDTree(max(len(rim), 1))
    for i, p in enumerate(rim):
        kd.insert(p, i)
    kd.balance()
    for k in np.unique(loop):
        points = unit[np.unique(edges[loop == k])]
        close = [len(rim) > 0 and kd.find(p)[2] < 1.5 * edge for p in points]
        new += np.mean(close) < .5
    result['new_holes'] = None if subject.notes['dirty'] else int(new)

    if plane:
        normal = np.array(plane[:3])
        d = (plane[3] - normal @ subject.centre) / subject.scale
        mirror = unit - 2 * (unit @ normal - d)[:, None] * normal
        kd = KDTree(len(unit))
        for i, p in enumerate(unit):
            kd.insert(p, i)
        kd.balance()
        result['mirror_error'] = round(max(kd.find(p)[2] for p in mirror) / max(edge, 1e-12), 4)      # in quad edges
    result['median_edge'] = edge * subject.scale
    return result


def crumbs(co, corners, offsets, edge: float) -> int:
    """Loose pieces of the output that are smaller than one median edge: junk that an artist has to delete."""
    face = np.repeat(np.arange(len(offsets) - 1), np.diff(offsets))
    label = np.arange(len(co))
    while True:                                                    # smallest vertex index of each piece
        lowest = np.full(len(offsets) - 1, len(co))
        np.minimum.at(lowest, face, label[corners])
        after = label.copy()
        np.minimum.at(after, corners, lowest[face])
        if np.array_equal(after, label):
            break
        label = after
    low, high = np.full((len(co), 3), np.inf), np.full((len(co), 3), -np.inf)
    np.minimum.at(low, label[corners], co[corners].astype(float))
    np.maximum.at(high, label[corners], co[corners].astype(float))
    pieces = np.unique(label[corners])
    return int((np.linalg.norm(high[pieces] - low[pieces], axis=1) < edge).sum()) if len(pieces) > 1 else 0


def parts_claim(notes: dict, result: dict) -> list[str]:
    """Does the report own up to all parts that are missing? The artist reads two numbers: "9 parts of the source are
    missing" (islands_lost) and "21 small loose parts were left out" (islands_skipped)."""
    said = 0
    for w in result['report'].get('warnings', []):
        if w.get('code') in ('islands_lost', 'islands_skipped'):
            said += int((re.findall(r'\d+', w.get('message', '')) or ['0'])[0])
    missing = (notes['islands'] or 0) - (result['measured']['islands'] - result['measured']['crumbs'])
    return [] if notes['dirty'] or said >= missing else [f'report says {said} parts are missing or left out, but {missing} are']


def sharp_coverage(subject: Subject, path: str):
    """Share of the length of the input's sharp edges (60 degrees and more) that has an output edge on it, by the rule of
    a guide loop: 0.15 median edges and 20 degrees. None for a mesh without sharp edges."""
    if not subject.sharp:
        return None
    out = hard_surface.Output(*exchange.read_mesh(path))
    a, b = subject.sharp
    length = np.linalg.norm(b - a, axis=1)
    a, b, length = a[length > 0], b[length > 0], length[length > 0]
    pieces = np.maximum(np.ceil(length / (.1 * out.e)).astype(int), 1)
    owner = np.repeat(np.arange(len(a)), pieces)
    at = (np.arange(len(owner)) - np.repeat(np.cumsum(pieces) - pieces, pieces) + .5) / pieces[owner]
    points, tangents = a[owner] + at[:, None] * (b - a)[owner], ((b - a) / length[:, None])[owner]
    covered = hard_surface.edge_distance(out, points, tangents)[2]
    return round(float(np.average(covered, weights=(length / pieces)[owner])), 4)


def truth(subject: Subject, v: dict, result: dict, path: str, guides) -> list[str]:
    """What the engine's report claims against what is in its output file. Every string is an untruthful claim."""
    report, m, warnings, wrong = result['report'], result['measured'], result['warnings'], []
    co, corners, offsets = exchange.read_mesh(path)
    claim = report['output']
    for name, real in (('vertices', len(co)), *((k, m[k]) for k in ('faces', 'quads', 'tris', 'boundary_edges', 'nonmanifold_edges'))):
        if claim.get(name) is not None and claim[name] != real:
            wrong.append(f'report says {claim[name]} {name}, the file has {real}')
    for name, real, room in (('median_edge', m['median_edge'], .01), ('area', m['area_ratio'] * subject.area, .02)):
        if claim.get(name) is not None and abs(claim[name] - real) > room * real:
            wrong.append(f'report says {name} {claim[name]:.4g}, the file has {real:.4g}')
    if report['fit'] and report['fit'].get('achieved') not in (None, m['faces']):
        wrong.append(f"fit.achieved is {report['fit']['achieved']}, the file has {m['faces']} faces")
    ratio = report['coverage'].get('ratio')
    if ratio is not None and (ratio - m['coverage'] > .01 or (abs(ratio - m['coverage']) > .01 and not subject.notes['dirty'])):
        wrong.append(f"report says coverage {ratio:.3f}, measured {m['coverage']:.3f}")
    if (ratio is not None and ratio < report['coverage']['threshold']) != (result['exit'] == 5):
        wrong.append(f"exit {result['exit']} with coverage {ratio}")
    largest = m['lost_patches'][0]['area_ratio'] if m['lost_patches'] else 0
    for code, false in (('new_openings', m['boundary_edges'] == 0), ('nonmanifold_output', m['nonmanifold_edges'] == 0),
                        ('count_off_target', abs(m['faces'] / v['target'] - 1) < .149),
                        ('low_coverage', m['coverage'] > .985 and largest < .005)):
        if code in warnings and false:
            wrong.append(f'warning {code} without a reason')
    applied = (report.get('symmetry') or {}).get('applied')
    if v['symmetry'] and not applied and 'symmetry_failed' not in warnings:
        wrong.append('symmetry not applied and no symmetry_failed warning')
    if not v['guided']:
        return wrong

    strokes = exchange.read_guides(guides)
    if len(strokes) != len(result['strokes']):
        return wrong + [f"{len(result['strokes'])} strokes in the report, {len(strokes)} in the file"]
    h = gm.nominal_edge(report['input']['area'], v['target'])
    mesh = gm.Result(co, [corners[a:b] for a, b in zip(offsets, offsets[1:])])
    lines = []
    for s in strokes:
        points, normals = s.points, s.normals
        if s.kind == 'DENSITY':                                    # the engine filters paint too, guide_metrics.py does not
            points = gm.low_pass(points, s.closed, h, *gm.STRONG_FILTER)
            normals = normals[gm._nearest(points, s.points.astype(float))[0]]
        lines.append(types.SimpleNamespace(
            kind=s.kind, closed=s.closed, points=points, normals=normals, size_multiplier=s.size_multiplier,
            radius=(s.radius or 5.) * h if s.radius_in_edges or not s.radius else s.radius))
    records = gm.intended_strokes(lines, h)
    for i, (s, said) in enumerate(zip(strokes, result['strokes'])):
        if said['status'] == 'ignored':
            continue
        # Wide limits, because at low counts a few edges move the mean. tests/engine/test_acceptance.py is stricter.
        key, room, measure_it = {'FLOW': ('flow_error_deg', 3.0, gm.flow_error), 'LOOP': ('loop_coverage', .05, gm.loop_coverage),
                                 'DENSITY': ('size_achieved', .08, gm.achieved_size)}[s.kind]
        name = f'stroke {i} (id {s.id}, {s.kind.lower()})'
        if gm.status(s.kind, said[key], s.size_multiplier) != said['status']:
            wrong.append(f"{name}: status {said['status']} with {key} {said[key]}")
        if applied:                                                # only the part on the kept side is measured there
            continue
        real = measure_it(mesh, records, i)
        if (real is None) != (said[key] is None) or (real is not None and abs(real - said[key]) > room):
            wrong.append(f"{name}: report says {key} {said[key]}, measured {real}")
    return wrong


# -- one run ---------------------------------------------------------------------------------------------------------

def variants(notes: dict, options) -> list[dict]:
    """The settings to run for one mesh."""
    def v(target, guided, symmetry=False, keep=1, repeat=False):
        return dict(target=target, guided=guided, symmetry=symmetry, keep_openings=keep, repeat=repeat)
    out = []
    again = not options.no_repeat
    targets = options.targets or ([5000] if options.quick else [1500, 5000, 20000])
    for target in targets:
        middle = target == targets[len(targets) // 2]
        out += [v(target, False, repeat=middle and again), v(target, True, repeat=middle and again and not options.quick)]
        if notes['symmetry']:
            out += [v(target, True, True)]
            if not options.quick:
                out += [v(target, False, True)]
        if middle and notes['openings'] and not options.quick:
            out.append(v(target, False, keep=0))
    return out


def label(v: dict) -> str:
    return (f"{v['target']}{' guided' if v['guided'] else ''}{' sym' if v['symmetry'] else ''}"
            f"{'' if v['keep_openings'] else ' close'}")


def run_one(engine: Engine, subject: Subject, v: dict, options, folder: str) -> dict:
    os.makedirs(folder, exist_ok=True)
    adaptivity, anisotropy, sharp = PRESETS[options.preset or subject.notes['preset']]
    plane = subject.notes['symmetry'] if v['symmetry'] else None
    paths = {k: os.path.join(folder, k) for k in ('out.rpmesh', 'report.json', 'log.txt')}
    arguments = ['--input', subject.mesh, '--target-quads', str(v['target']), '--adaptivity', str(adaptivity),
                 '--anisotropy', str(anisotropy), '--sharp-angle', str(sharp), '--keep-openings', str(v['keep_openings'])]
    if v['guided']:
        spacing = .4 * exchange.nominal_edge(subject.area, v['target'])
        arguments += ['--guides', subject.guides_with_mirror(spacing, folder) if plane else subject.guides]
    if plane:
        arguments += ['--symmetry-plane', ','.join(repr(float(x)) for x in plane)]
    arguments += options.engine_args

    def once(suffix='', extra=()):
        files = [paths['out.rpmesh'] + suffix, paths['report.json'] + suffix]
        for f in files:
            if os.path.exists(f):
                os.remove(f)
        return engine.run([*arguments, '--output', files[0], '--report', files[1], *extra], paths['log.txt'] + suffix), files
    run, (mesh, report_file) = once()
    events = run.pop('events')
    errors = [e for e in events if e.get('event') == 'error']
    result = {'mesh': subject.name, 'variant': label(v), 'settings': v, **run, 'arguments': arguments,
              'error': errors[0].get('code') if errors else None, 'error_message': errors[0].get('message') if errors else None,
              'warnings': [], 'report': None, 'measured': None, 'strokes': [], 'repeatable': None}
    fail, note = [], []
    code = run['exit']
    good = code in (0, 5)
    if run['stopped']:
        fail.append(run['stopped'])
    elif run['signal']:
        fail.append(f"crash {run['signal']}")
    elif code not in (0, 1, 2, 3, 4, 5):
        fail.append(f'exit {code}')
    elif code in (2, 4) or (code == 3 and not subject.notes['dirty']):
        fail.append(f"refused: {result['error']}")
    elif not good:
        note.append(f"no result: {result['error']}")
    if not events or events[0].get('event') != 'start':
        fail.append('no start event')
    if good:
        if not events or events[-1].get('event') != 'done':
            fail.append('no done event')
        try:
            with open(report_file, encoding='utf-8') as fh:
                report = json.load(fh, parse_constant=lambda name: fail.append(f'{name} in the report'))
            result['report'] = report
            result['warnings'] = [w.get('code') for w in report.get('warnings', [])]
            result['strokes'] = report.get('strokes') or []
        except (OSError, ValueError) as error:
            fail.append(f'report: {error}')
        try:
            result['measured'] = measure(subject, mesh, plane)
        except (OSError, ValueError) as error:
            fail.append(f'output: {error}')
    elif os.path.exists(mesh) or os.path.exists(report_file):
        fail.append('files written in spite of the error')
    m = result['measured']
    if m and 'invalid' in m:
        fail.append(m['invalid'])
    elif m:
        judge(subject, v, result, fail, note, engine.version.get('capabilities', []))
        m['sharp_coverage'] = sharp_coverage(subject, mesh)
        m['crumbs'] = crumbs(*exchange.read_mesh(mesh), m['median_edge'])
        if m['crumbs']:
            note.append(f"{m['crumbs']} loose crumbs")
        if result['report'] and engine.version.get('capabilities'):
            fail += truth(subject, v, result, mesh, arguments[arguments.index('--guides') + 1] if v['guided'] else None)
            fail += parts_claim(subject.notes, result)
    if v['repeat'] and good and os.path.exists(mesh):
        same = []
        for suffix, extra in (('.again', ()), ('.threads1', ('--threads', '1'))):
            _, (other, _) = once(suffix, extra)
            same.append(os.path.exists(other) and _bytes(other) == _bytes(mesh))
        result['repeatable'] = {'same_settings': same[0], 'one_thread': same[1]}
        if not all(same):
            fail.append('not repeatable' if not same[0] else 'one thread gives another result')
    result['failures'], result['remarks'] = fail, note
    return result


def _bytes(path: str) -> bytes:
    with open(path, 'rb') as fh:
        return fh.read()


def judge(subject, v, result, fail, note, capabilities) -> None:
    """`fail`: what the contract forbids. `note`: what is bad, but reported or allowed."""
    m, warnings, exit_code = result['measured'], result['warnings'], result['exit']
    ratio = m['faces'] / v['target']
    if m['other']:
        fail.append(f"{m['other']} faces without 3 or 4 corners")
    if m['collapsed_faces']:
        fail.append(f"{m['collapsed_faces']} faces use a vertex twice")
    if m['coverage'] < .88 and exit_code == 0:                    # 0.9 with room for another sample sequence
        fail.append(f"silent loss: coverage {m['coverage']:.2f} with exit 0")
    largest = m['lost_patches'][0]['area_ratio'] if m['lost_patches'] else 0
    if (m['coverage'] < .96 or largest > .012) and 'low_coverage' not in warnings:
        fail.append(f'no low_coverage warning (coverage {m["coverage"]:.2f}, patch {largest:.1%})')
    if abs(ratio - 1) > .15:
        note.append(f'count {ratio:.2f}')
        if 'count_off_target' not in warnings:
            fail.append('no count_off_target warning')
    if m['nonmanifold_edges']:
        note.append(f"{m['nonmanifold_edges']} non-manifold edges")
        if 'nonmanifold_output' not in warnings:
            fail.append('no nonmanifold_output warning')
    if m['inconsistent_edges']:
        note.append(f"{m['inconsistent_edges']} edges with clashing winding")
    if m['duplicate_faces']:
        note.append(f"{m['duplicate_faces']} doubled faces")
    if m['new_holes']:
        note.append(f"{m['new_holes']} new holes")
        if subject.notes['closed'] and 'new_openings' not in warnings:
            fail.append('no new_openings warning')
    parts = subject.notes['islands']
    if parts and m['islands'] < parts:
        note.append(f"{parts - m['islands']} of {parts} parts missing")
        if not {'islands_lost', 'islands_skipped'} & set(warnings):
            fail.append('no warning about missing parts')
    elif parts and m['islands'] > parts:
        note.append(f"{m['islands']} parts instead of {parts}")
    kept, total = m['openings_large']
    if v['keep_openings'] and kept < total:
        note.append(f'{total - kept} of {total} large openings closed')
    if m.get('stray', 0) > .02:
        note.append(f"{m['stray']:.1%} of the result is off the input")
    if v['symmetry'] and 'symmetry' in capabilities:
        applied = ((result['report'] or {}).get('symmetry') or {}).get('applied')
        if applied and m['mirror_error'] > .001:
            fail.append(f"symmetry applied, but mirror error {m['mirror_error']}")
        if not applied:
            note.append('symmetry not applied')
    if v['guided'] and {'flow', 'loop', 'density'} & set(capabilities):
        missed = [s for s in result['strokes'] if s.get('status') == 'not_followed']
        if missed:
            note.append(f"{len(missed)} of {len(result['strokes'])} strokes not followed")
        if not result['strokes']:
            fail.append('no strokes in the report')


# -- tables ----------------------------------------------------------------------------------------------------------

def _statuses(strokes) -> str:
    """followed / partly / not followed / ignored"""
    count = [sum(s.get('status') == k for s in strokes) for k in ('followed', 'partly', 'not_followed', 'ignored')]
    return '/'.join(map(str, count)) if strokes else '-'


def write_tables(out: str, header: dict, subjects: dict, results: list) -> None:
    data = dict(header, meshes=subjects, runs=results)
    for name, text in (('results.json', json.dumps(data, indent=1, allow_nan=False)), ('results.md', markdown(data))):
        part = os.path.join(out, name + '.part')
        with open(part, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(part, os.path.join(out, name))


def markdown(data: dict) -> str:
    runs, lines = data['runs'], ['# Stress corpus results', '']
    bad = [r for r in runs if r['failures']]
    lines += [f"- Engine: `{data['engine']}`, version {data['version'].get('version')}, sha256 `{data['sha256'][:16]}`",
              f"- Capabilities: {', '.join(data['version'].get('capabilities', [])) or 'none'}",
              f"- {data['started']}, {data['machine']}, crash guard {'on' if data['crash_guard'] else 'OFF'}",
              f"- {len(runs)} runs, {len(bad)} with contract failures"
              f"{'' if data['finished'] else ' (still running, or stopped early)'}", '',
              'Coverage, patches, topology and openings are measured on the output file. Openings: kept of total, large '
              '+ smaller than 8 quad edges. Strokes: followed/partly/not/ignored. Repeat: same settings, one thread.', '',
              '| Mesh | Run | Exit | Faces / target | Coverage | Lost patches (largest) | Non-manifold | Non-quads | '
              'Openings | New holes | Strokes | Repeat | s | MB | Failures | Remarks | Warnings |',
              '|' + '---|' * 17]
    for r in runs:
        m = r['measured'] or {}
        valid = m if 'faces' in m else None
        code = r['stopped'] or r['signal'] or (f"{r['exit']}" + (f" {r['error']}" if r['error'] else ''))
        if valid:
            patches = m['lost_patches']
            large, small = m['openings_large'], m['openings_small']
            cells = [f"{m['faces']} ({m['faces'] / r['settings']['target']:.2f})", f"{m['coverage']:.3f}",
                     f"{len(patches)} ({patches[0]['area_ratio']:.1%})" if patches else '0', m['nonmanifold_edges'],
                     m['faces'] - m['quads'],
                     f'{large[0]}/{large[1]} + {small[0]}/{small[1]}' if large[1] + small[1] else '-',
                     '?' if m['new_holes'] is None else m['new_holes']]
        else:
            cells = ['-'] * 7
        repeat = r['repeatable']
        cells += [_statuses(r['strokes']),
                  '-' if repeat is None else '/'.join('yes' if x else 'NO' for x in repeat.values()),
                  r['seconds'], r['peak_mb'], '; '.join(r['failures']), '; '.join(r['remarks']), ', '.join(r['warnings'])]
        lines.append('| ' + ' | '.join(str(c).replace('|', '/') for c in (r['mesh'], r['variant'], code, *cells)) + ' |')
    lines += ['', '## Meshes', '', '| Mesh | Triangles | Openings | Parts | Strokes | What is hard about it |', '|' + '---|' * 6]
    for name, s in data['meshes'].items():
        lines.append(f"| {name} | {s['triangles']} | {s['notes']['openings']} | {s['notes']['islands'] or '?'} | "
                     f"{s['strokes']} | {s['notes']['about']} |")
    detailed = [r for r in runs if any(s.get('status') != 'ignored' for s in r['strokes'])]
    if detailed:
        lines += ['', '## Strokes', '', '| Mesh | Run | Stroke | Status | Reason | Flow error | Loop coverage | Size asked / got |',
                  '|' + '---|' * 8]

        def number(x, form='.2f'):
            return '-' if x is None else format(x, form)
        for r in detailed:
            for s in r['strokes']:
                lines.append(
                    f"| {r['mesh']} | {r['variant']} | {s.get('id')} {s.get('type')}{' mirrored' if s.get('mirrored') else ''} | "
                    f"{s.get('status')} | {s.get('reason') or ''} | {number(s.get('flow_error_deg'), '.1f')} | "
                    f"{number(s.get('loop_coverage'))} | {number(s.get('size_requested'))} / {number(s.get('size_achieved'))} |")
    return '\n'.join(lines) + '\n'


# -- checking the corpus itself --------------------------------------------------------------------------------------

def check_corpus(chosen, options) -> int:
    """Every generator runs twice with the same result, passes `corpus.check`, survives a round trip through
    exchange.py, and has the openings and parts that its notes promise."""
    failed = 0
    with tempfile.TemporaryDirectory(prefix='retopro-stress-') as folder:
        for name in chosen:
            begin = time.perf_counter()
            size = _size(name, options)
            try:
                co, tris, strokes, notes = corpus.make(name, size)
                seconds = time.perf_counter() - begin
                bad = corpus.check(co, tris, strokes, notes)
                again = corpus.make(name, size)
                if digest(co, tris, strokes) != digest(*again[:3]) or again[3] != notes:
                    bad.append('two calls give different results')
                mesh, guides = os.path.join(folder, 'm.rpmesh'), os.path.join(folder, 'g.rpguides')
                exchange.write_mesh(mesh, co, tris, np.arange(0, tris.size + 1, 3))
                co2, corners, offsets = exchange.read_mesh(mesh)
                if not (np.array_equal(co, co2) and np.array_equal(tris.ravel(), corners) and (np.diff(offsets) == 3).all()):
                    bad.append('the mesh file differs')
                written = [s for s in strokes if s.kind != 'SEAM']
                read = exchange.read_guides(guides) if exchange.write_guides(guides, strokes) else []
                if len(read) != len(written) or not all(
                        a.kind == b.kind and a.closed == b.closed and np.array_equal(a.points, b.points)
                        for a, b in zip(read, written)):
                    bad.append('the guides file differs')
                t = topology(co, tris.ravel(), np.arange(0, tris.size + 1, 3))
                if not notes['dirty']:
                    if t['boundary_loops'] != notes['openings']:
                        bad.append(f"{t['boundary_loops']} openings instead of {notes['openings']}")
                    if t['nonmanifold_edges'] or t['inconsistent_edges']:
                        bad.append(f"{t['nonmanifold_edges']} non-manifold, {t['inconsistent_edges']} badly wound edges")
                if notes['islands'] is not None and t['islands'] != notes['islands']:
                    bad.append(f"{t['islands']} parts instead of {notes['islands']}")
                kinds = [f'{k.lower()} {sum(s.kind == k for s in strokes)}' for k in assets.KINDS]
                print(f"{'FAIL' if bad else 'ok  '} {name:13} {len(tris):8} triangles (asked {size}), {t['islands']} parts, "
                      f"{t['boundary_loops']} openings, {t['nonmanifold_edges']} non-manifold; {', '.join(kinds)}; "
                      f"{seconds:.1f} s; {digest(co, tris, strokes)[:12]} {'; '.join(bad)}", flush=True)
                failed += bool(bad)
            except Exception as error:                             # one broken generator must not hide the others
                failed += 1
                traceback.print_exc()
                print(f'FAIL {name:13} {error}', flush=True)
    print(f'{len(chosen) - failed} of {len(chosen)} meshes are good')
    return int(failed > 0)


def digest(co, tris, strokes) -> str:
    h = hashlib.sha256(co.tobytes() + tris.tobytes())
    for s in strokes:
        h.update(repr((s.id, s.kind, s.closed, s.strength, s.radius, s.size_multiplier)).encode())
        h.update(s.points.tobytes() + s.normals.tobytes())
    return h.hexdigest()


def _size(name: str, options) -> int:
    return max(1000, round(corpus.CORPUS[name].size * options.size_factor))


# -- main ------------------------------------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='run_corpus.py', description='Run an engine over the stress corpus.')
    parser.add_argument('--engine', help='engine binary to test; it is copied first')
    parser.add_argument('--out', default=os.path.join(ROOT, 'tests', 'out', 'stress'), help='folder for results')
    parser.add_argument('--quick', action='store_true', help='one target count, three runs per mesh, no 3 million mesh')
    parser.add_argument('--only', default='', help='comma-separated mesh names')
    parser.add_argument('--targets', type=lambda s: [int(x) for x in s.split(',')], help='target counts instead of the default')
    parser.add_argument('--timeout', type=float, default=300, help='seconds per run (default 300)')
    parser.add_argument('--memory-limit', type=float, default=16, help='GB per run (default 16)')
    parser.add_argument('--size-factor', type=float, default=1.0, help='scales the triangle count of every mesh')
    parser.add_argument('--meshes', help='folder with generated meshes to use and to add to (default: meshes in --out)')
    parser.add_argument('--preset', choices=sorted(PRESETS), help='these settings for every mesh, not the fitting ones')
    parser.add_argument('--no-repeat', action='store_true', help='leave out the two repeated runs per mesh')
    parser.add_argument('--engine-args', type=str.split, default=[], help='extra engine options, as one string')
    parser.add_argument('--allow-crash-reports', action='store_true', help='run even when the crash guard does not work')
    parser.add_argument('--check', action='store_true', help='test the corpus instead of an engine')
    parser.add_argument('--list', action='store_true')
    options = parser.parse_args(argv)
    chosen = [n for n in options.only.split(',') if n] or corpus.names(options.quick)
    unknown = set(chosen) - set(corpus.CORPUS)
    if unknown:
        parser.error(f"unknown mesh {', '.join(sorted(unknown))}; there are {', '.join(corpus.CORPUS)}")
    if options.list:
        for e in corpus.CORPUS.values():
            print(f"{e.name:13} {e.size:8}  {'quick' if e.quick else '     '}  {e.about}")
        return 0
    if options.check:
        return check_corpus(chosen, options)
    if not options.engine:
        parser.error('--engine is required')
    out = os.path.abspath(options.out)
    cache = os.path.abspath(options.meshes) if options.meshes else os.path.join(out, 'meshes')
    os.makedirs(out, exist_ok=True)
    os.makedirs(cache, exist_ok=True)
    engine = Engine(options.engine, out, options)
    if not engine.guard and platform.system() == 'Darwin' and not options.allow_crash_reports:
        print('A crash of the engine would write a crash report into your Library. Use --allow-crash-reports to go on.')
        return 2
    path = os.path.abspath(options.engine)                         # without the user's name: reports are published
    header = {'engine': os.path.relpath(path, ROOT) if path.startswith(ROOT + os.sep) else os.path.basename(path), 'sha256': engine.sha256, 'version': engine.version,
              'crash_guard': bool(engine.guard), 'started': time.strftime('%Y-%m-%d %H:%M'), 'quick': options.quick,
              'preset': options.preset, 'load': os.getloadavg()[0],
              'machine': f'{platform.system()} {platform.machine()}, {os.cpu_count()} cores', 'finished': False}
    subjects, results = {}, []
    for name in chosen:
        try:
            subject = Subject(name, _size(name, options), cache)
        except Exception as error:
            traceback.print_exc()
            print(f'{name}: the generator failed: {error}')
            header.setdefault('generator_failures', []).append(name)
            continue
        subjects[name] = {'triangles': len(subject.tris), 'vertices': len(subject.co), 'area': subject.area,
                          'strokes': len(subject.strokes), 'file': subject.mesh, 'notes': subject.notes,
                          'build_seconds': round(subject.build_seconds, 1)}
        for v in variants(subject.notes, options):
            # a folder name with a space and an umlaut, because the contract allows both
            folder = os.path.join(out, 'jobs für alle', f"{name}_{label(v).replace(' ', '_')}")
            r = run_one(engine, subject, v, options, folder)
            results.append(r)
            m = r['measured'] or {}
            print(f"{name:13} {r['variant']:18} exit {r['stopped'] or r['signal'] or r['exit']}  faces {m.get('faces', '-')}  "
                  f"coverage {m.get('coverage', '-')}  {r['seconds']} s  {r['peak_mb']} MB  "
                  f"{'FAIL: ' + '; '.join(r['failures']) if r['failures'] else ''}  {'; '.join(r['remarks'])}", flush=True)
        write_tables(out, header, subjects, results)
        del subject
    header['finished'] = True
    write_tables(out, header, subjects, results)
    bad = sum(bool(r['failures']) for r in results)
    print(f"{len(results)} runs, {bad} with contract failures. {os.path.join(out, 'results.md')}")
    return int(bad > 0 or bool(header.get('generator_failures')))


if __name__ == '__main__':
    sys.exit(main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []))
