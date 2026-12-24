# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs with the addon as a user has it: installed from the zip (ARCHITECTURE section 12.5, "the installed zip").

Not a test module. test_installed_zip.py runs it in a second Blender whose profile holds only the installed extension:

    tools/blender-isolated.sh --python tests/e2e/installed_run.py -- organic | hard | workers  OUT.json

- `organic` is step 4 of the full path: the sculpt with the artist's strokes, 5000 quads with symmetry.
- `hard` is the Hard Surface preset on the bracket.
- `workers` is the rest of the wizard on a small head, for the two programs that are child Blenders: Generate with
  QuadriFlow, Auto Unwrap, a bake of all four maps into the folder of OUT.json, the preview.

Addon, engines, workers and exchange code all come from the installed folder, through the operators. The script
decides nothing: it writes what happened and what it measured, and the test judges.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import traceback

PACKAGE = 'bl_ext.user_default.retopro'             # an extension installed into the user's default repository


def part(name: str):
    return importlib.import_module(f'{PACKAGE}.{name}')


def start(out: dict) -> bool:
    """Enable the installed addon, say where it is, and record every job it starts in out['started']."""
    import addon_utils

    module = addon_utils.enable(PACKAGE, default_set=True)
    out.update(package=PACKAGE, enabled=module is not None)
    if module is None:
        return False
    client, job_operator = part('core.engine_client'), part('core.job_operator')
    out.update(folder=client.ROOT, file=module.__file__, started=[])
    # The test helpers read the addon's exchange code from RETOPRO_TEST_ADDON: the installed folder, not the project's.
    os.environ['RETOPRO_TEST_ADDON'] = client.ROOT
    here = os.path.dirname(os.path.realpath(__file__))
    sys.path[:0] = [os.path.dirname(here), here]
    real = job_operator.Job

    class Recorded(real):                               # the command line of every job; the job runs as it is
        def __init__(self, spec):
            out['started'].append([str(a) for a in spec.argv])
            super().__init__(spec)
    job_operator.Job = Recorded
    return True


def after_jobs(out: dict, source, before: str, matrix) -> None:
    """What must hold when the jobs are over, whatever they made."""
    import bpy
    import numpy as np

    runtime = part('core.runtime')
    out.update(message=list(runtime.message), job_running=runtime.active is not None,
               source_unchanged=part('core.mesh_bridge').mesh_hash(source) == before,
               source_in_place=bool(np.array_equal(np.array(source.matrix_world), np.array(matrix))),
               job_folders=sorted(n for n in os.listdir(bpy.app.tempdir) if n.startswith('retopro_')))


def generate(out: dict, core: str) -> None:
    """Source, preset, strokes and Generate with one of the two RetoPro engines."""
    import bpy
    import numpy as np

    import e2e_measure as e2e

    client, scene, runtime = part('core.engine_client'), part('core.scene'), part('core.runtime')
    guides_api, generate_api, source_api = part('guides.api'), part('generate.api'), part('source.api')
    texts = part('generate.texts')
    binary = os.path.join(client.ROOT, 'bin', client.platform_dir(), client.engine_file(core))
    as_installed = os.access(binary, os.X_OK)           # Blender's installer drops the right to run; the addon mends it
    out.update(engine_file=client.engine_file(core), executable_as_installed=as_installed,
               command=client.engine_command(core), status=list(client.probe_engine(core=core)),
               info=client.engine_info(core), executable=os.access(binary, os.X_OK))

    context = bpy.context
    settings = context.scene.retopro
    hard = core == 'hard'
    if hard:
        source, model = e2e.hard_source()
    else:
        source, model = e2e.sculpt_source(), None
    matrix = source.matrix_world.copy()
    before = part('core.mesh_bridge').mesh_hash(source)
    e2e.select_only(source)
    steps = [sorted(bpy.ops.retopro.source_use_selected()), sorted(bpy.ops.retopro.source_check())]
    settings.source.preset = 'HARD_SURFACE' if hard else 'ORGANIC'
    steps.append(sorted(bpy.ops.retopro.step_next()))
    kinds = {} if hard else e2e.add_sculpt_strokes(guides_api, context, matrix)
    steps.append(sorted(bpy.ops.retopro.step_next()))
    props = settings.generate
    props.target_quads = 5000
    props.symmetry_x = not hard
    out.update(steps=steps, step=settings.wizard.step, health=source_api.health(context), kinds=kinds,
               surface_type=props.surface_type, core_of=generate_api.core_of(props), counts=guides_api.counts(context))

    out['result'] = sorted(bpy.ops.retopro.generate())  # without a window this is execute(), which waits for the job
    low = scene.find_low(context)
    report = generate_api.report(context)
    after_jobs(out, source, before, matrix)
    out.update(has_low=low is not None, report=report, next_open=bpy.ops.retopro.step_next.poll())
    if low is None or report is None:
        return
    out.update(counted=e2e.topology(low.data), statistics=texts.statistics(report), made_by=texts.made_by(report),
               stale=dict(runtime.stale_in(context.scene)),
               worst={str(i): entry['status'] for i, entry in generate_api.worst_strokes(report).items()})
    if hard:
        row = e2e.sharp_edges(model, source, low, props.target_quads)
        out['sharp'] = {name: row[name] for name in ('coverage', 'coverage_locked', 'dist_median', 'dist_p95', 'gaps',
                                                     'angle_mean', 'area_ratio', 'misses')}
    else:
        local = e2e.apply(matrix.inverted(), e2e.world_co(low))
        out['unmirrored'] = e2e.unmirrored(local, 1e-4 * float(np.ptp(local, axis=0).max()))


def workers(out: dict, folder: str) -> None:
    """The two child Blenders of the installed addon: the QuadriFlow worker and the bake worker."""
    import bpy
    import numpy as np

    import assets
    import e2e_measure as e2e

    scene, generate_api, uv_api, bake_api = part('core.scene'), part('generate.api'), part('uv.api'), part('bake.api')
    context = bpy.context
    settings = context.scene.retopro
    co, tris = assets.blob(5)
    source = assets.to_object('Head', co, tris, color=assets.sculpt_color(co))
    matrix = source.matrix_world.copy()
    before = part('core.mesh_bridge').mesh_hash(source)
    e2e.select_only(source)
    done = {'use_selected': bpy.ops.retopro.source_use_selected(), 'to_guides': bpy.ops.retopro.step_next(),
            'to_generate': bpy.ops.retopro.step_next()}
    settings.generate.engine, settings.generate.target_quads = 'QUADRIFLOW', 1000
    done['generate'] = bpy.ops.retopro.generate()
    low = scene.find_low(context)
    report = generate_api.report(context)
    out.update(has_low=low is not None, report=report, counted=e2e.topology(low.data) if low is not None else None)
    if low is not None:
        done.update(to_uv=bpy.ops.retopro.step_next(), unwrap=bpy.ops.retopro.uv_unwrap())
        layer = uv_api.uv_layer(context)
        out['uv'] = {k: v for k, v in uv_api.validate(low, layer).items() if isinstance(v, (int, float, bool))}
        done['to_bake'] = bpy.ops.retopro.step_next()
        bake = settings.bake
        bake.use_normal = bake.use_height = bake.use_ao = bake.use_color = True
        bake.resolution, bake.ao_samples, bake.output_dir = '1024', 16, os.path.join(folder, 'maps')
        done['bake'] = bpy.ops.retopro.bake()
        manifest = bake_api.last_bake(context)
        out['manifest'] = manifest
        maps = {}
        for kind in (manifest or {}).get('maps', {}):
            path = bake_api.map_info(context, kind)['file']
            image, depth = e2e.read_image(path)
            maps[kind] = {'file': path, 'depth': depth, 'shape': list(image.shape), 'range': float(np.ptp(image)),
                          'finite': bool(np.isfinite(image).all())}
        out['maps'] = maps
        if manifest:
            done.update(to_done=bpy.ops.retopro.step_next(), preview=bpy.ops.retopro.result_preview(mode='NORMAL'))
    after_jobs(out, source, before, matrix)
    out.update(done={name: sorted(result) for name, result in done.items()}, step=settings.wizard.step)


def main() -> None:
    mode, path = sys.argv[sys.argv.index('--') + 1:][:2]
    out: dict = {'mode': mode}
    try:
        if start(out):
            if mode == 'workers':
                workers(out, os.path.dirname(os.path.abspath(path)))
            else:
                generate(out, mode)
    except Exception:                                   # the test shows it; Blender's exit code would not
        out['error'] = traceback.format_exc()
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, default=lambda o: o.item() if hasattr(o, 'item') else str(o))      # numpy numbers


if __name__ == '__main__':
    main()
