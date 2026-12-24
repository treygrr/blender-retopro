# SPDX-License-Identifier: GPL-3.0-or-later
"""Join the results of several run_corpus.py runs into one Markdown report, with the change against an earlier run.

    python3 tests/stress/make_report.py --out REPORT.md --intro intro.md \
        --engine organic BASELINE.json RESULTS.json [RESULTS.json ...] --engine hard BASELINE.json RESULTS.json ...

Needs only the standard library. BASELINE.json is a results.json of the engine before the change, or `-`. Runs are matched
by mesh and run name, and only when both used the same settings."""
from __future__ import annotations

import argparse
import json

COLUMNS = ('Mesh', 'Run', 'Exit', 'Faces (ratio)', 'Coverage', 'Lost patches (largest)', 'Non-manifold', 'Non-quads',
           'Openings kept', 'Holes / open edges', 'Sharp', 'Strokes', 'Strokes not followed or partly', 'Symmetry', 's', 'MB',
           'Warnings', 'Failures and remarks', 'Against the judge')


def load(path: str) -> dict:
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def valid(r: dict):
    m = r.get('measured')
    return m if m and 'faces' in m else None


def exit_text(r: dict) -> str:
    return r['stopped'] or r['signal'] or f"{r['exit']}" + (f" {r['error']}" if r['error'] else '')


def symmetry(r: dict) -> str:
    if not r['settings']['symmetry'] or not r['report']:
        return '-'
    return 'yes' if (r['report'].get('symmetry') or {}).get('applied') else 'NO'


def counts(r: dict) -> list[int]:
    return [sum(s.get('status') == k for s in r['strokes']) for k in ('followed', 'partly', 'not_followed', 'ignored')]


def missed(r: dict) -> str:
    out = []
    for s in r['strokes']:
        if s.get('status') not in ('partly', 'not_followed'):
            continue
        value = next((format(s[k], f) for k, f in (('loop_coverage', '.2f'), ('flow_error_deg', '.0f'), ('size_achieved', '.2f'))
                      if s.get(k) is not None), '-')
        out.append(f"{s['id']}{'m' if s.get('mirrored') else ''} {s['type']} {'partly' if s['status'] == 'partly' else 'NOT'} "
                   f"{value} ({s.get('reason') or '-'})")
    return '; '.join(out)


def change(r: dict, old: dict | None) -> str:
    """What differs from the earlier run of the same mesh and settings, beyond noise."""
    if old is None:
        return ''
    new, was = valid(r), valid(old)
    if exit_text(r) != exit_text(old) or not (new and was):
        return f'exit {exit_text(old)} -> {exit_text(r)}' if exit_text(r) != exit_text(old) else ''
    out = []
    for name, key, room in (('holes', 'new_holes', 0), ('open edges', 'boundary_edges', 0), ('non-manifold', 'nonmanifold_edges', 0),
                            ('parts', 'islands', 0), ('coverage', 'coverage', .005)):
        a, b = was.get(key), new.get(key)
        if a is not None and b is not None and abs(a - b) > room:
            out.append(f'{name} {a:.3f} -> {b:.3f}' if room else f'{name} {a} -> {b}')
    a, b = was['faces'] - was['quads'], new['faces'] - new['quads']
    if abs(a - b) > max(10, .3 * a):
        out.append(f'non-quads {a} -> {b}')
    target = r['settings']['target']
    if (abs(was['faces'] / target - 1) > .15) != (abs(new['faces'] / target - 1) > .15):
        out.append(f"count {was['faces'] / target:.2f} -> {new['faces'] / target:.2f}")
    if symmetry(old) != symmetry(r):
        out.append(f'symmetry {symmetry(old)} -> {symmetry(r)}')
    (_, p0, n0, _), (_, p1, n1, _) = counts(old), counts(r)
    if (p0, n0) != (p1, n1):
        out.append(f'partly/not followed {p0}/{n0} -> {p1}/{n1}')
    if abs(r['seconds'] - old['seconds']) > max(1.0, .5 * old['seconds']):
        out.append(f"{old['seconds']} s -> {r['seconds']} s")
    for w in sorted(set(old['failures']) - set(r['failures'])):
        out.append(f'gone: {w}')
    return '; '.join(out) or 'same'


def row(r: dict, old: dict | None) -> list:
    m = valid(r)
    if m:
        patches, big, small = m['lost_patches'], m['openings_large'], m['openings_small']
        sharp = m.get('sharp_coverage')
        cells = [f"{m['faces']} ({m['faces'] / r['settings']['target']:.2f})", f"{m['coverage']:.3f}",
                 f"{len(patches)} ({patches[0]['area_ratio']:.1%})" if patches else '0', m['nonmanifold_edges'],
                 m['faces'] - m['quads'], f'{big[0]}/{big[1]} + {small[0]}/{small[1]}' if big[1] + small[1] else '-',
                 f"{'?' if m['new_holes'] is None else m['new_holes']} / {m['boundary_edges']}",
                 '-' if sharp is None else f'{sharp:.0%}']
    else:
        cells = ['-'] * 8
    skip = ('strokes not followed', 'symmetry not applied', 'new holes', 'non-manifold edges')      # have their own columns
    remarks = [x for x in r['remarks'] if not any(s in x for s in skip)]
    return [r['mesh'], r['variant'], exit_text(r), *cells, '/'.join(map(str, counts(r))) if r['strokes'] else '-', missed(r),
            symmetry(r), r['seconds'], r['peak_mb'], ', '.join(r['warnings']),
            '; '.join([f'**{x}**' for x in r['failures']] + remarks), change(r, old)]


def table(columns, rows) -> list[str]:
    return ['| ' + ' | '.join(columns) + ' |', '|' + '---|' * len(columns)] + [
        '| ' + ' | '.join(str(c).replace('|', '/') for c in r) + ' |' for r in rows]


def totals(name: str, runs: list) -> list:
    ok = [r for r in runs if valid(r)]
    sym = [r for r in ok if r['settings']['symmetry']]
    n = [sum(x) for x in zip(*(counts(r) for r in ok))] or [0] * 4
    closed = [r for r in ok if valid(r)['new_holes'] is not None]
    return [name, len(runs), sum(bool(r['signal']) for r in runs), sum(bool(r['stopped']) for r in runs),
            sum(r['exit'] in (1, 2, 3, 4, 6) for r in runs), sum(r['exit'] == 5 for r in runs),
            sum(bool(r['failures']) for r in runs), sum(valid(r)['nonmanifold_edges'] > 0 for r in ok),
            f"{sum(valid(r)['new_holes'] > 0 for r in closed)} of {len(closed)}",
            sum(abs(valid(r)['faces'] / r['settings']['target'] - 1) > .15 for r in ok),
            f"{sum(symmetry(r) == 'yes' for r in sym)} of {len(sym)}", '/'.join(map(str, n)),
            round(sum(r['seconds'] for r in runs)), max((r['seconds'] for r in runs), default='-'),
            max((r['peak_mb'] for r in runs), default='-')]


def quality(engines: dict) -> list[str]:
    """One line per mesh, on the engine that the Surface Type switch sends it to, over all targets with its own settings."""
    rows = []
    for name, files in engines.items():
        runs, notes = [], {}
        for data in files:
            if not data.get('preset'):
                runs += data['runs']
                notes.update({k: v['notes'] for k, v in data['meshes'].items()})
        for mesh, note in notes.items():
            if (note['preset'] == 'HARD_SURFACE') != name.startswith('hard'):
                continue
            mine = [r for r in runs if r['mesh'] == mesh and valid(r)]
            sym = [r for r in mine if r['settings']['symmetry']]
            n = [sum(x) for x in zip(*(counts(r) for r in mine))]
            off = [f"{r['variant']}: {valid(r)['faces'] / r['settings']['target']:.2f}" for r in mine
                   if abs(valid(r)['faces'] / r['settings']['target'] - 1) > .15]
            worst = min(mine, key=lambda r: valid(r)['coverage'])
            rows.append([mesh, name, len(mine), f"{valid(worst)['coverage']:.3f} ({worst['variant']})",
                         sum(r['exit'] == 5 for r in mine), ', '.join(off) or '-',
                         sum(bool(valid(r)['new_holes']) for r in mine) if not note['dirty'] else '?',
                         f"{sum(symmetry(r) == 'yes' for r in sym)} of {len(sym)}" if sym else '-', '/'.join(map(str, n)),
                         max(r['seconds'] for r in mine)])
    return table(('Mesh', 'Engine', 'Runs', 'Lowest coverage', 'Exit 5', 'Count off by 15%', 'Runs with new holes', 'Symmetry applied',
                  'Strokes followed/partly/not/ignored', 'Longest s'), rows)


TOTALS = ('Runs of', 'Runs', 'Crashes', 'Stopped by limit', 'No result', 'Exit 5', 'Contract failures', 'Non-manifold',
          'With new holes', 'Count off by 15%', 'Symmetry applied', 'Strokes followed/partly/not/ignored', 'Sum s', 'Longest s',
          'Peak MB')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True)
    parser.add_argument('--intro', help='Markdown text for the top of the report')
    parser.add_argument('--engine', nargs='+', action='append', metavar='NAME BASELINE RESULTS', required=True)
    options = parser.parse_args()
    summary, body, engines = [], [], {}
    for name, baseline, *files in options.engine:
        old = {} if baseline == '-' else {(r['mesh'], r['variant']): r for r in load(baseline)['runs']}
        if old:
            summary.append(totals(f'{name}, judge (before)', list(old.values())))
        body += ['', f'## Engine: {name}']
        for path in files:
            data = load(path)
            engines.setdefault(name, []).append(data)
            preset = data.get('preset')
            title = f"{', '.join(sorted({str(r['settings']['target']) for r in data['runs']}))} quads, " \
                    + (f'{preset} settings for every mesh' if preset else "each mesh's own settings")
            runs = data['runs']
            if old and not preset:
                both = [r for r in runs if (r['mesh'], r['variant']) in old]
                if both:
                    summary.append(totals(f"{name}, now, the judge's {len(both)} runs", both))
            summary.append(totals(f'{name}, {title}', runs))
            body += ['', f'### {name}: {title}', '',
                     f"`{data['engine']}`, sha256 `{data['sha256'][:16]}`, {data['started']}, load {data.get('load', 0):.0f} at the start, "
                     f"crash guard {'on' if data['crash_guard'] else 'OFF'}{'' if data['finished'] else ', NOT FINISHED'}", '']
            body += table(COLUMNS, [row(r, None if preset else old.get((r['mesh'], r['variant']))) for r in runs])
    text = ['# Stress run of both engines', '']
    if options.intro:
        with open(options.intro, encoding='utf-8') as fh:
            text += [fh.read().strip(), '']
    text += ['## Totals', '', *table(TOTALS, summary), '', '## Quality on the engine that the Surface Type switch picks', '',
             *quality(engines), *body]
    with open(options.out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(text) + '\n')


if __name__ == '__main__':
    main()
