# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake job in a child Blender: ENGINE_CONTRACT section 13.3.

The job may hold two fields that the contract does not list, `frame` and `subframe`: the time at which an animated
source is baked. Without them it is the first frame.
"""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402,F401  puts a stub package named "retopro" into sys.modules
import bpy  # noqa: E402
import numpy as np  # noqa: E402

import bakelib  # noqa: E402
from retopro.core import worker_util  # noqa: E402

EXIT_EMPTY = 1
LARGE_CAGE = 0.05       # extrusion as a share of the diagonal; above it a part of the source is probably missing
HIGH_MISS = 0.02
OVERLAP = 0.001         # share of the used texels
FORMATS = {'NORMAL': ('PNG16', 'PNG8', 'EXR32'), 'HEIGHT': ('EXR32', 'PNG16'), 'AO': ('PNG8', 'PNG16', 'EXR32'),
           'COLOR': ('PNG8', 'PNG16', 'EXR32')}
LABELS = {'NORMAL': "normal map", 'HEIGHT': "height map", 'AO': "ambient occlusion", 'COLOR': "colour map"}
ORDER = ('NORMAL', 'HEIGHT', 'AO', 'COLOR')     # colour comes last: it changes the materials


def bad_job(text: str) -> worker_util.WorkerFail:
    return worker_util.WorkerFail('usage', worker_util.EXIT_USAGE, text)


def check(job: dict) -> list[dict]:
    """Validate the job. Returns the wanted maps in the order in which they are baked."""
    try:
        for key in ('library', 'low', 'high', 'uv_layer'):
            if not isinstance(job[key], str) or not job[key]:
                raise bad_job(f"The bake job has no {key}")
        if not 16 <= int(job['resolution']) <= 16384 or not 0 <= int(job['margin']) <= 1024:
            raise bad_job("Resolution or margin is out of range")
        cage = job['cage']
        if cage['mode'] not in ('AUTO', 'MANUAL') or not all(
                0.0 <= float(cage[k]) < float('inf') for k in ('extrusion', 'ray_distance')):
            raise bad_job("The cage of the bake job is not valid")
        maps = job['maps']
        for entry in maps:
            if entry['type'] not in FORMATS or entry['format'] not in FORMATS[entry['type']]:
                raise bad_job(f"A map of type {entry['type']} cannot be written as {entry['format']}")
            if not isinstance(entry['file'], str) or not entry['file']:
                raise bad_job("A map has no file")
            if entry.get('convention', 'OPENGL') not in ('OPENGL', 'DIRECTX'):
                raise bad_job("Unknown normal map convention")
            if int(entry.get('samples', 1)) < 1:
                raise bad_job("A map needs at least one sample")
    except (KeyError, TypeError, ValueError) as ex:
        raise bad_job(f"The bake job is incomplete: {ex}") from ex
    if not maps or len({entry['type'] for entry in maps}) != len(maps):
        raise bad_job("The bake job needs each map once")
    return sorted(maps, key=lambda entry: ORDER.index(entry['type']))


def load(job: dict):
    """The two objects of the library."""
    names = [job['low'], job['high']]
    try:
        with bpy.data.libraries.load(job['library'], link=False) as (source, target):
            missing = [name for name in names if name not in source.objects]
            if missing:
                raise bad_job(f"'{missing[0]}' is not in the bake file")
            target.objects = list(names)
    except OSError as ex:
        raise worker_util.WorkerFail('read_failed', worker_util.EXIT_IO, f"Could not read the bake file: {ex}") from ex
    return target.objects


class Baker:
    """The prepared scene and one method per map type. Each returns the image and its own report fields."""

    def __init__(self, job: dict, out: worker_util.Out) -> None:
        context = self.context = bpy.context
        scene = context.scene
        old_low, old_high = load(job)
        for obj in (old_low, old_high):
            scene.collection.objects.link(obj)
        if 'frame' in job:
            scene.frame_set(int(job['frame']), subframe=float(job.get('subframe', 0.0)))
        context.view_layer.update()
        if job['uv_layer'] not in old_low.data.uv_layers:
            raise bad_job(f"The retopo has no UV map '{job['uv_layer']}'")
        if len(old_low.modifiers):
            names = ", ".join(modifier.name for modifier in old_low.modifiers)
            out.warn('modifiers_ignored', f"Modifiers of the retopo were ignored: {names}")
            old_low.modifiers.clear()
        out.progress(0.02, "Preparing the meshes")
        self.low = bakelib.rebuild(context, old_low, "bake low")
        bakelib.store_generated_coordinates(old_high)
        self.high = bakelib.rebuild(context, old_high, "bake high")
        bakelib.keep_coordinates(context, self.high, old_high.matrix_world.copy())
        for obj in (old_low, old_high):                 # nothing but the two new objects may be hit by a ray
            scene.collection.objects.unlink(obj)
        self.node = bakelib.prepare_low(self.low, job['uv_layer'])
        self.resolution, self.margin = int(job['resolution']), int(job['margin'])

        self.surface = bakelib.Surface(self.low, job['uv_layer'])
        high_surface = bakelib.Surface(self.high)
        out.progress(0.05, "Measuring the distance")
        if job['cage']['mode'] == 'AUTO':
            self.cage = bakelib.auto_cage(self.surface, high_surface)
        else:
            self.cage = {'mode': 'MANUAL', 'extrusion': float(job['cage']['extrusion']),
                         'ray_distance': float(job['cage']['ray_distance']), 'max_outward': None, 'max_inward': None,
                         'diagonal': high_surface.diagonal}
        share = self.cage['extrusion'] / max(high_surface.diagonal, 1e-30)
        if share > LARGE_CAGE:
            out.warn('large_cage', f"The cage is {share:.0%} of the size. Is a part missing in the retopo?")

        self.covered, self.uv = bakelib.check_uv(self.surface, self.resolution)
        if not self.covered.any():
            raise worker_util.WorkerFail('empty_result', EXIT_EMPTY, "The UV map lies outside the image")
        if self.uv['flipped']:
            out.warn('flipped_uvs', f"{self.uv['flipped']} faces are mirrored in the UV map")
        if self.uv['overlap_ratio'] > OVERLAP:
            out.warn('overlapping_uvs', f"{self.uv['overlap_ratio']:.1%} of the UV map is used more than once")
        if self.uv['out_of_bounds']:
            count = self.uv['out_of_bounds']
            out.warn('uvs_outside_image', "1 face lies outside the 0 to 1 range of the UV map and is missing in the "
                                          "maps" if count == 1 else
                     f"{count:,} faces lie outside the 0 to 1 range of the UV map and are missing in the maps")
        bakelib.setup_cycles(context, 0.5 * high_surface.diagonal)
        self.out = out

        # The positions come first, whatever maps are wanted: only they tell which rays have hit. A normal bake
        # returns a flat normal for a miss. Exactly one sample: Cycles adds up positions instead of averaging them.
        out.progress(0.07, "Matching the two meshes")
        self.position, self.hit = self._bake('POSITION', 1)
        self.miss_ratio = float((self.covered & ~self.hit).sum() / self.covered.sum())
        if not self.hit.any():
            raise worker_util.WorkerFail('empty_result', EXIT_EMPTY,
                                         "No ray reached the source. Check the cage distance")
        self.fill: bakelib.Margin | None = None
        if self.miss_ratio > HIGH_MISS:
            out.warn('high_miss', f"{self.miss_ratio:.0%} of the map has no matching source surface")

    def _bake(self, kind: str, samples: int, pass_filter: set[str] | None = None):
        return bakelib.bake(self.context, self.low, self.high, self.node, kind, self.resolution, self.cage, samples,
                            pass_filter)

    def _margin(self, valid: np.ndarray) -> bakelib.Margin:
        """The margin around these texels. They are nearly always the same ones, so the last margin is kept."""
        if self.fill is None or not np.array_equal(self.fill.valid, valid):
            self.fill = bakelib.Margin(valid, self.margin)
        return self.fill

    def normal(self, entry: dict) -> tuple[np.ndarray, dict]:
        convention = entry.get('convention', 'OPENGL')
        rgb, valid = self._bake('NORMAL', int(entry.get('samples', 4)))
        return bakelib.encode_normals(rgb, self._margin(valid & self.hit), convention), {'convention': convention}

    def height(self, entry: dict) -> tuple[np.ndarray, dict]:
        height, valid = bakelib.height_from_position(self.surface, self.position, self.hit)
        if not valid.any():
            raise RuntimeError("The faces of the UV map are smaller than a pixel")
        low, high = float(height[valid].min()), float(height[valid].max())
        self._margin(valid).apply(height, 0.0)
        midlevel, scale = 0.0, 1.0
        if entry['format'] == 'PNG16':
            largest = max(abs(low), abs(high), 1e-9 * self.cage['diagonal'], 1e-30)
            midlevel, scale = 0.5, 2.0 * largest
            height = np.clip(0.5 + height / scale, 0.0, 1.0)
        return height, {'midlevel': midlevel, 'scale': scale, 'min': low, 'max': high}

    def ao(self, entry: dict) -> tuple[np.ndarray, dict]:
        rgb, valid = self._bake('AO', int(entry.get('samples', 32)))
        return self._margin(valid & self.hit).apply(np.clip(rgb[..., 0], 0.0, 1.0), 1.0), {}

    def color(self, entry: dict) -> tuple[np.ndarray, dict]:
        readers = bakelib.object_readers(self.high.data.materials)
        if readers:
            names = ", ".join(f"'{name}'" for name in readers)
            self.out.warn('color_approximate', f"The colours are approximate: the material {names} reads the "
                                               "location or the random number of the object, which a bake cannot "
                                               "give it")
        kind, code = bakelib.prepare_color(self.high)
        if code == 'color_approximate':
            self.out.warn(code, "The colours are approximate: a material is not a plain Principled BSDF")
        elif code == 'no_color_source':
            self.out.warn(code, "The source has neither a material nor a colour attribute")
        elif code == 'paint_unused':
            names = ", ".join(f"'{a.name}'" for a in self.high.data.color_attributes)
            self.out.warn(code, f"The material does not use the colour attribute {names}, so its paint is not in "
                                "the map. Connect it to Base Color, or remove the material")
        rgb, valid = self._bake(kind, int(entry.get('samples', 4)), {'COLOR'} if kind == 'DIFFUSE' else None)
        return bakelib.linear_to_srgb(self._margin(valid & self.hit).apply(rgb, 0.0)), {}


def effort(entry: dict) -> float:
    """Rough share of the time that a map takes, for the progress bar."""
    return {'NORMAL': 1.2, 'HEIGHT': 1.0, 'COLOR': 1.5}.get(entry['type'], 0.7 + 0.3 * int(entry.get('samples', 32)))


def reason(ex: Exception) -> str:
    """The text of an exception as one short line; Blender's own errors start with "Error: "."""
    line = next((line.strip() for line in str(ex).splitlines() if line.strip()), "") or type(ex).__name__
    return line.removeprefix("Error: ")


def main(job: dict, out: worker_util.Out) -> None:
    wanted = check(job)
    baker = Baker(job, out)
    total, done, reports = sum(map(effort, wanted)), 0.0, []
    for entry in wanted:
        kind, label = entry['type'], LABELS[entry['type']]
        begin, first = time.monotonic(), 0.1 + 0.89 * done / total
        done += effort(entry)
        last = 0.1 + 0.89 * done / total
        out.progress(first, f"Baking {label}")
        try:
            image, fields = getattr(baker, kind.lower())(entry)
            out.progress(first + 0.8 * (last - first), f"Writing {label}")
            bakelib.write_image(entry['file'], image, entry['format'], srgb=kind == 'COLOR')
            reports.append({'type': kind, 'file': entry['file'], 'format': entry['format'], 'width': baker.resolution,
                            'height': baker.resolution, 'colorspace': 'sRGB' if kind == 'COLOR' else 'Non-Color',
                            **fields, 'seconds': round(time.monotonic() - begin, 3), 'ok': True})
        except Exception as ex:                         # the other maps can still succeed
            traceback.print_exc()
            text = reason(ex)
            out.warn('map_failed', f"The {label} failed: {text}")
            reports.append({'type': kind, 'file': None, 'format': entry['format'], 'ok': False, 'message': text,
                            'seconds': round(time.monotonic() - begin, 3)})
    good = sum(report['ok'] for report in reports)
    if not good:
        raise worker_util.WorkerFail('empty_result', EXIT_EMPTY, f"No map could be baked. {reports[0]['message']}")
    out.finish({'maps': reports, 'cage': baker.cage, 'miss_ratio': baker.miss_ratio, 'uv': baker.uv},
               'ok' if good == len(reports) else 'incomplete')


if __name__ == "__main__":
    worker_util.run(main, 'bake')
