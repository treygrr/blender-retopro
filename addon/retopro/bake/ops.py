# SPDX-License-Identifier: GPL-3.0-or-later
"""The bake job: writes the two meshes for the child Blender, then collects its maps (ARCHITECTURE section 9.4)."""
from __future__ import annotations

import json
import os
import shutil

import bpy
import numpy as np

from ..core import engine_client, mesh_bridge
from ..core.constants import ATTR_GENERATED, MANIFEST_SUFFIX, SCHEMA, safe_file_name
from ..core.job import JobError, JobSpec
from ..core.job_operator import JobOperator
from ..core.scene import (MOVED, find_low, has_moved, moved, object_by_uid, placement, remove_preview_modifier,
                          settings)
from ..source import api as source_api
from ..uv import api as uv_api
from . import api, maps

_EXTENSIONS = {'PNG8': ".png", 'PNG16': ".png", 'EXR32': ".exr"}
MISS_LIMIT = 0.5        # above this share of texels without a source surface, a bake never replaces earlier maps


# ---------------------------------------------------------------------------------------- before the job

def _image_nodes(tree, seen: set):
    if tree is None or tree in seen:
        return
    seen.add(tree)
    for node in tree.nodes:
        if node.type == 'GROUP':
            yield from _image_nodes(node.node_tree, seen)
        elif getattr(node, 'image', None) is not None:
            yield node.image


def unsaved_images(source) -> list[str]:
    """Names of images in the source's materials with painted strokes that were never saved: the child Blender
    reads the images from disk or from the packed data, so it would bake the state before."""
    seen: set = set()
    return sorted({image.name for slot in source.material_slots if slot.material
                   for image in _image_nodes(slot.material.node_tree, seen) if image.is_dirty})


def missing_images(source) -> list[str]:
    """Names of images in the source's materials whose file is not there (deleted, or the project was moved): Blender
    bakes such a texture as plain magenta and reports nothing."""
    seen: set = set()
    names = set()
    for slot in source.material_slots:
        for image in _image_nodes(slot.material.node_tree, seen) if slot.material else ():
            if image.source not in {'FILE', 'SEQUENCE', 'MOVIE', 'TILED'} or image.packed_file is not None:
                continue
            path = bpy.path.abspath(image.filepath, library=image.library)
            if image.source == 'TILED':
                files = [path.replace("<UDIM>", str(tile.number)).replace("<UVTILE>", f"u{(tile.number - 1001) % 10 + 1}"
                                                                          f"_v{(tile.number - 1001) // 10 + 1}")
                         for tile in image.tiles]
            else:
                files = [path]
            if not path or not all(os.path.isfile(file) for file in files):
                names.add(image.name)
    return sorted(names)


# Textures that use generated coordinates when nothing is connected to their Vector input.
_PROCEDURAL = {'TEX_NOISE', 'TEX_VORONOI', 'TEX_WAVE', 'TEX_MAGIC', 'TEX_GRADIENT', 'TEX_CHECKER', 'TEX_BRICK',
               'TEX_GABOR'}


def _reads_coordinates(tree, seen: set) -> bool:
    if tree is None or tree in seen:
        return False
    seen.add(tree)
    return any(node.type == 'TEX_COORD' or node.type in _PROCEDURAL
               or (node.type == 'GROUP' and _reads_coordinates(node.node_tree, seen)) for node in tree.nodes)


def freeze(context, source):
    """A new object with the shape that the source has now, for the bake file: the evaluated mesh as Generate reads
    it (Multires at its highest level) without modifiers, in the same place, with the source's materials. It is in no
    scene; the caller removes it and its mesh.

    The child Blender cannot evaluate the source itself. It has an empty scene with its own frame rate and no
    simulation state, so cloth, simulation nodes, or anything that depends on the scene would come out in another
    shape than the artist sees, and the maps would be wrong without any error."""
    me = mesh_bridge.flatten(context, source, source.name + " baked")
    frozen = None
    try:
        for i, slot in enumerate(source.material_slots):        # materials that hang on the object, not on the mesh
            if slot.link == 'OBJECT':
                while len(me.materials) <= i:
                    me.materials.append(None)
                me.materials[i] = slot.material
        base = source.data
        seen: set = set()
        if (any(_reads_coordinates(slot.material.node_tree, seen) for slot in source.material_slots if slot.material)
                and ATTR_GENERATED not in me.attributes):
            # Generated texture coordinates belong to the mesh before its modifiers: its positions, in its texture
            # space. While the modifiers only move vertices (cloth, an armature) those positions are handed on. When
            # they make new vertices (Subdivision, Multires) the new positions are taken, still in the texture space
            # of the base mesh, as Blender does it.
            positions = base if len(me.vertices) == len(base.vertices) else me
            co = np.empty(len(positions.vertices) * 3, np.float32)
            positions.vertices.foreach_get('co', co)
            size = np.array(base.texspace_size, np.float64)
            size[np.abs(size) < 1e-12] = 1.0
            values = (co.reshape(-1, 3) - np.array(base.texspace_location, np.float64)) / (2.0 * size) + 0.5
            me.attributes.new(ATTR_GENERATED, 'FLOAT_VECTOR', 'POINT').data.foreach_set(
                'vector', values.astype(np.float32).ravel())
        frozen = bpy.data.objects.new(me.name, me)
        frozen.matrix_world = source.matrix_world.copy()
        mesh_bridge.carry_object_values(frozen, source)
        return frozen
    except Exception:
        if frozen is not None:
            bpy.data.objects.remove(frozen)
        bpy.data.meshes.remove(me)
        raise


def check_folder(path: str) -> None:
    """Say it now and not after a long bake when the maps cannot be saved. Creates nothing."""
    parent = path
    while not os.path.exists(parent) and os.path.dirname(parent) != parent:
        parent = os.path.dirname(parent)
    if not os.path.isdir(parent):
        raise JobError(f"'{parent}' is not a folder")
    if not os.access(parent, os.W_OK):
        raise JobError(f"RetoPro may not write to '{parent}'. Choose another folder")


def _check_names(context, low, folder: str) -> None:
    """Never overwrite another model's maps.

    What counts are the files that the other object's manifest names, not its present name: a retopo that was renamed
    after its bake, a backup copy of it and a retopo in another scene of the file all still show the files they were
    baked into. Names with other letters than A to Z can become the same file name, and most disks of macOS and
    Windows see no difference between upper and lower case."""
    stem = safe_file_name(low.name).casefold()
    ours = {f"{stem}_{m.suffix}" for m in maps.MAP_TYPES}
    here = os.path.normcase(folder).casefold()
    for other in bpy.data.objects:
        if other == low or not other.retopro.bake_json:
            continue
        for entry in (api.parse(other.retopro.bake_json) or {'maps': {}})['maps'].values():
            path = api.absolute(entry['file'])
            if os.path.normcase(os.path.dirname(path)).casefold() != here:
                continue
            taken = os.path.splitext(os.path.basename(path))[0].casefold() in ours
            if taken or (other.name != low.name and safe_file_name(other.name).casefold() == stem):
                raise JobError(f"The maps of '{other.name}' have the same file names. Rename an object or choose "
                               "another folder")


def map_jobs(context, stem: str, folder: str) -> list[dict]:
    """The `maps` list of the job file."""
    props = settings(context).bake
    formats = {'NORMAL': props.normal_format, 'HEIGHT': props.height_format, 'AO': 'PNG8', 'COLOR': 'PNG8'}
    extra = {'NORMAL': {'samples': 4, 'convention': props.normal_convention}, 'HEIGHT': {},
             'AO': {'samples': props.ao_samples}, 'COLOR': {'samples': 4}}
    return [{'type': m.id, 'file': os.path.join(folder, f"{stem}_{m.suffix}{_EXTENSIONS[formats[m.id]]}"),
             'format': formats[m.id], **extra[m.id]} for m in maps.wanted(context)]


# ----------------------------------------------------------------------------------------- after the job

def _save_files(files: list[tuple[str, str]]) -> None:
    """Copy (source, target) pairs into the user's folder. No target is replaced before all copies are complete, so a
    full disk leaves the earlier maps as they were."""
    target = ''
    try:
        for source, target in files:
            shutil.copyfile(source, target + ".part")
        for _source, target in files:
            os.replace(target + ".part", target)
    except OSError as ex:
        for _source, other in files:
            try:
                os.remove(other + ".part")
            except OSError:
                pass
        raise JobError(f"Could not save '{target}': {ex.strerror or ex}") from ex


def _shown_path(setting: str, folder: str, name: str) -> str:
    """Path of a map for the manifest: relative to the .blend when the setting is, so that a project can be moved."""
    if not setting.startswith("//"):
        return os.path.join(folder, name)
    inner = setting.strip("/\\")
    return f"//{inner}/{name}" if inner else f"//{name}"


def _show_image(path: str, colorspace: str, previous: dict | None) -> str:
    """Load the file, or reload the image that shows this map already, so that materials follow. Returns its name."""
    absolute = api.absolute(path)

    def shows(image, file: str) -> bool:
        return (image is not None and image.library is None and image.source == 'FILE' and bool(image.filepath)
                and api.absolute(image.filepath) == file)

    image = next((i for i in bpy.data.images if shows(i, absolute)), None)
    if image is None and previous is not None:          # the same map, but last time in another format or folder
        candidate = bpy.data.images.get(previous.get('image', ''))
        image = candidate if shows(candidate, api.absolute(previous['file'])) else None
    if image is None:
        image = bpy.data.images.load(absolute)
        image.name = os.path.splitext(os.path.basename(absolute))[0]
    if image.packed_file is not None:                   # reload would bring back the packed, older pixels
        image.unpack(method='REMOVE')
    image.filepath = path
    mesh_bridge.set_colorspace(image, colorspace)
    image.reload()
    return image.name


def _earlier_is_better(kind: str, target: str, previous: dict | None) -> bool:
    """True when the file `target` must not be replaced by a map of which most missed the source: it is a map of this
    retopo that did reach the source, or a file that this retopo's manifest does not know (then nothing says what it
    is worth). An earlier map that missed as well is no better, and is replaced."""
    if not os.path.exists(target):
        return False
    entry = previous['maps'].get(kind) if previous else None
    if entry is None or os.path.normcase(api.absolute(entry['file'])) != os.path.normcase(os.path.normpath(target)):
        return True
    ratio = entry.get('miss_ratio')
    return isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or ratio <= MISS_LIMIT


def merge(previous: dict | None, base: dict, new: dict, failed: list, warnings: list, cage: dict) -> dict:
    """The new manifest: earlier maps stay as long as retopo, UVs and source are still the same, the retopo is shaded
    as before and still lies on the source as before. An earlier colour map stays only while the colours of the source
    are the same. Keys that an older manifest does not have are not compared."""
    keep = (previous is not None and all(previous.get(k) == base[k] for k in ('low_key', 'source_key', 'uv_layer'))
            and previous.get('shading_key', base.get('shading_key')) == base.get('shading_key')
            and not moved(previous.get('placement'), base.get('placement')))
    kept = dict(previous['maps']) if keep else {}
    if 'HEIGHT' in kept:                    # moving and scaling both objects together changes none of these keys
        kept['HEIGHT'] = {'low_scale': previous.get('low_scale', 1.0), 'low_even': previous.get('low_even', True),
                          **kept['HEIGHT']}
    if previous is not None and previous.get('color_key', base.get('color_key')) != base.get('color_key'):
        kept.pop('COLOR', None)
    entries = {**kept, **new}
    return {'schema': SCHEMA, **base, 'cage': cage, 'maps': {k: entries[k] for k in maps.LABELS if k in entries},
            'failed': failed, 'warnings': warnings}


class RETOPRO_OT_bake(JobOperator, bpy.types.Operator):
    bl_idname = "retopro.bake"
    bl_label = "Bake"
    bl_description = "Bake the selected maps from the high-res mesh onto the retopo"
    bl_options = {'UNDO'}

    job_kind = 'bake'
    job_label = "Baking maps"

    @classmethod
    def job_blocker(cls, context) -> str:
        return maps.blocker(context)

    def job_confirm(self, context) -> str:
        """Both meshes are baked where they stand. After Generate the retopo lies on the source; when one of them was
        moved alone since, every ray starts in the wrong place and the maps come out wrong without any error."""
        source, low = source_api.get_source(context), find_low(context)
        if source is None or low is None:
            return ''
        context.view_layer.update()
        if has_moved(api.generated_placement(low), source, low):
            return (f"{MOVED} since Generate, so the maps would be wrong. Put it back first, or bake anyway: maps "
                    "that miss the source do not replace earlier maps that reached it")
        return ''

    def job_start(self, context, workdir: str) -> JobSpec:
        reason = maps.blocker(context)
        if reason:
            raise JobError(reason)
        props = settings(context).bake
        source, low = source_api.get_source(context), find_low(context)
        for obj in (source, low):
            if obj.library is not None:                 # Blender would leave it out of the job's library
                raise JobError(f"'{obj.name}' is linked from another file. Make it local first")
        folder = maps.output_path(props.output_dir)
        check_folder(folder)
        _check_names(context, low, folder)

        self._source_uid, self._low_uid = source.session_uid, low.session_uid
        self._output_dir = props.output_dir             # as written: "//" must still mean the folder of the file later
        self._warnings = []
        remove_preview_modifier(low)
        uv_layer = uv_api.uv_layer(context)
        self._base = {'low_key': mesh_bridge.fingerprint(context, low, evaluated=False, uv_layer=uv_layer),
                      'source_key': source_api.source_key(context, refresh=True), 'uv_layer': uv_layer,
                      'shading_key': mesh_bridge.shading_key(low.data, low.modifiers),
                      'placement': placement(source, low)}
        # The maps hold world distances. The preview needs to know what a unit of the retopo was then.
        self._base['low_scale'], self._base['low_even'] = api.world_scale(low)
        jobs = map_jobs(context, safe_file_name(low.name), os.path.join(workdir, "maps"))
        previous = api.parse(low.retopro.bake_json)
        if any(job['type'] == 'COLOR' for job in jobs) or (previous and 'COLOR' in previous['maps']):
            self._base['color_key'] = mesh_bridge.color_key(source)
        if any(job['type'] == 'COLOR' for job in jobs):
            names = unsaved_images(source)
            if names:
                self._warnings.append({'code': 'unsaved_images', 'message': "Save these images first, their painted "
                                       f"changes are missing: {', '.join(names)}"})
            names = missing_images(source)
            if names:
                self._warnings.append({'code': 'missing_images', 'message': "The files of these images were not "
                                       f"found, so they are magenta in the colour map: {', '.join(names)}"})

        os.makedirs(os.path.join(workdir, "maps"))
        library, report = os.path.join(workdir, "pair.blend"), os.path.join(workdir, "report.json")
        # The source goes into the file as it looks now, not as an object for the child to evaluate: see `freeze`.
        frozen = freeze(context, source)
        try:
            high = frozen.name
            bpy.data.libraries.write(library, {low, frozen}, path_remap='ABSOLUTE', fake_user=False)
        finally:
            me = frozen.data
            bpy.data.objects.remove(frozen)
            bpy.data.meshes.remove(me)
        job = {'schema': SCHEMA, 'kind': 'bake', 'report': report, 'library': library, 'low': low.name,
               'high': high, 'uv_layer': uv_layer, 'resolution': int(props.resolution), 'margin': props.margin,
               'cage': {'mode': props.cage_mode, 'extrusion': props.cage_extrusion,
                        'ray_distance': props.cage_ray_distance},
               'frame': context.scene.frame_current, 'subframe': context.scene.frame_subframe, 'maps': jobs}
        path = os.path.join(workdir, "job.json")
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(job, fh, ensure_ascii=False)
        return JobSpec(engine_client.worker_argv("bake_worker.py", path), report, None,
                       engine_client.child_env(workdir))

    def job_finish(self, context, job, workdir: str) -> str:
        low = object_by_uid(context, self._low_uid)
        if low is None or object_by_uid(context, self._source_uid) is None:
            raise JobError(f"The {'retopo' if low is None else 'source'} was deleted while the job was running")
        folder = maps.output_path(self._output_dir)
        if not folder:
            raise JobError("Save the file or choose a folder")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as ex:
            raise JobError(f"Could not create '{folder}': {ex.strerror or ex}") from ex

        report = job.report
        previous = api.parse(low.retopro.bake_json)
        failed = [{'type': item['type'], 'message': item.get('message') or "Unknown reason"}
                  for item in report['maps'] if not item['ok']]
        good = [item for item in report['maps'] if item['ok']]
        files = [(item['file'], os.path.join(folder, os.path.basename(item['file']))) for item in good]
        # Most rays found nothing: the retopo does not lie on the source (moved aside, another mesh). Such maps are
        # worthless, so they never replace earlier ones; without earlier ones they are saved, and the message says it.
        # With a manual cage a high share is the cage's doing, which the worker's warning explains; the automatic
        # cage grows until it reaches the source, so there it means that the two meshes do not lie on each other.
        missed = report.get('miss_ratio') or 0.0
        manual = (report.get('cage') or {}).get('mode') == 'MANUAL'
        lost = (f"{missed:.0%} of the map found no surface of the high-res mesh. Is the retopo still on it?"
                if missed > MISS_LIMIT and not manual else '')
        if lost and any(_earlier_is_better(item['type'], target, previous) for item, (_file, target) in zip(good, files)):
            raise JobError(f"{lost} The earlier maps were kept. To replace them, delete them or choose another folder")
        _save_files(files)
        entries = {}
        for item in good:
            kind = item['type']
            shown = _shown_path(self._output_dir, folder, os.path.basename(item['file']))
            image = _show_image(shown, item['colorspace'], previous['maps'].get(kind) if previous else None)
            entries[kind] = {**item, 'file': shown, 'image': image, 'resolution': item['width'],
                             'cage': report['cage'], 'miss_ratio': report.get('miss_ratio')}

        warnings = self._warnings + [w for w in job.warnings if w['code'] != 'map_failed']
        manifest = merge(previous, self._base, entries, failed, warnings, report['cage'])
        text = json.dumps(manifest, ensure_ascii=False)
        low.retopro.bake_json = text
        part = os.path.join(workdir, "manifest.json")
        with open(part, 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(manifest, ensure_ascii=False, indent=1))
        _save_files([(part, os.path.join(folder, safe_file_name(low.name) + MANIFEST_SUFFIX))])

        done = f"{maps.sentence(entries)} baked in {job.elapsed:.0f} s"
        if lost:
            done = f"{lost} {done}"
        if failed:
            return f"{done}. {maps.sentence(f['type'] for f in failed)} failed: {failed[0]['message']}"
        return done


CLASSES = (RETOPRO_OT_bake,)
