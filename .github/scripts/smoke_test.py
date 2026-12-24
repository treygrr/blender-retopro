#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Do freshly built engines work at all on this system? A few minutes at most, and only the standard library.

    python3 .github/scripts/smoke_test.py FOLDER [--universal] [--arch x86_64]

FOLDER holds retopro-engine and retopro-engine-hard (with .exe on Windows), as tools/build-engine.sh leaves them. Both
are tested against docs/ENGINE_CONTRACT.md: what they are linked with, --version, a plain run, a run with guides and
symmetry, the same bytes twice, replaced output files, paths with spaces and letters outside ASCII, proper errors, and
an end when nobody reads stdout any more. These are the places where systems differ. How good the meshes are is the
business of tests/engine/. --arch x86_64 runs the Intel half of a universal engine on Apple Silicon (Rosetta).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT = 120                                  # per run; each takes a second or two
ENGINES = {'organic': 'retopro-engine', 'hard': 'retopro-engine-hard'}
CAPABILITIES = ['flow', 'loop', 'density', 'keep_openings', 'symmetry', 'fit']
GLIBC = (2, 28)                                # the oldest one that Blender 5.3 supports
SIGPIPE = 13
# Everything else that an engine is linked with would have to be installed by the user.
ALLOWED = {
    'macos': r'/usr/lib/lib(System\.B|c\+\+\.1)\.dylib|/System/Library/Frameworks/Accelerate\.framework/.*',
    'linux-x64': r'lib(c|m|dl|rt|pthread)\.so\.\d+|ld-linux-x86-64\.so\.2',
    'windows-x64': r'(?i)(kernel32|shell32|user32|advapi32)\.dll'}


def check(condition: object, text: str) -> None:
    if not condition:
        raise AssertionError(text)


# -- files (contract sections 4 and 5) -------------------------------------------------------------------------------

def sphere(n: int = 24) -> tuple[list, list]:
    """A cube of n x n squares per side, blown up to the unit sphere: vertices and triangles, welded."""
    index: dict = {}
    triangles = []
    for axis in range(3):
        for side in (0, n):
            for i in range(n):
                for j in range(n):
                    corners = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0, 0, 0]
                        p[axis], p[(axis + 1) % 3], p[(axis + 2) % 3] = side, i + di, j + dj
                        corners.append(index.setdefault(tuple(p), len(index)))
                    if not side:
                        corners.reverse()
                    triangles += [(corners[0], corners[1], corners[2]), (corners[0], corners[2], corners[3])]
    vertices = []
    for p in index:
        q = [2 * c / n - 1 for c in p]
        length = math.sqrt(sum(c * c for c in q))
        vertices.append([c / length for c in q])
    return vertices, triangles


def mesh_file(vertices: list, faces: list) -> bytes:
    corners = [i for face in faces for i in face]
    offsets = [0]
    for face in faces:
        offsets.append(offsets[-1] + len(face))
    return (struct.pack('<4sIIIQQQ24x', b'RPMF', 1, 0, 64, len(vertices), len(faces), len(corners))
            + struct.pack(f'<{3 * len(vertices)}f', *(c for v in vertices for c in v))
            + struct.pack(f'<{len(offsets)}I', *offsets) + struct.pack(f'<{len(corners)}I', *corners))


def guides_file() -> bytes:
    """A closed Loop around the sphere at z = 0.3 and a Flow stroke over its top, both on the surface."""
    r = math.sqrt(1 - .3 ** 2)
    ring = [(r * math.cos(t), r * math.sin(t), .3) for t in (2 * math.pi * i / 200 for i in range(200))]
    arc = [(.2, math.sqrt(1 - .04) * math.sin(t), math.sqrt(1 - .04) * math.cos(t))
           for t in (-.8 + 1.6 * i / 79 for i in range(80))]
    points = ring + arc                        # on the unit sphere a point is its own normal
    data = struct.pack('<4s7I', b'RPGF', 1, 0, 32, 2, len(points), 48, 0)
    data += struct.pack('<IIIfffII16x', 1, 1, 1 | 2, 1., 5., 1., 0, len(ring))
    data += struct.pack('<IIIfffII16x', 2, 0, 2, 1., 5., 1., len(ring), len(arc))
    return data + 2 * struct.pack(f'<{3 * len(points)}f', *(c for p in points for c in p))


def check_mesh(path: Path, target: int) -> int:
    """Raise unless the file obeys contract section 4 and has roughly `target` faces. Returns their number."""
    data = path.read_bytes()
    magic, version, _, start, nv, nf, nc = struct.unpack_from('<4sIIIQQQ', data)
    check((magic, version, start) == (b'RPMF', 1, 64), 'bad header of the result')
    check(len(data) == 64 + 12 * nv + 4 * (nf + 1) + 4 * nc, 'bad size of the result')
    check(all(map(math.isfinite, struct.unpack_from(f'<{3 * nv}f', data, 64))), 'a coordinate is not finite')
    offsets = struct.unpack_from(f'<{nf + 1}I', data, 64 + 12 * nv)
    corners = struct.unpack_from(f'<{nc}I', data, 64 + 12 * nv + 4 * (nf + 1))
    check(offsets[0] == 0 and offsets[-1] == nc, 'the offsets do not span the corners')
    check(all(b - a in (3, 4) for a, b in zip(offsets, offsets[1:])), 'a face has neither 3 nor 4 corners')
    check(max(corners) < nv, 'a vertex index is out of range')
    check(.5 * target < nf < 1.5 * target, f'{nf} faces instead of {target}')
    return nf


# -- the engine ------------------------------------------------------------------------------------------------------

class Engine:
    def __init__(self, path: Path, folder: Path, prefix: list):
        self.path, self.folder, self.command = path, folder, [*prefix, str(path)]

    def run(self, *args: str) -> tuple[int, list, bytes]:
        """(exit code, events, stdout). An engine that does not end in time is killed."""
        done = subprocess.run([*self.command, *map(str, args)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=TIMEOUT)
        self.stderr = done.stderr.decode('utf-8', 'replace')[-600:]
        events = [json.loads(line) for line in done.stdout.decode('utf-8').splitlines() if line.startswith('{')]
        return done.returncode, events, done.stdout

    def job(self, folder: Path, *options: str) -> tuple[int, list, bytes]:
        return self.run('--input', folder / 'in.rpmesh', '--output', folder / 'out.rpmesh',
                        '--report', folder / 'report.json', *options)


def new_job(engine: Engine, name: str) -> Path:
    folder = engine.folder / name
    folder.mkdir()
    (folder / 'in.rpmesh').write_bytes(mesh_file(*sphere()))
    return folder


def finished(engine: Engine, folder: Path, code: int, events: list, target: int) -> dict:
    """What holds for every good run (contract sections 2, 6.2 and 7). Returns the report."""
    check(code == 0, f'exit {code}, events end with {events[-2:]}, stderr with {engine.stderr!r}')
    check(events[0]['event'] == 'start' and events[-1]['event'] == 'done', 'no start or no done event')
    left = sorted(p.name for p in folder.iterdir() if p.name != 'guides.rpguides')
    check(left == ['in.rpmesh', 'out.rpmesh', 'report.json'], f'the job folder holds {left}')
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    faces = check_mesh(folder / 'out.rpmesh', target)
    check(report['output']['faces'] == faces, 'the report has another number of faces than the file')
    check(report['coverage']['ratio'] > .9, f"coverage is {report['coverage']['ratio']}")
    return report


def test_version(engine: Engine, core: str) -> None:
    code, _, out = engine.run('--version')
    check(code == 0 and out.endswith(b'}\n') and out.count(b'\n') == 1, f'exit {code}, answer {out!r}')
    check(b'\r' not in out, 'stdout is in text mode')
    answer = json.loads(out)
    check(answer['tool'] == 'retopro-engine' and answer['protocol'] == 1, f'wrong answer {answer}')
    check(answer['core'] == core, f"the core is {answer['core']!r}, not {core!r}")
    check(answer['capabilities'] == CAPABILITIES, f"capabilities {answer['capabilities']}")


def test_plain_run(engine: Engine, core: str) -> None:
    """In a folder whose name is hard to handle, over results that are already there, and twice."""
    folder = new_job(engine, 'pl\u00e4in \u65e5\u672c run')
    results = []
    for _ in range(2):
        for name in ('out.rpmesh', 'report.json'):
            if not results:
                (folder / name).write_bytes(b'old')
        code, events, out = engine.job(folder, '--target-quads', 1000)
        check(b'\r' not in out, 'stdout is in text mode')
        report = finished(engine, folder, code, events, 1000)
        check(report['core'] == core, f"the report names the core {report['core']!r}")
        results.append((folder / 'out.rpmesh').read_bytes())
    check(results[0] == results[1], 'two runs gave different meshes')


def test_guides_and_symmetry(engine: Engine, core: str) -> None:
    folder = new_job(engine, 'guides')
    (folder / 'guides.rpguides').write_bytes(guides_file())
    code, events, _ = engine.job(folder, '--target-quads', 2000, '--guides', folder / 'guides.rpguides')
    report = finished(engine, folder, code, events, 2000)
    check([s['id'] for s in report['strokes']] == [1, 2], 'not one entry per stroke')
    check(all(s['status'] == 'followed' for s in report['strokes']),
          f"strokes: {[(s['type'], s['status'], s['flow_error_deg'], s['loop_coverage']) for s in report['strokes']]}")
    folder = new_job(engine, 'symmetry')
    code, events, _ = engine.job(folder, '--target-quads', 1000, '--symmetry-plane', '1,0,0,0')
    report = finished(engine, folder, code, events, 1000)
    check(report['symmetry']['applied'] is True, f"symmetry {report['symmetry']}, warnings {report['warnings']}")


def test_errors(engine: Engine, core: str) -> None:
    folder = new_job(engine, 'errors')
    code, events, _ = engine.job(folder, '--no-such-option', 1)
    check(code == 2 and events[0]['event'] == 'start' and events[-1]['event'] == 'error', f'usage error: exit {code}')
    code, events, _ = engine.run('--input', folder / 'nothing', '--output', folder / 'o', '--report', folder / 'r')
    check(code == 4 and events[-1]['event'] == 'error', f'missing input file: exit {code}')
    (folder / 'in.rpmesh').write_bytes(mesh_file(*sphere())[:-4])
    code, events, _ = engine.job(folder)
    check(code == 3 and events[-1]['code'] == 'bad_mesh', f'short mesh file: exit {code}, {events[-1]}')
    check([p.name for p in folder.iterdir()] == ['in.rpmesh'], 'a failed run left files behind')


def test_nobody_listens(engine: Engine, core: str) -> None:
    """The only thing that ends an engine on Windows when Blender dies (contract section 9)."""
    folder = new_job(engine, 'listen')
    child = subprocess.Popen([*engine.command, '--input', str(folder / 'in.rpmesh'), '--output',
                              str(folder / 'out.rpmesh'), '--report', str(folder / 'report.json'), '--target-quads',
                              '20000'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        check(json.loads(child.stdout.readline())['event'] == 'start', 'no start event')
        child.stdout.close()
        code = child.wait(TIMEOUT)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    check(code in (4, -SIGPIPE), f'exit {code} after stdout was closed')
    check(not (folder / 'out.rpmesh').exists() and not (folder / 'report.json').exists(), 'it wrote a result')


# -- the file --------------------------------------------------------------------------------------------------------

def tool(*command: str) -> str:
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, encoding='utf-8', errors='replace').stdout


def test_linked_libraries(engine: Engine, core: str) -> None:
    system, path = engine.system, str(engine.path)
    if system == 'macos':
        text = tool('otool', '-arch', 'all', '-L', path)
        found = re.findall(r'^\s+(\S+) \(compatibility', text, re.M)
        archs = tool('lipo', '-archs', path).split()
        print(f'    architectures: {" ".join(archs)}')
        if engine.universal:
            check(sorted(archs) == ['arm64', 'x86_64'], f'not a universal engine: {archs}')
        oldest = set(re.findall(r'^\s+minos (\S+)', tool('otool', '-arch', 'all', '-l', path), re.M))
        check(oldest == {'11.0'}, f'needs macOS {oldest}')
    elif system == 'linux-x64':
        found = re.findall(r'\(NEEDED\).*\[(.+?)\]', tool('readelf', '-dW', path))
        versions = {tuple(map(int, v.split('.'))) for v in
                    re.findall(r'GLIBC_(\d+(?:\.\d+)+)', tool('readelf', '--dyn-syms', '-W', path))}
        print(f'    needs glibc {".".join(map(str, max(versions)))}')
        check(max(versions)[:2] <= GLIBC, f'needs glibc {max(versions)}, newer than {GLIBC}')
    else:
        if not shutil.which('dumpbin'):
            print('    skipped: dumpbin is not on PATH (it needs the Visual C++ environment)')
            return
        found = re.findall(r'^\s+(\S+\.dll)\s*$', tool('dumpbin', '/nologo', '/dependents', path), re.M | re.I)
    check(found, 'no linked libraries found')
    print(f'    linked with: {", ".join(sorted(set(found)))}')
    extra = [name for name in found if not re.fullmatch(ALLOWED[system], name)]
    check(not extra, f'needs libraries that users may not have: {extra}')


TESTS = (test_linked_libraries, test_version, test_plain_run, test_guides_and_symmetry, test_errors,
         test_nobody_listens)


def main() -> int:
    sys.stdout.reconfigure(errors='backslashreplace')      # a Windows console may not know every letter
    here = {'Darwin': 'macos', 'Windows': 'windows-x64'}.get(platform.system(), 'linux-x64')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', type=Path, help='where the two engines are')
    parser.add_argument('--arch', choices=('arm64', 'x86_64'), help='macOS: run this half of a universal engine')
    parser.add_argument('--universal', action='store_true', help='macOS: fail unless both architectures are there')
    args = parser.parse_args()
    failed = 0
    with tempfile.TemporaryDirectory(prefix='retopro smoke ') as temporary:
        for core, name in ENGINES.items():
            path = (args.folder / (name + ('.exe' if here == 'windows-x64' else ''))).resolve()
            print(f'{core} core: {path}', flush=True)
            if not path.is_file():
                print('  FAILED: there is no such file')
                failed += 1
                continue
            if os.name == 'posix' and not os.access(path, os.X_OK):
                path.chmod(0o755)              # artifacts of GitHub Actions lose this bit
            folder = Path(temporary) / core
            folder.mkdir()
            engine = Engine(path, folder, ['arch', '-' + args.arch] if args.arch else [])
            engine.system, engine.universal = here, args.universal
            for test in TESTS:
                try:
                    test(engine, core)
                except (AssertionError, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as ex:
                    failed += 1
                    print(f'  FAILED {test.__name__}: {type(ex).__name__}: {ex}', flush=True)
                else:
                    print(f'  ok     {test.__name__}', flush=True)
    print(f'{failed} failed' if failed else 'Both engines passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
