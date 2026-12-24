# SPDX-License-Identifier: GPL-3.0-or-later
"""The checker pattern on the retopo. The artist's material slots are remembered and put back."""
from __future__ import annotations

import bpy

from ..core import viewport
from ..core.constants import CHECKER_NAME
from ..core.scene import find_low, settings

_TILES = 4                          # Blender's colour grid has 8 x 8 squares; tiled, one covers a few quads


def _material(layer: str):
    """The checker material, showing the UV map `layer`."""
    material = bpy.data.materials.get(CHECKER_NAME) or bpy.data.materials.new(CHECKER_NAME)
    if material.node_tree is None:
        material.use_nodes = True
    nodes = material.node_tree.nodes
    uv = next((n for n in nodes if n.type == 'UVMAP'), None)
    if uv is None:
        image = bpy.data.images.get(CHECKER_NAME)
        if image is None:
            image = bpy.data.images.new(CHECKER_NAME, 1024, 1024)
            image.generated_type = 'COLOR_GRID'         # its letters show mirrored islands
        nodes.clear()
        uv, mapping, texture, shader, output = (nodes.new(name) for name in (
            'ShaderNodeUVMap', 'ShaderNodeMapping', 'ShaderNodeTexImage', 'ShaderNodeBsdfPrincipled',
            'ShaderNodeOutputMaterial'))
        for i, node in enumerate((uv, mapping, texture, shader, output)):
            node.location.x = 250 * i
        mapping.inputs['Scale'].default_value = (_TILES, _TILES, 1)
        texture.image = image
        shader.inputs['Roughness'].default_value = .8
        links = material.node_tree.links
        links.new(uv.outputs['UV'], mapping.inputs['Vector'])
        links.new(mapping.outputs['Vector'], texture.inputs['Vector'])
        links.new(texture.outputs['Color'], shader.inputs['Base Color'])
        links.new(shader.outputs['BSDF'], output.inputs['Surface'])
    if uv.uv_map != layer:
        uv.uv_map = layer
    return material


def _show(context, props, low, layer: str) -> None:
    material = _material(layer)
    if props.checker_low != low:
        _restore(props)
        if not len(low.material_slots):
            low.data.materials.append(None)
            props.checker_added_slot = True
        props.checker_low = low
        for slot in low.material_slots:
            saved = props.checker_slots.add()
            saved.link = slot.link
            slot.link = 'OBJECT'                        # so the materials of the mesh stay where they are
            saved.material = slot.material
            slot.material = material
    viewport.set_shading(context, type='MATERIAL')


def _restore(props) -> None:
    low = props.checker_low
    if low is not None:
        for slot, saved in zip(low.material_slots, props.checker_slots):
            slot.link = 'OBJECT'
            slot.material = saved.material
            slot.link = saved.link
        materials = low.data.materials
        if props.checker_added_slot and len(materials) == 1 and materials[0] is None:
            materials.clear()                           # pop() would leave an empty slot on the object
    props.checker_low = None
    props.checker_slots.clear()
    props.checker_added_slot = False


def apply(context) -> None:
    """Make the retopo look as `show_checker` says. Also after the UV map has changed."""
    from . import api
    props = settings(context).uv
    low, layer = find_low(context), api.uv_layer(context)
    if props.show_checker and layer:
        _show(context, props, low, layer)
        return
    if props.checker_low is None:
        return                                          # nothing of ours is on: leave the viewports alone
    _restore(props)
    viewport.restore_shading(context)
    for data in (bpy.data.materials, bpy.data.images):
        ours = data.get(CHECKER_NAME)
        if ours is not None and ours.users == 0:
            data.remove(ours)
