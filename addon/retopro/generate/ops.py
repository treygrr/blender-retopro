# SPDX-License-Identifier: GPL-3.0-or-later
"""The Generate operator: export, run the engine or QuadriFlow, import (ARCHITECTURE section 9.2)."""
from __future__ import annotations

import json
import math
import os

import bpy
import numpy as np

from ..core import engine_client, exchange, mesh_bridge, scene as scene_core, steps
from ..core.constants import LOW_SUFFIX, SCHEMA
from ..core.job import JobError, JobSpec
from ..core.job_operator import JobOperator
from ..guides import api as guides_api
from ..source import api as source_api
from ..uv import api as uv_api
from . import api, texts

QUADRIFLOW_SHARP = 60.0         # degrees; QuadriFlow's own threshold for sharp edges is fixed


def _parameters(props, plane) -> dict:
    """Options of the engine. A float32 angle of 180 degrees is a little more than 180, which it would refuse."""
    return {
        'target_quads': props.target_quads,
        'adaptivity': round(props.adaptivity, 6),
        'anisotropy': round(props.anisotropy, 6),
        'sharp_angle': min(180.0, round(math.degrees(props.sharp_angle), 4)),
        'guide_strength': round(props.guide_strength, 6),
        'keep_openings': props.keep_openings,
        'symmetry_plane': plane,
    }


class RETOPRO_OT_generate(JobOperator, bpy.types.Operator):
    bl_idname = "retopro.generate"
    bl_label = "Generate"
    bl_description = "Generate a quad mesh from the high-res mesh and the guide strokes"
    bl_options = {'UNDO'}

    job_kind = 'generate'
    job_label = "Generating retopology"

    _native = True
    _core = ''                  # the engine core of this run, '' for QuadriFlow
    _source_uid = 0
    _source_name = ''
    _low_uid = 0                # 0: there was no result yet
    _low_name = ''
    _low_key = ''               # `mesh_bridge.work_key` of the retopo when the job started, '' when there was none
    _matrix = None              # location and rotation of the source when it was exported
    _addon: dict | None = None  # our part of the report

    @classmethod
    def job_blocker(cls, context) -> str:
        return "" if source_api.get_source(context) is not None else "Pick a high-res mesh first"

    def job_confirm(self, context) -> str:
        low = scene_core.find_low(context)
        if low is None:
            return ''
        addon = api.section(api.report(context), 'addon')
        stored = addon.get('mesh_key')
        # The key knows only the shape. Weights, shape keys, materials and attributes (paint, creases, sharp edges)
        # belong to the mesh data as well and would go with it.
        if (uv_api.has_user_work(low) or len(low.vertex_groups) or low.data.shape_keys is not None
                or api.own_layers(low, addon.get('attributes'))
                or mesh_bridge.fingerprint(context, low, evaluated=False) != stored):
            return "This replaces the retopo, including your own UVs and edits"
        return ''

    # ------------------------------------------------------------------------------------------ start
    def job_start(self, context, workdir: str) -> JobSpec:
        root = scene_core.settings(context)
        props = root.generate
        source = source_api.get_source(context)
        if source is None:
            raise JobError("Pick a high-res mesh first")
        low = scene_core.find_low(context)
        self._native = props.engine == 'NATIVE'
        self._core = api.core_of(props) if self._native else ''
        if self._native:
            # A blocked engine may have been allowed in the meantime, so do not trust an old failure.
            known = engine_client.engine_status(self._core)[0]
            code, _text = engine_client.probe_engine(force=known not in {'OK', 'UNKNOWN'}, core=self._core)
            if code == 'OK':
                try:
                    engine_client.engine_command(self._core)
                except JobError:                                # its file vanished after it was checked
                    code = engine_client.probe_engine(force=True, core=self._core)[0]
                    if code == 'OK':
                        raise
            if code != 'OK':                                    # never the other engine in its place
                raise JobError(self._engine_problem(code))
        input_key = source_api.input_key(context, refresh=True)     # looks at the source anew, for the next line too
        if source_api.prepared_state(context) == 'STALE':
            raise JobError(texts.STALE_COPY)

        co, tris = mesh_bridge.world_triangles(context, source_api.get_engine_input(context))
        area = exchange.surface_area(co, tris)
        if not area > 0.0:
            raise JobError(f"The surface of '{source.name}' has no area")
        # After the export, because the evaluation has brought matrix_world up to date.
        self._matrix = mesh_bridge.rigid_matrix(source).copy()
        plane = scene_core.symmetry_plane(source) if props.symmetry_x else None
        self._source_uid, self._source_name = source.session_uid, source.name
        self._low_uid, self._low_name = (low.session_uid, low.name) if low is not None else (0, '')
        # The question about manual work was asked before the start. Work that is done while the job runs is found
        # by this key when the job ends. It covers all that the new mesh would take away, not only the shape: the
        # artist can go on unwrapping, painting weights or assigning materials while the job runs.
        self._low_key = mesh_bridge.work_key(low) if low is not None else ''

        paths = {name: os.path.join(workdir, name)
                 for name in ('in.rpmesh', 'out.rpmesh', 'guides.rpguides', 'job.json', 'report.json')}
        exchange.write_mesh(paths['in.rpmesh'], co, tris, np.arange(0, tris.size + 1, 3))
        start = self._start_engine if self._native else self._start_quadriflow
        argv, members = start(context, props, plane, paths, exchange.nominal_edge(area, props.target_quads))
        # Strokes that were drawn but could not be sent: the engine never sees them, so its report cannot name them.
        dropped = guides_api.dropped(context, api.GUIDE_KINDS) if self._native else {}
        self._addon = {
            # After extract(), which stamps new strokes and thereby changes their values.
            'guides_key': guides_api.fingerprint(context, api.GUIDE_KINDS),
            'input_key': input_key,
            'members': members,
        }
        if dropped:
            self._addon['dropped'] = {str(i): list(entry) for i, entry in dropped.items()}
        if self._core:
            self._addon['core'] = self._core                    # which engine made the result
        return JobSpec(argv, paths['report.json'], paths['out.rpmesh'], engine_client.child_env(workdir))

    @staticmethod
    def _start_engine(context, props, plane, paths: dict, edge: float) -> tuple[list[str], dict]:
        strokes = guides_api.extract(context, kinds=api.GUIDE_KINDS, spacing=0.4 * edge)
        guides = None
        if strokes and exchange.write_guides(paths['guides.rpguides'], strokes):
            guides = paths['guides.rpguides']
        members: dict[str, list[int]] = {}
        for stroke in strokes:                      # several strokes share an id: mirrored copies and cut strokes
            ids = members.setdefault(str(stroke.id), [])
            ids.extend(int(i) for i in stroke.member_ids or (stroke.id,) if i not in ids)
        argv = engine_client.engine_argv(paths['in.rpmesh'], paths['out.rpmesh'], paths['report.json'], guides,
                                         _parameters(props, plane), api.core_of(props))
        return argv, members

    @staticmethod
    def _start_quadriflow(context, props, plane, paths: dict, _edge: float) -> tuple[list[str], dict]:
        job = {
            'schema': SCHEMA, 'kind': 'quadriflow', 'report': paths['report.json'], 'input': paths['in.rpmesh'],
            'output': paths['out.rpmesh'], 'target_quads': props.target_quads, 'seed': 0,
            'preserve_sharp': math.degrees(props.sharp_angle) <= QUADRIFLOW_SHARP + 1e-3,
            'preserve_boundary': props.keep_openings, 'symmetry_plane': plane and list(plane),
            'had_guides': guides_api.has_strokes(context, api.GUIDE_KINDS),
        }
        with open(paths['job.json'], 'w', encoding='utf-8') as fh:
            json.dump(job, fh, ensure_ascii=False)
        return engine_client.worker_argv('quadriflow_worker.py', paths['job.json']), {}

    # ----------------------------------------------------------------------------------------- finish
    def job_finish(self, context, job, workdir: str) -> str:
        # Each engine writes its core into the report (contract 7.1). The check before the run asked the same program,
        # so this can only differ when the file was exchanged in between. A mesh of the other core is never imported.
        made_by = job.report.get('core') if self._native else None
        if made_by is not None and made_by != self._core:
            engine_client.probe_engine(force=True, core=self._core)
            raise JobError(self._engine_problem('WRONG_CORE'))
        # By uid, not by the settings: the user may have changed those while the job was running.
        source = self._find(context, self._source_uid, self._source_name)
        low = self._find(context, self._low_uid, self._low_name) if self._low_uid else None
        self._require_mesh(low)
        co, corners, offsets = exchange.read_mesh(job.spec.output)
        me = mesh_bridge.build_mesh(source.name + LOW_SUFFIX, co, corners, offsets, self._matrix)
        kept = None
        try:
            if not len(me.polygons):
                raise JobError("The result has no faces")
            me.shade_smooth()
            if low is not None and mesh_bridge.work_key(low) != self._low_key:
                kept = self._keep_edited(context, source, low)      # worked on while the job was running
            low = self._place(context, source, low, me)
        except Exception:
            if me.users == 0:
                bpy.data.meshes.remove(me)
            raise

        state = low.retopro
        state.uv_layer = state.uv_json = state.bake_json = ''
        state.uv_origin = 'NONE'
        self._addon['mesh_key'] = mesh_bridge.fingerprint(context, low, evaluated=False)
        self._addon['attributes'] = sorted(a.name for a in low.data.attributes)
        self._addon['placement'] = scene_core.placement(source, low)
        report = {**job.report, 'addon': self._addon}
        state.report_json = json.dumps(report, ensure_ascii=False)
        state.is_partial = job.partial

        root = scene_core.settings(context)
        scene_core.style_low(low, root.generate.display)
        if source_api.get_source(context) == source:            # else the wizard shows something else by now
            steps.invalidate_after(context, 'GENERATE')
            root.wizard.furthest = max(root.wizard.furthest, steps.index('GENERATE'))
            members = api.members_of(report)
            status = {member: entry.get('status') or 'ignored'
                      for i, entry in api.worst_strokes(report).items() for member in members[i]}
            for i in api.dropped_strokes(report):               # never sent, so the engine has no verdict for them
                status.setdefault(i, 'not_followed')
            guides_api.show_adherence(context, status)
        text = texts.summary(report, job.partial)
        if kept is not None:
            text += f". The retopo was edited while the job ran: that version is kept as '{kept.name}'"
        return text

    @staticmethod
    def _keep_edited(context, source, low):
        """A new object for the mesh that `low` has now, so that `_place` does not delete work done during the job.
        It gets no role: it is the artist's copy, and the wizard never touches it again."""
        kept = low.copy()               # the object, not only its mesh: vertex groups and material slots are its own
        kept.name = low.name + "_before"
        state = kept.retopro
        state.role, state.source, state.uv_origin, state.is_partial = 'NONE', None, 'NONE', False
        # Without the manifest, or Bake would take the maps of the new retopo for those of another model.
        state.report_json = state.uv_json = state.bake_json = state.uv_layer = ''
        scene_core.remove_preview_modifier(kept)
        try:
            scene_core.link_beside(context, kept, source)
        except Exception:
            bpy.data.objects.remove(kept)                       # never leave an object that is in no scene
            raise
        kept.matrix_world = low.matrix_world.copy()
        kept.hide_render = True                                 # the new result lies in the same place: not in renders,
        if mesh_bridge.in_view_layer(context, kept):            # and not in this viewport
            kept.hide_set(True)
        return kept

    @staticmethod
    def _find(context, uid: int, name: str):
        obj = scene_core.object_by_uid(context, uid)
        if obj is None:
            raise JobError(f"'{name}' was deleted while the job was running")
        return obj

    @staticmethod
    def _require_mesh(low) -> None:
        """Object > Convert keeps the object, but Blender cannot give it a mesh again. find_low no longer returns
        it, so this is for a retopo that was converted while the job was running; the next run makes a new one."""
        if low is not None and low.type != 'MESH':
            raise JobError(f"'{low.name}' is no longer a mesh. Generate again to make a new retopo")

    @staticmethod
    def _place(context, source, low, me):
        """Give `me` to the existing low-res, or to a new object. Either way it lies on the source as it is now."""
        old = None
        if low is None:
            low = bpy.data.objects.new(source.name + LOW_SUFFIX, me)
            try:
                scene_core.link_beside(context, low, source)
            except Exception:
                bpy.data.objects.remove(low)                    # never leave an object that is in no scene
                raise
        else:
            old, low.data = low.data, me
            if low.data != me:                                  # Blender ignores it silently in Edit Mode
                raise JobError(f"'{low.name}' could not be changed. Leave Edit Mode and generate again")
            scene_core.remove_preview_modifier(low)
        low.retopro.role, low.retopro.source = 'LOW', source
        scene_core.set_link(context, source, low=low)
        context.view_layer.update()                             # matrix_world may be behind when a script moved it
        low.matrix_world = mesh_bridge.rigid_matrix(source)
        context.view_layer.update()
        if old is not None and old.users == 0:
            bpy.data.meshes.remove(old)
            me.name = source.name + LOW_SUFFIX                  # the old mesh had this name until now
        return low

    def job_failed(self, context, job) -> str:
        if not self._native or job.error_code not in {'not_started', 'protocol_mismatch'}:
            return ''
        engine_client.probe_engine(force=True)                  # the screen then offers the ways out
        return self._engine_problem('BLOCKED' if job.error_code == 'not_started' else 'MISMATCH')

    def _engine_problem(self, code: str) -> str:
        """The text for an engine that cannot run. It says whether the other Surface Type would work."""
        other = engine_client.probe_engine(core=texts.other_core(self._core))[0]       # asked only when not known yet
        return texts.engine_problem(code, self._core, other)


CLASSES = (RETOPRO_OT_generate,)
