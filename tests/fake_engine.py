# SPDX-License-Identifier: GPL-3.0-or-later
"""Stand-in for retopro-engine: same command line, events, report and exit codes (ENGINE_CONTRACT.md), no remeshing.

It checks the input files by the contract's rules and writes a UV sphere of about the wanted face count, fitted to the
bounding box of the input. It imports nothing from the addon, so that it also tests the addon's file writers.

    RETOPRO_ENGINE_CMD='["/path/to/python", "/path/to/fake_engine.py"]'

RETOPRO_FAKE_MODE:
    ok            success (default)
    partial       a third of the surface is missing: status incomplete, exit 5
    gaps          exit 0 with `low_coverage` and one lost patch of 1.8%
    unfollowed    like ok, but no stroke was followed
    error         an `error` event (empty_result), exit 1
    crash         dies from a signal half way. SIGUSR1, because after a real crash signal macOS writes a
                  crash report into the user's Library, for every test run
    partly        like ok, but every stroke was only partly followed
    symmetry_failed  like ok, but a symmetry that was asked for is not applied: the result is not mirrored
    slow          like ok, but takes RETOPRO_FAKE_SECONDS (default 10) with steady progress
    no_done       writes everything and exits 0 without the `done` event
    no_start      kills itself before `start`, also for --version
    old_protocol  like ok, but says protocol 0, also for --version

RETOPRO_FAKE_STDERR=N writes N extra lines to stderr before the work starts.

RETOPRO_FAKE_WARNINGS='[["code", "message"], ...]' adds these warnings to the run, as events and in the report: for the
codes of contract section 7.4 that this stand-in has no geometry for (`sharp_edges_dropped`, `islands_skipped`, ...).

Like the real engines it refuses to write over a file that it reads (contract 6.1), takes the fallback of contract
section 11 step 6 for a mesh that the symmetry plane does not cut, and judges `new_openings` loop by loop (7.4);
`output.new_boundary_loops` is their number.

There are two real engines, one per guides core, and each names its core in --version, in the `start` event and in
the report. This one names a core only when its command line begins with `--fake-core NAME` (organic, hard, or anything
else to play a wrong program), so that two of them can stand in for the pair:

    RETOPRO_ENGINE_HARD_CMD='["/path/to/python", "/path/to/fake_engine.py", "--fake-core", "hard"]'
"""
import json
import math
import os
import signal
import struct
import sys
import time

import numpy as np

TOOL, VERSION = 'retopro-engine', '0.1.0'
CAPABILITIES = ['flow', 'loop', 'density', 'keep_openings', 'symmetry', 'fit']
MODES = ('ok', 'partial', 'gaps', 'unfollowed', 'partly', 'symmetry_failed', 'error', 'crash', 'slow', 'no_done',
         'no_start', 'old_protocol')
MODE = os.environ.get('RETOPRO_FAKE_MODE') or 'ok'
PROTOCOL = 0 if MODE == 'old_protocol' else 1
KIND = ('flow', 'loop', 'density', 'seam')
CLOSED, RADIUS_IN_EDGES, MIRRORED = 1, 2, 4

# option: (default, low, high, type); no range for paths
OPTIONS = {
    'input': None, 'output': None, 'report': None, 'guides': None, 'dump-dir': None, 'measure-only': None,
    'symmetry-plane': None,
    'target-quads': (5000, 50, 1000000, int), 'adaptivity': (.5, 0, 1, float), 'anisotropy': (0., 0, 1, float),
    'sharp-angle': (90., 0, 180, float), 'guide-strength': (.8, 0, 1, float), 'keep-openings': (1, 0, 1, int),
    'fit-tolerance': (.08, .01, .5, float), 'fit-iterations': (4, 1, 8, int), 'min-coverage': (.9, 0, 1, float),
    'threads': (0, 0, 256, int)}


class Fail(Exception):
    def __init__(self, code, exit_code, message):
        super().__init__(message)
        self.code, self.exit = code, exit_code


# -- events ----------------------------------------------------------------------------------------------------------

def write_line(text):
    try:
        sys.stdout.buffer.write(text.encode('utf-8') + b'\n')
        sys.stdout.buffer.flush()
    except OSError:
        os._exit(4)                            # nobody reads any more: contract section 9


def emit(event, **fields):
    write_line(json.dumps({'event': event, **fields}, ensure_ascii=False, allow_nan=False))


def progress(value, message):
    emit('progress', progress=round(value, 4), message=message)


def kill_self(name):
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name == 'nt':
        os._exit(1)
    os.kill(os.getpid(), getattr(signal, name))
    time.sleep(10)


# -- command line ----------------------------------------------------------------------------------------------------

def parse(argv):
    values = {k: v[0] if v else None for k, v in OPTIONS.items()}
    i = 0
    while i < len(argv):
        name = argv[i][2:] if argv[i].startswith('--') else ''
        if name not in OPTIONS:
            raise Fail('usage', 2, f'Unknown option {argv[i]}'[:60])
        if i + 1 >= len(argv):
            raise Fail('usage', 2, f'--{name} needs a value')
        text, rule = argv[i + 1], OPTIONS[name]
        if rule:
            try:
                value = rule[3](text)
            except ValueError:
                raise Fail('usage', 2, f'--{name} needs a number') from None
            if not rule[1] <= value <= rule[2]:
                raise Fail('usage', 2, f'--{name} is out of range')
            values[name] = value
        else:
            values[name] = text
        i += 2
    for name in ('input', 'output', 'report'):
        if not values[name]:
            raise Fail('usage', 2, f'--{name} is required')
    if values['dump-dir'] and not os.path.isdir(values['dump-dir']):
        raise Fail('usage', 2, '--dump-dir must be an existing directory')
    if values['symmetry-plane']:
        try:
            plane = np.array([float(x) for x in values['symmetry-plane'].split(',')])
        except ValueError:
            plane = np.zeros(0)
        if plane.shape != (4,) or not np.isfinite(plane).all() or abs(np.linalg.norm(plane[:3]) - 1) > 1e-3:
            raise Fail('usage', 2, '--symmetry-plane needs nx,ny,nz,d')
        values['symmetry-plane'] = plane
    # Contract 6.1: a file that is written, or its temporary .part name, must not be a file that is read, and the two
    # results must be two files. Checked before anything is touched.
    read = [(name, values[name]) for name in ('input', 'guides', 'measure-only') if values[name]]
    written = [('output', values['output']), ('report', values['report'])]
    for target, path in written:
        for source, other in read:
            if same_file(path, other) or same_file(path + '.part', other):
                raise Fail('usage', 2, f'--{target} names the same file as --{source}'[:60])
    (_, a), (_, b) = written
    if same_file(a, b) or same_file(a + '.part', b) or same_file(a, b + '.part'):
        raise Fail('usage', 2, '--output names the same file as --report')
    return values


def same_file(a, b):
    """Equal text, or both exist and are one file on disk (a link, `..`, another spelling)."""
    if a == b:
        return True
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except OSError:
        return False


# -- files -----------------------------------------------------------------------------------------------------------

def read_file(path):
    try:
        with open(path, 'rb') as fh:
            return fh.read()
    except OSError:
        raise Fail('read_failed', 4, 'Cannot read an input file') from None


def write_file(path, data):
    try:
        with open(path + '.part', 'wb') as fh:
            fh.write(data)
            fh.flush()
        os.replace(path + '.part', path)
    except OSError:
        raise Fail('write_failed', 4, 'Cannot write a result file') from None


def read_mesh(path, corners_per_face):
    data = read_file(path)

    def bad(why):
        return Fail('bad_mesh', 3, f'Mesh file is damaged: {why}')
    if len(data) < 64 or data[:4] != b'RPMF':
        raise bad('header')
    version, _, header, nv, nf, nc = struct.unpack_from('<IIIQQQ', data, 4)
    if version != 1 or header < 64:
        raise bad('version')
    if max(nv, nf, nc) >= 2 ** 31:
        raise bad('counts')
    if len(data) < header + 12 * nv + 4 * (nf + 1) + 4 * nc:
        raise bad('too short')
    co = np.frombuffer(data, '<f4', 3 * nv, header).reshape(-1, 3)
    offsets = np.frombuffer(data, '<u4', nf + 1, header + 12 * nv).astype(np.int64)
    corners = np.frombuffer(data, '<u4', nc, header + 12 * nv + 4 * (nf + 1)).astype(np.int64)
    if offsets[0] != 0 or offsets[-1] != nc or (np.diff(offsets) < 0).any():
        raise bad('offsets')
    if nf == 0:
        raise Fail('no_faces', 3, 'The mesh has no faces')
    sizes = np.diff(offsets)
    if not np.isin(sizes, corners_per_face).all():
        raise Fail('not_triangles', 3, 'The mesh has faces that are not triangles')
    if corners.max() >= nv:
        raise Fail('bad_index', 3, 'A face uses a vertex that does not exist')
    if not np.isfinite(co).all():
        raise Fail('non_finite', 3, 'The mesh has invalid coordinates')
    return co.astype(np.float64), corners, offsets


def mesh_bytes(co, corners, offsets):
    return (struct.pack('<4sIIIQQQ24x', b'RPMF', 1, 0, 64, len(co), len(offsets) - 1, len(corners))
            + co.astype('<f4').tobytes() + offsets.astype('<u4').tobytes() + corners.astype('<u4').tobytes())


def read_guides(path):
    data = read_file(path)

    def bad(why):
        return Fail('bad_guides', 3, f'Guides file is damaged: {why}')
    if len(data) < 32 or data[:4] != b'RPGF':
        raise bad('header')
    version, _, header, ns, np_, record_size, _ = struct.unpack_from('<7I', data, 4)
    if version != 1 or header < 32 or record_size < 48:
        raise bad('version')
    if len(data) < header + record_size * ns + 24 * np_:
        raise bad('too short')
    at = header + record_size * ns
    points = np.frombuffer(data, '<f4', 3 * np_, at).reshape(-1, 3).astype(np.float64)
    normals = np.frombuffer(data, '<f4', 3 * np_, at + 12 * np_).reshape(-1, 3)
    if not np.isfinite(points).all() or not np.isfinite(normals).all():
        raise bad('coordinates')
    records = []
    for i in range(ns):
        uid, kind, flags, strength, radius, size, first, count = struct.unpack_from('<3I3f2I', data,
                                                                                    header + i * record_size)
        if kind > 3 or first + count > np_ or count < (4 if flags & CLOSED else 2):
            raise bad(f'stroke {i}')
        if not all(map(math.isfinite, (strength, radius, size))) or radius < 0 or (kind == 2 and radius == 0):
            raise bad(f'values of stroke {i}')
        records.append(dict(index=i, id=uid, kind=kind, flags=flags, strength=min(max(strength, 0), 1), radius=radius,
                            size=min(max(size, .25), 2), points=points[first:first + count]))
    return records


# -- geometry --------------------------------------------------------------------------------------------------------

def face_table(corners, offsets):
    """(face, a, b) for each directed edge."""
    sizes = np.diff(offsets)
    face = np.repeat(np.arange(len(sizes)), sizes)
    following = np.arange(len(corners)) + 1
    ends = offsets[1:][sizes > 0] - 1
    following[ends] = offsets[:-1][sizes > 0]
    return face, corners, corners[following]


def areas(co, corners, offsets):
    """Per face, by fans; the faces here have three or four corners."""
    face, a, b = face_table(corners, offsets)
    origin = co[corners[np.minimum(offsets[:-1], len(corners) - 1)]][face]
    cross = np.cross(co[a] - origin, co[b] - origin)
    total = np.stack([np.bincount(face, cross[:, k], len(offsets) - 1) for k in range(3)], 1)
    return np.linalg.norm(total, axis=1) / 2


def labels(count, a, b):
    """For each element the smallest element of its connected group."""
    label = np.arange(count)
    while True:
        la, lb = label[a], label[b]
        split = la != lb
        if not split.any():
            return label
        np.minimum.at(label, np.maximum(la[split], lb[split]), np.minimum(la[split], lb[split]))
        while not np.array_equal(label, label[label]):
            label = label[label]


def groups(count, a, b, used):
    """Number of connected groups among the used elements."""
    return int(len(np.unique(labels(count, a, b)[used])))


def rim(co, corners, offsets):
    """The two ends of every edge with one face."""
    _, a, b = face_table(corners, offsets)
    keys, counts = np.unique(np.minimum(a, b) * len(co) + np.maximum(a, b), return_counts=True)
    keys = keys[counts == 1]
    return keys // len(co), keys % len(co)


def new_openings(source, result, median_edge):
    """How many boundary loops of the result are openings that the input does not have (contract section 7.4).

    A loop belongs to an opening of the input when at least half of its vertices lie within 1.5 edges of a boundary
    edge of the input; the edge is the larger of the result's median edge and the loop's own mean edge. Every other
    loop is new, and so is every loop but one of several that belong to the same boundary loop of the input."""
    co, lo, hi = result[0], *rim(*result)
    if not len(lo):
        return 0
    loop = labels(len(co), lo, hi)
    names = np.unique(loop[lo])
    in_co, in_lo, in_hi = source[0], *rim(*source)
    if not len(in_lo):
        return len(names)
    opening = labels(len(in_co), in_lo, in_hi)[in_lo]
    p, along = in_co[in_lo], in_co[in_hi] - in_co[in_lo]
    length = np.maximum((along ** 2).sum(1), 1e-300)
    new, owned = 0, {}
    for name in names:
        edges = loop[lo] == name
        points = co[np.unique(np.concatenate([lo[edges], hi[edges]]))]
        reach = 1.5 * max(median_edge, float(np.linalg.norm(co[lo[edges]] - co[hi[edges]], axis=1).mean()))
        t = np.clip(((points[:, None] - p[None]) * along[None]).sum(2) / length[None], 0, 1)
        distance = np.linalg.norm(p[None] + t[..., None] * along[None] - points[:, None], axis=2)
        near = distance.min(1) <= reach
        if 2 * near.sum() < len(points):
            new += 1
            continue
        which, votes = np.unique(opening[distance.argmin(1)[near]], return_counts=True)
        owned[which[votes.argmax()]] = owned.get(which[votes.argmax()], 0) + 1
    return new + sum(count - 1 for count in owned.values())


def topology(co, corners, offsets):
    _, a, b = face_table(corners, offsets)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    keys, counts = np.unique(lo * len(co) + hi, return_counts=True)
    lo, hi = keys // len(co), keys % len(co)
    rim = counts == 1
    on_rim = np.zeros(len(co), bool)
    on_rim[lo[rim]] = on_rim[hi[rim]] = True
    valence = np.bincount(np.concatenate([lo, hi]), minlength=len(co))
    used = np.zeros(len(co), bool)
    used[corners] = True
    return dict(irregular_vertices=int((used & ~on_rim & (valence != 4)).sum()), boundary_edges=int(rim.sum()),
                boundary_loops=groups(len(co), lo[rim], hi[rim], on_rim) if rim.any() else 0,
                nonmanifold_edges=int((counts > 2).sum()), islands=groups(len(co), lo, hi, used),
                median_edge=float(np.median(np.linalg.norm(co[lo] - co[hi], axis=1))))


def uv_sphere(co, target, plane):
    """All quads except for the two caps, counter-clockwise from outside, symmetric to the plane when there is one."""
    if plane is None:
        axes = np.eye(3)
    else:
        n = plane[:3] / np.linalg.norm(plane[:3])
        u = np.cross(np.eye(3)[np.abs(n).argmin()], n)
        u /= np.linalg.norm(u)
        axes = np.stack([n, u, np.cross(n, u)])
    local = co @ axes.T
    low, high = local.min(0), local.max(0)
    centre, half = (low + high) / 2, (high - low) / 2
    if plane is not None:                      # centred on the plane, wide enough for the larger side
        d = plane[3] / np.linalg.norm(plane[:3])
        centre[0], half[0] = d, max(abs(low[0] - d), abs(high[0] - d))
    half = np.maximum(half, .005 * np.linalg.norm(high - low))
    columns = max(8, 4 * round(math.sqrt(2 * target) / 4))
    rows = max(3, round(target / columns))
    quarter = np.arange(columns // 4 + 1) * 2 * math.pi / columns
    c, s = np.cos(quarter), np.sin(quarter)
    c[-1] = s[0] = 0.0
    c = np.concatenate([c, -c[-2::-1]])        # exactly symmetric: half a turn, then the other half
    s = np.concatenate([s, s[-2::-1]])
    c, s = np.concatenate([c, c[-2:0:-1]]), np.concatenate([s, -s[-2:0:-1]])
    th = math.pi * np.arange(1, rows) / rows
    ring = np.stack([np.outer(np.sin(th), c), np.outer(np.sin(th), s), np.repeat(-np.cos(th)[:, None], columns, 1)], 2)
    unit = np.vstack([ring.reshape(-1, 3), [(0, 0, -1), (0, 0, 1)]])
    j, i = (x.ravel() for x in np.meshgrid(np.arange(rows - 2), np.arange(columns), indexing='ij'))
    k = (i + 1) % columns
    quads = np.stack([i + j * columns, k + j * columns, k + (j + 1) * columns, i + (j + 1) * columns], 1)
    i = np.arange(columns)
    k, top, south = (i + 1) % columns, (rows - 2) * columns, (rows - 1) * columns
    tris = np.concatenate([np.stack([k, i, np.full(columns, south)], 1),
                           np.stack([top + i, top + k, np.full(columns, south + 1)], 1)])
    corners = np.concatenate([quads.ravel(), tris.ravel()])
    offsets = np.concatenate([np.arange(0, quads.size + 1, 4), quads.size + np.arange(3, tris.size + 1, 3)])
    return (unit * half + centre) @ axes, corners, offsets


# -- report ----------------------------------------------------------------------------------------------------------

def stroke_entry(record, edge, options):
    """One report entry whose numbers agree with its status (contract section 7.3)."""
    kind, points, plane = KIND[record['kind']], record['points'], options['symmetry-plane']
    path = np.vstack([points, points[:1]]) if record['flags'] & CLOSED else points
    length = float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())
    entry = dict(index=record['index'], id=record['id'], type=kind, mirrored=bool(record['flags'] & MIRRORED),
                 status='followed', reason='', length=length, length_in_edges=length / edge, flow_error_deg=None,
                 loop_coverage=None, size_requested=record['size'] if kind == 'density' else None, size_achieved=None)
    if kind == 'seam':
        return dict(entry, status='ignored', reason='unsupported')
    if record['strength'] == 0 or (kind != 'density' and options['guide-strength'] == 0):
        return dict(entry, status='ignored', reason='disabled')
    if isinstance(plane, np.ndarray) and (points @ plane[:3] - plane[3] < (0 if kind == 'density' else -edge)).all():
        return dict(entry, status='ignored', reason='other_side')
    lost, half = MODE == 'unfollowed', MODE == 'partly'
    if lost or half:
        small = kind == 'loop' and record['flags'] & CLOSED and length / (2 * math.pi) < 4 * edge
        entry.update(status='not_followed' if lost else 'partly',
                     reason='too_few_quads' if small or length < 4 * edge else 'unknown')
    if kind == 'density':
        size = record['size']
        if half and size == 1:                 # asks for nothing, so it cannot be half followed
            return dict(entry, status='followed', reason='', size_achieved=1.0)
        factor = (2 if lost else 1.5 if half else 1.1) if size <= 1 else (.5 if lost else .65 if half else .9)
        entry['size_achieved'] = factor * size
        if lost and size > .5:
            entry['size_achieved'] = None      # null counts as not followed
    else:
        entry['flow_error_deg'] = 24.5 if lost else 17.5 if half else 4.2
        if kind == 'loop':
            entry['loop_coverage'] = .31 if lost else .7 if half else .97
    return entry


def run(options, began, named):
    warnings = []

    def warn(code, message):
        warnings.append({'code': code, 'message': message})
        emit('warning', code=code, message=message)
    progress(0.0, 'Reading')
    for i in range(int(os.environ.get('RETOPRO_FAKE_STDERR') or 0)):
        sys.stderr.write(f'fake engine log line {i}: the core writes a lot to stderr\n')
    write_line('This line is log text, not an event')
    co, corners, offsets = read_mesh(options['input'], (3,))
    face_area = areas(co, corners, offsets)
    total = float(face_area.sum())
    if not total > 0:
        raise Fail('zero_area', 3, 'The surface has no area')
    strokes = read_guides(options['guides']) if options['guides'] else []
    used = np.unique(corners)
    box = np.ptp(co[used], axis=0)
    diagonal, middle = float(np.linalg.norm(box)), (co[used].min(0) + co[used].max(0)) / 2
    source = topology(co, corners, offsets)
    target, plane = options['target-quads'], options['symmetry-plane']
    edge = math.sqrt(total / target)
    progress(.05, 'Building the working mesh')
    if any(r['kind'] == 3 for r in strokes):
        warn('seam_ignored', 'Seam strokes are not used by the engine')
    if source['nonmanifold_edges']:
        warn('nonmanifold_input', f'{source["nonmanifold_edges"]} edges have more than two faces')

    steps, seconds = (100, float(os.environ.get('RETOPRO_FAKE_SECONDS') or 10)) if MODE == 'slow' else (5, 0)
    for i in range(steps):
        progress(.05 + .9 * (i + 1) / steps, 'Solving frame field' if i < steps // 2 else 'Extracting quads')
        time.sleep(seconds / steps)
        if i == steps // 2 and MODE == 'crash':
            sys.stderr.write('fake engine: about to crash\n')
            kill_self('SIGUSR1')
        if i == steps // 2 and MODE == 'error':
            raise Fail('empty_result', 1, 'No solve produced a face')

    measure = options['measure-only']
    # Contract section 11, step 6: a mesh that the plane does not cut is not mirrored (its image would be a second
    # copy), and the run says so. The mode `symmetry_failed` stands for a join that failed.
    applied = plane is not None and not measure
    if applied:
        side = co[used] @ plane[:3] / np.linalg.norm(plane[:3]) - plane[3] / np.linalg.norm(plane[:3])
        uncut = not ((side < 0).any() and (side > 0).any()) and not (side == 0).any()
        if uncut or MODE == 'symmetry_failed':
            applied = False
            warn('symmetry_failed', 'Symmetry did not work here; the result is not mirrored')
        if uncut:
            warn('asymmetric_source', 'The source is not symmetric; the mirrored side may not fit')
    if measure:
        out = read_mesh(measure, (3, 4))
    else:
        out = uv_sphere(co[used], target, plane if applied else None)
    progress(.95, 'Measuring')
    result, sizes, faces = topology(*out), np.diff(out[2]), len(out[2]) - 1
    quads = int((sizes == 4).sum())
    ratio, islands, patches = .998, [], []
    where = [round(float(x), 6) for x in middle + (0, 0, box[2] / 2)]
    if MODE == 'partial':
        ratio = min(.66, .9 * options['min-coverage'])
        islands = [{'center': where, 'area_ratio': .3, 'coverage': 0.0}]
        patches = [{'center': where, 'area_ratio': .3}]
        warn('islands_lost', '1 part of the source is missing')
    elif MODE == 'gaps':
        ratio, patches = .98, [{'center': where, 'area_ratio': .018}]
    if ratio < .97 or any(p['area_ratio'] > .01 for p in patches):
        warn('low_coverage', f'{100 - 100 * ratio:.0f}% of the source is not covered')
    opened = new_openings((co, corners, offsets), out, result['median_edge']) if result['boundary_edges'] else 0
    if opened:
        warn('new_openings', 'The result has openings that the source does not have')
    if not measure and abs(faces / target - 1) > .15:
        warn('count_off_target', f'{faces} faces instead of {target}')
    for extra in json.loads(os.environ.get('RETOPRO_FAKE_WARNINGS') or '[]'):
        warn(str(extra[0]), str(extra[1]))
    if plane is not None and not applied and not measure:
        options = {**options, 'symmetry-plane': None}       # nothing was cut, so no stroke is on "the other side"
    entries = [stroke_entry(r, edge, options) for r in strokes]
    missed = sum(e['status'] == 'not_followed' for e in entries)
    if missed:
        warn('strokes_not_followed', f'{missed} strokes were not followed')
    status = 'incomplete' if ratio < options['min-coverage'] else 'ok'
    report = {
        'schema': 1, 'tool': TOOL, 'version': VERSION, 'status': status, 'warnings': warnings,
        'seconds': round(time.monotonic() - began, 3), **named,
        'input': {'vertices': len(co), 'triangles': len(face_area), 'used_triangles': int((face_area > 0).sum()),
                  'welded_vertices': 0, 'removed_degenerate': int((face_area == 0).sum()), 'removed_duplicate': 0,
                  'reoriented': 0, 'nonmanifold_edges': source['nonmanifold_edges'], 'islands': source['islands'],
                  'islands_skipped': 0, 'boundary_loops': source['boundary_loops'], 'area': total,
                  'diagonal': diagonal},
        'output': {'vertices': len(out[0]), 'faces': faces, 'quads': quads, 'tris': faces - quads,
                   'quad_ratio': quads / faces, 'area': float(areas(*out).sum()), 'split_ngons': 0, **result,
                   'new_boundary_loops': opened},
        'fit': None if measure else {
            'target': target, 'achieved': faces, 'error': faces / target - 1,
            'within_tolerance': abs(faces / target - 1) <= options['fit-tolerance'],
            'solves': [{'working_triangles': 2 * target, 'scaling': 1.0, 'faces': faces}]},
        'coverage': {'ratio': ratio, 'threshold': options['min-coverage'], 'lost_islands': islands,
                     'lost_patches': patches},
        'symmetry': None if measure else {'requested': plane is not None, 'applied': applied,
                                          'asymmetry': 0.0 if plane is not None else None},
        'strokes': entries}
    write_file(options['output'], mesh_bytes(*out))
    write_file(options['report'], json.dumps(report, ensure_ascii=False, allow_nan=False).encode('utf-8'))
    if MODE == 'no_done':
        return 0
    emit('done', progress=1.0, message='Done', status=status)
    return 5 if status == 'incomplete' else 0


def main(argv):
    began = time.monotonic()
    named = {}
    if argv[:1] == ['--fake-core'] and len(argv) > 1:      # not an option of the real engines: see the top of the file
        named, argv = {'core': argv[1]}, argv[2:]
    if MODE == 'no_start':
        kill_self('SIGKILL')
    if argv == ['--version']:
        write_line(json.dumps({'tool': TOOL, 'version': VERSION, 'protocol': PROTOCOL, 'capabilities': CAPABILITIES,
                               **named}))
        return 0
    emit('start', protocol=PROTOCOL, tool=TOOL, version=VERSION, pid=os.getpid(), capabilities=CAPABILITIES, **named)
    try:
        if MODE not in MODES:
            raise Fail('usage', 2, f'Unknown RETOPRO_FAKE_MODE {MODE}'[:60])
        return run(parse(argv), began, named)
    except Fail as ex:
        failure = ex
    except Exception as ex:                    # contract: an exception is `internal`, exit 6
        import traceback
        traceback.print_exc()
        failure = Fail('internal', 6, f'{type(ex).__name__}: {ex}'[:60])
    emit('error', code=failure.code, exit=failure.exit, message=str(failure))
    return failure.exit


if __name__ == '__main__':
    code = main(sys.argv[1:])
    sys.stderr.flush()
    os._exit(code)                             # the pipe may be gone; no flush at interpreter exit
