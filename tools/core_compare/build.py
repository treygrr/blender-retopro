"""Blind comparison of the two guides cores: runs both engines on the same models and writes one HTML page.

    tools/blender-isolated.sh --python-exit-code 1 --python tools/core_compare/build.py -- [--only a,b] [--force]

It needs Blender because the stress corpus draws its strokes by ray casts. Every engine run has a time limit and the
stress runner's crash guard, so a crash of an engine writes no macOS crash report. The page is
engine/build/compare/compare.html; the work files are beside it. Start it in the background and poll its log.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import traceback
import types
import zlib

import numpy as np

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.dont_write_bytecode = True
for folder in (os.path.join(ROOT, 'tests'), os.path.join(ROOT, 'tests', 'stress')):
    if folder not in sys.path:
        sys.path.insert(0, folder)
import assets  # noqa: E402
import corpus  # noqa: E402
import run_corpus  # noqa: E402

exchange = assets.core_module('exchange')

OUT = os.path.join(ROOT, 'engine', 'build', 'compare')
ENGINES = {'E1': os.path.join(ROOT, 'engine', 'build', 'check', 'E1', 'retopro-engine'),
           'E1b': os.path.join(ROOT, 'engine', 'build', 'check', 'E1b', 'retopro-engine')}
NAMES = {'E1': 'E1 is the first implementation of the guides core (engine/variants/E1).',
         'E1b': 'E1b is the second, independent implementation (engine/variants/E1b).'}
PRESETS = {'CUSTOM': (.5, 0.0, 80.0), 'ORGANIC': (.7, .2, 90.0), 'HARD_SURFACE': (.2, 0.0, 60.0)}   # as the addon sends
PRESET_LABEL = {'CUSTOM': 'default', 'ORGANIC': 'Organic', 'HARD_SURFACE': 'Hard Surface'}
GUIDE_KINDS = ('FLOW', 'LOOP', 'DENSITY')
GUIDE_STRENGTH = 0.8
R = 5.0                                         # stroke radius in edges, as the addon sends for Flow and Loop
MIRROR = (1.0, 0.0, 0.0, 0.0)
FRONT, SIDE, TOP = (.38, -.88, .22), (.88, -.4, .25), (.35, -.55, .76)
TIME_LIMIT, MEMORY_LIMIT = 120.0, 24.0          # seconds and GB per engine run


def asset(name, strokes=None, **options):
    def make():
        co, tris = getattr(assets, name)(**options)
        return co, tris, strokes() if strokes else [], {}
    return make


def stress(name, size, guided=True):
    def make():
        co, tris, strokes, notes = corpus.make(name, size)
        return co, tris, strokes if guided else [], notes
    return make


SCENES = [
    dict(id='blob_plain', title='Smooth organic shape, no markers', make=asset('blob'), target=2000, view=FRONT,
         about='A lumpy closed shape. Nothing is drawn on it: this is what each core does on its own.',
         look='even quad sizes, edges that follow the bumps, and few places where 3 or 5 edges meet.'),
    dict(id='blob_loops', title='Three rings on the same shape (Exact edge loop)', target=2000, view=FRONT,
         make=asset('blob', lambda: assets.blob_strokes('LOOP', radius_in_edges=R)),
         about='Rings drawn around two "eyes" and a "mouth", as you would around eyelids and lips.',
         look='an unbroken edge loop under each orange ring, and clean quads between the rings.'),
    dict(id='sphere_flow', title='One S-curve on a sphere (Flow direction)', target=1500, view=SIDE,
         make=asset('sphere', lambda: assets.sphere_strokes('FLOW', radius_in_edges=R)),
         about='A single flow stroke. A sphere has no shape of its own to steer the edges, so the stroke decides.',
         look='edges that run along the blue line, and how gracefully the rest of the sphere adapts.'),
    dict(id='capsule_helix', title='A spiral on a capsule (Flow direction)', target=1500, view=SIDE,
         make=asset('capsule', lambda: assets.capsule_strokes('FLOW', radius_in_edges=R)),
         about='A 45 degree spiral, against the direction the edges would naturally take on a tube.',
         look='edges that turn with the blue line near it, without ugly knots where they turn back.'),
    dict(id='capsule_ring', title='A tilted ring on a capsule (Exact edge loop)', target=1500, view=SIDE,
         make=asset('capsule', lambda: assets.capsule_strokes('LOOP', radius_in_edges=R)),
         about='A ring that is not quite square to the tube, as a hand-drawn loop around an arm would be.',
         look='one closed edge loop exactly under the orange ring.'),
    dict(id='two_spheres_density', title='Density paint on the small ball', target=2000, view=SIDE,
         make=asset('two_spheres', lambda: assets.two_spheres_strokes('DENSITY')),
         about='Two separate balls. The small one is painted for more detail (quads half the size).',
         look='clearly smaller quads on the small ball only, and still tidy quads on both.'),
    dict(id='cube_plain', title='Cube, Hard Surface preset, no markers', make=asset('cube'), target=600,
         preset='HARD_SURFACE', view=SIDE,
         about='The simplest hard-surface case.',
         look='edges exactly on the 12 sharp edges, flat faces, straight rows, no triangles.'),
    dict(id='cube_band', title='Cube with a band drawn round it (Exact edge loop)', target=1000, preset='HARD_SURFACE',
         view=SIDE, make=asset('cube', lambda: assets.cube_strokes('LOOP', radius_in_edges=R)),
         about='A loop round the four sides, a little above the middle.',
         look='a straight edge loop under the orange band that turns the four corners cleanly.'),
    dict(id='thin_plate', title='Thin plate, no markers', make=asset('thin_plate'), target=2000, view=TOP,
         about='A plate 2% as thick as it is wide: the two sides are closer together than one quad. Ears, cloth and '
               'fins behave like this.',
         look='red lines are holes or tears. Both sides should stay closed and the rim should be clean.'),
    dict(id='bowl_ring', title='Open bowl with a ring (Exact edge loop, Keep Openings on)', target=1500,
         view=(.8, -.4, .46), open_input=True, make=asset('bowl', lambda: assets.bowl_strokes('LOOP', radius_in_edges=R)),
         about='A single sheet with an open rim, like a sleeve or an eye socket that is meant to stay open.',
         look='a clean rim (the red line at the rim is right: it is the opening), and a loop under the orange ring.'),
    dict(id='eye_in_head', title='Eyelid ring with a separate eyeball inside', target=3000, view=FRONT,
         make=asset('eye_in_head', lambda: assets.eye_in_head_strokes('LOOP', radius_in_edges=R)),
         about='The ring is drawn on the lid. The eyeball right behind it is a separate part.',
         look='an edge loop round the lid, and an eyeball that is still there and still a clean ball.'),
    dict(id='sculpt_guided', title='Sculpted head shape with markers (rings, flow line, density)', target=5000,
         preset='ORGANIC', view=FRONT, make=asset('sculpt', lambda: assets.sculpt_strokes(radius_in_edges=R), n_tris=120000),
         about='A sculpt with fine surface detail and what an artist would draw: rings round eyes and mouth, a flow '
               'line down the side, density paint across the mouth.',
         look='loops round the rings, edges along the flow line, smaller quads at the mouth, calm quads elsewhere.'),
    dict(id='head_symmetry', title='Head with all marker types, Symmetry on', make=stress('head', 120000), target=5000,
         preset='ORGANIC', symmetry=True, view=FRONT,
         about='A head with eye sockets, an open mouth and thin ears. Rings on lids, mouth and neck, flow lines on jaw, '
               'temple and forehead, density paint at one eye and the mouth.',
         look='face loops as you would model them by hand, a clean centre line, ears that are whole.'),
    dict(id='head_plain', title='The same head, no markers, low count', make=stress('head', 120000, guided=False),
         target=2000, preset='ORGANIC', view=FRONT,
         about='What each core does on a real head shape without any help, at a low quad count.',
         look='whether eyes, mouth and ears still read, and whether the quads are usable.'),
    dict(id='figure', title='Standing figure with thin limbs and fingers, Symmetry on', make=stress('figure', 150000),
         target=5000, preset='ORGANIC', symmetry=True, view=FRONT,
         about='Long thin limbs and separate fingers that are only about two quads round at this count.',
         look='whole fingers and limbs (zoom in on the hands), loops round the limbs, no red tears.'),
    dict(id='bracket', title='Machined bracket, Hard Surface preset', make=stress('bracket', 120000), target=3000,
         preset='HARD_SURFACE', view=(.55, -.7, .45),
         about='Flat panels, sharp creases, small bevels, through holes, a counterbore and a boss.',
         look='edges on the creases, round holes that stay round, flat panels without wobble.'),
    dict(id='mug', title='Thin-walled mug with a handle', make=stress('mug', 120000), target=3000, view=(.5, -.6, .62),
         about='The wall is thinner than a quad and the handle makes a hole through the shape.',
         look='a closed wall on both sides, a whole handle, a clean rim.'),
    dict(id='shirt', title='Open garment (one sheet with neck, sleeves, hem and button holes)', open_input=True,
         make=stress('shirt', 120000), target=3000, view=FRONT,
         about='Cloth as a single open sheet. The four big openings should stay open; the button holes are smaller than '
               'a quad.',
         look='clean open rims at neck, sleeves and hem (red there is right), and no other tears.'),
    dict(id='cape', title='Hanging cloth with folds, very thin', make=stress('cape', 120000), target=3000, view=FRONT,
         about='A closed shell only a quarter of a quad thick, with folds.',
         look='edges that run along the folds, and no red tears between the front and the back side.'),
]


# ------------------------------------------------------------------------------------------------ inputs

def prepare(scene: dict, folder: str, force: bool) -> dict:
    """Write in.rpmesh, guides.rpguides and scene.json. Returns the content of scene.json."""
    info_file = os.path.join(folder, 'scene.json')
    if os.path.exists(info_file) and not force:
        with open(info_file) as fh:
            return json.load(fh)
    os.makedirs(folder, exist_ok=True)
    begin = time.perf_counter()
    co, tris, strokes, notes = scene['make']()
    co = np.ascontiguousarray(co, np.float32)
    tris = np.ascontiguousarray(tris, np.int32).reshape(-1, 3)
    strokes = [s for s in strokes if s.kind in GUIDE_KINDS]
    exchange.write_mesh(os.path.join(folder, 'in.rpmesh'), co, tris.ravel(), np.arange(0, tris.size + 1, 3))
    preset = scene.get('preset') or 'CUSTOM'
    plane = (notes.get('symmetry') or MIRROR) if scene.get('symmetry') else None
    sent = list(strokes)
    if plane and strokes:
        spacing = .4 * exchange.nominal_edge(exchange.surface_area(co, tris), scene['target'])
        sent += run_corpus.mirrored_strokes(strokes, plane, spacing)
    if sent:
        exchange.write_guides(os.path.join(folder, 'guides.rpguides'), sent)
    shown = []
    for s in strokes:
        p = np.asarray(s.points, float)
        if len(p) > 240:
            p = p[np.linspace(0, len(p) - 1, 240).round().astype(int)]
        shown.append({'kind': s.kind, 'closed': bool(s.closed), 'points': np.round(p, 5).tolist()})
    info = {'id': scene['id'], 'title': scene['title'], 'about': scene['about'], 'look': scene['look'],
            'target': scene['target'], 'preset': preset, 'symmetry': bool(plane), 'plane': plane,
            'open_input': bool(scene.get('open_input')), 'view': list(scene['view']), 'guided': bool(sent),
            'triangles': int(len(tris)), 'strokes': shown, 'build_seconds': round(time.perf_counter() - begin, 1)}
    with open(info_file, 'w') as fh:
        json.dump(info, fh)
    return info


# ------------------------------------------------------------------------------------------------ engine runs

def run(engine, name: str, info: dict, folder: str, force: bool) -> dict:
    out = os.path.join(folder, name)
    record = os.path.join(out, 'run.json')
    if os.path.exists(record) and not force:
        with open(record) as fh:
            return json.load(fh)
    os.makedirs(out, exist_ok=True)
    files = {k: os.path.join(out, k) for k in ('out.rpmesh', 'report.json', 'log.txt')}
    for k in ('out.rpmesh', 'report.json'):
        if os.path.exists(files[k]):
            os.remove(files[k])
    adaptivity, anisotropy, sharp = PRESETS[info['preset']]
    arguments = ['--input', os.path.join(folder, 'in.rpmesh'), '--output', files['out.rpmesh'], '--report',
                 files['report.json'], '--target-quads', str(info['target']), '--adaptivity', str(adaptivity),
                 '--anisotropy', str(anisotropy), '--sharp-angle', str(sharp), '--keep-openings', '1']
    if info['guided']:
        arguments += ['--guides', os.path.join(folder, 'guides.rpguides'), '--guide-strength', str(GUIDE_STRENGTH)]
    if info['plane']:
        arguments += ['--symmetry-plane', ','.join(repr(float(x)) for x in info['plane'])]
    done = engine.run(arguments, files['log.txt'])
    events = done.pop('events')
    errors = [e for e in events if e.get('event') == 'error']
    result = {**done, 'error': errors[-1].get('message') if errors else None, 'has_mesh': False,
              'last': next((e.get('message') for e in reversed(events) if e.get('event') == 'progress'), None)}
    report = None
    if os.path.exists(files['report.json']):
        try:
            with open(files['report.json']) as fh:
                report = json.load(fh)
        except ValueError:
            pass
    if report:
        result['status'] = report.get('status')
        result['output'] = report.get('output')
        result['coverage'] = (report.get('coverage') or {}).get('ratio')
        drawn = [s for s in report.get('strokes') or [] if not s.get('mirrored')]
        result['markers'] = {k: sum(s.get('status') == k for s in drawn)
                             for k in ('followed', 'partly', 'not_followed', 'ignored')} if drawn else None
    if os.path.exists(files['out.rpmesh']) and not done['stopped']:
        try:
            co, corners, offsets = exchange.read_mesh(files['out.rpmesh'])
            result['has_mesh'] = len(offsets) > 1 and len(co) > 0 and int(corners.max(initial=0)) < len(co)
        except Exception as error:                              # noqa: BLE001  a damaged file is a result too
            result['error'] = result['error'] or f'unreadable result: {error}'
    with open(record, 'w') as fh:
        json.dump(result, fh)
    return result


def practically_same(folder: str) -> bool:
    """Both results have the same counts and no vertex of one is farther than 2.5% of the diagonal from the other."""
    (va, ca, oa), (vb, cb, ob) = (exchange.read_mesh(os.path.join(folder, name, 'out.rpmesh')) for name in ENGINES)
    if len(va) != len(vb) or len(oa) != len(ob) or len(ca) != len(cb):
        return False
    limit = .025 * float(np.linalg.norm(np.ptp(va, axis=0)))
    for p, q in ((va, vb), (vb, va)):
        for i in range(0, len(p), 400):
            near = np.linalg.norm(p[i:i + 400, None].astype(float) - q[None].astype(float), axis=2).min(1)
            if near.max() > limit:
                return False
    return True


def why(result: dict) -> str:
    if result['stopped'] == 'timeout':
        return f"No result: stopped after {TIME_LIMIT:.0f} seconds (last step: {result.get('last') or 'unknown'})"
    if result['stopped'] == 'memory':
        return f'No result: stopped above {MEMORY_LIMIT:.0f} GB of memory'
    if result['signal']:
        return 'No result: the engine crashed'
    return 'No result: ' + (result.get('error') or f"the engine ended with code {result['exit']}")


# ------------------------------------------------------------------------------------------------ the page

def packed(array, kind: str) -> str:
    return base64.b64encode(zlib.compress(np.ascontiguousarray(array, kind).tobytes(), 9)).decode()


def page_scene(info: dict, folder: str, order: list[str], results: dict) -> dict:
    co, corners, _ = exchange.read_mesh(os.path.join(folder, 'in.rpmesh'))
    lo, hi = co.min(0).astype(float), co.max(0).astype(float)
    quant = np.round((co - lo) / np.maximum(hi - lo, 1e-30) * 65535)
    scene = {k: info[k] for k in ('id', 'title', 'about', 'look', 'target', 'symmetry', 'open_input', 'view', 'strokes')}
    scene['preset'] = PRESET_LABEL[info['preset']]
    scene['before'] = {'v': packed(quant, '<u2'), 'i': packed(corners, '<u4'), 'lo': lo.tolist(), 'hi': hi.tolist()}
    scene['results'] = []
    for name in order:
        r = results[name]
        if not r['has_mesh']:
            scene['results'].append({'ok': False, 'why': why(r), 'seconds': r['seconds']})
            continue
        v, c, o = exchange.read_mesh(os.path.join(folder, name, 'out.rpmesh'))
        cover = r.get('coverage')
        scene['results'].append({
            'ok': True, 'v': packed(v, '<f4'), 'c': packed(c, '<u4'), 'o': packed(o, '<u4'), 'seconds': r['seconds'],
            'markers': r.get('markers'),
            'lost': f'covers only {cover:.0%} of the surface' if cover is not None and cover < .98 else ''})
    return scene


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', type=lambda s: s.split(','), help='scene ids')
    parser.add_argument('--force', action='store_true', help='build the inputs and run the engines again')
    parser.add_argument('--reshuffle', action='store_true', help='draw new sides for Result 1 and Result 2')
    options = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    work = os.path.join(OUT, 'work')
    os.makedirs(work, exist_ok=True)
    limits = types.SimpleNamespace(timeout=TIME_LIMIT, memory_limit=MEMORY_LIMIT)
    engines = {}
    for name, path in ENGINES.items():
        home = os.path.join(work, '_engine_' + name)
        os.makedirs(home, exist_ok=True)
        engines[name] = run_corpus.Engine(path, home, limits)
        print(f'engine {name}: {engines[name].sha256[:12]} guard {"on" if engines[name].guard else "OFF"}', flush=True)
        if not engines[name].guard:
            print('No crash guard: not running, a crash would write a crash report', flush=True)
            return 1
    key_file = os.path.join(work, 'key.json')
    key = {}
    if os.path.exists(key_file) and not options.reshuffle:
        with open(key_file) as fh:
            key = json.load(fh)
    scenes, summary, same = [], [], []
    for scene in SCENES:
        if options.only and scene['id'] not in options.only:
            continue
        folder = os.path.join(work, scene['id'])
        try:
            info = prepare(scene, folder, options.force)
        except Exception:                                       # noqa: BLE001  one model less, not no page
            print(f"{scene['id']}: could not build the model\n{traceback.format_exc()}", flush=True)
            continue
        print(f"{scene['id']}: {info['triangles']} triangles, {len(info['strokes'])} markers "
              f"({info['build_seconds']} s)", flush=True)
        results = {}
        for name, engine in engines.items():
            r = results[name] = run(engine, name, info, folder, options.force)
            o = r.get('output') or {}
            line = (f"  {name}: exit {r['exit']} stopped {r['stopped']} signal {r['signal']} {r['seconds']} s, "
                    f"status {r.get('status')}, faces {o.get('faces')} of {info['target']}, tris {o.get('tris')}, "
                    f"boundary edges {o.get('boundary_edges')}, non-manifold {o.get('nonmanifold_edges')}, "
                    f"coverage {r.get('coverage')}, markers {r.get('markers')}, error {r.get('error')}")
            print(line, flush=True)
            summary.append(f"{scene['id']}{line}")
        if all(r['has_mesh'] for r in results.values()) and practically_same(folder):
            print('  practically the same mesh from both: left out of the page', flush=True)
            same.append(scene['title'])
            continue
        if scene['id'] not in key:
            key[scene['id']] = secrets.choice(sorted(ENGINES))
        first = key[scene['id']]
        order = [first, next(n for n in ENGINES if n != first)]
        scenes.append(page_scene(info, folder, order, results))
    with open(key_file, 'w') as fh:
        json.dump(key, fh)
    with open(os.path.join(OUT, 'summary.txt'), 'w') as fh:
        fh.write('\n'.join(summary) + '\n')
    shown = {s['id']: key[s['id']] for s in scenes}
    data = {'scenes': scenes, 'engines': sorted(ENGINES), 'names': NAMES, 'same': same,
            'key': base64.b64encode(json.dumps(shown).encode()).decode()}
    data['stamp'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]
    with open(os.path.join(HERE, 'viewer.html')) as fh:
        template = fh.read()
    if template.count('/*DATA*/') != 1:
        print('viewer.html has no single /*DATA*/ mark', flush=True)
        return 1
    page = template.replace('/*DATA*/', json.dumps(data, separators=(',', ':')).replace('</', '<\\/'))
    target = os.path.join(OUT, 'compare.html')
    with open(target, 'w') as fh:
        fh.write(page)
    print(f'DONE: {len(scenes)} models, {os.path.getsize(target) / 1e6:.1f} MB: {target}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
