# SPDX-License-Identifier: GPL-3.0-or-later
"""Stand-ins that start an engine or a core driver under the crash guard, for test suites that have no guard (macOS).

    python3 tests/stress/guarded.py --out DIR PROGRAM...

`run_corpus.py` and `hard_surface.py` guard the engine themselves. The engine suite does not, so a program that has
never been run (another architecture, another solver) may write crash reports into the user's Library. This writes one
script per program to DIR, with the program's name: it loads the guard and becomes the program (same process id, same
arguments). Name the scripts in RETOPRO_TEST_ENGINE and RETOPRO_TEST_DRIVER.

Before that it proves the guard on every program: the guard library has the program's architecture, and the program,
while it waits for its input, answers the harmless SIGUSR1 with exit code 128 + signal. Exit code 1 when one does not;
then no script is written for it. Needs only Python and the Xcode command line tools.
"""
import argparse
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))


def guard_source() -> str:
    """GUARD_SOURCE of run_corpus.py, read as text because that program needs Blender to be imported."""
    with open(os.path.join(HERE, 'run_corpus.py'), encoding='utf-8') as fh:
        text = fh.read()
    begin = text.index("GUARD_SOURCE = r'''") + len("GUARD_SOURCE = r'''")
    return text[begin:text.index("'''", begin)]


def architectures(path: str) -> set:
    return set(subprocess.run(['/usr/bin/lipo', '-archs', path], capture_output=True, text=True, check=True).stdout.split())


def proof(program: str, library: str) -> str:
    """'' when the guard is active in the program, else what happened instead."""
    driver = os.path.basename(program).startswith('core_driver')
    code = None
    with tempfile.TemporaryDirectory(prefix='retopro-guard-') as folder:
        fifo = os.path.join(folder, 'in')                          # opening it blocks until somebody writes
        os.mkfifo(fifo)
        out = os.path.join(folder, 'out')
        command = [program, fifo, '-', out] if driver else [program, '--input', fifo, '--output', out, '--report', out + '.r']
        for wait in (1, 5, 20):                                    # the first start under Rosetta translates the program
            child = subprocess.Popen(command, env=os.environ | {'DYLD_INSERT_LIBRARIES': library},
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(wait)
            if child.poll() is None:
                child.send_signal(signal.SIGUSR1)
            try:
                code = child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
                code = child.wait()
            if code == 128 + signal.SIGUSR1:
                return ''
    return f'exit {code} instead of {128 + signal.SIGUSR1}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True, help='folder for the scripts and the guard library')
    parser.add_argument('programs', nargs='+', metavar='PROGRAM')
    options = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('only macOS writes crash reports, and only there is a guard')
    out = os.path.abspath(options.out)
    os.makedirs(out, exist_ok=True)
    source, library = os.path.join(out, 'crash_guard.c'), os.path.join(out, 'crash_guard.dylib')
    with open(source, 'w') as fh:
        fh.write(guard_source())
    subprocess.run(['/usr/bin/clang', '-arch', 'arm64', '-arch', 'x86_64', '-O1', '-dynamiclib', '-o', library, source],
                   check=True)
    bad = 0
    for program in map(os.path.abspath, options.programs):
        script = os.path.join(out, os.path.basename(program))
        if script == program:
            parser.error('--out must not be the folder of the programs')
        if os.path.exists(script):
            os.remove(script)
        archs = architectures(program)
        problem = proof(program, library) if archs <= architectures(library) else 'the guard has another architecture'
        print(f"{'NO GUARD' if problem else 'guarded '} {program} ({' '.join(sorted(archs))}) {problem}", flush=True)
        if problem:
            bad += 1
            continue
        with open(script, 'w') as fh:
            fh.write('#!/bin/sh\n# Written by tests/stress/guarded.py\n'
                     f'DYLD_INSERT_LIBRARIES={shlex.quote(library)} exec {shlex.quote(program)} "$@"\n')
        os.chmod(script, 0o755)
    return int(bad > 0)


if __name__ == '__main__':
    sys.exit(main())
