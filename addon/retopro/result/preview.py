# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the preview of the baked maps on the low-res: one material, and a subdivision for real displacement."""
from __future__ import annotations

import os

import bpy

from ..bake import api as bake_api
from ..core import mesh_bridge
from ..core.constants import KEY_PREVIEW, PREVIEW_MODIFIER_NAME, PREVIEW_SUFFIX
from ..core.scene import find_low, remove_preview_modifier, settings
from ..source import api as source_api

MAP_LABELS = {'NORMAL': "Normal", 'HEIGHT': "Height", 'AO': "Ambient occlusion", 'COLOR': "Colour"}
MISSING, UNREADABLE = "is missing", "cannot be read"        # follows "Normal map file"
MAX_FACES = 2_000_000
_KEY_NODE = "retopro_node"              # custom property on the nodes that belong to us: their part in the material

_problems: tuple[str, dict[str, str]] = ('', {})     # (bake_json, map type -> what is wrong with its file), last check


def current_low(context):
    """The low-res on this screen, also when the user has deleted the source: our modifier must still come off."""
    source = source_api.get_source(context) or settings(context).source.object
    return find_low(context, source) if source is not None else None


# --------------------------------------------------------------------------------------------- maps

def check_files(context) -> dict[str, str]:
    """Baked maps whose file cannot be used: map type -> MISSING or UNREADABLE. Reads the disk and remembers the
    answer for `file_problems`."""
    global _problems
    low = find_low(context)
    found = dict.fromkeys(bake_api.missing_files(context), MISSING)
    for kind in (bake_api.last_bake(context) or {'maps': ()})['maps']:
        if kind not in found and not _readable(bake_api.map_info(context, kind)['file']):
            found[kind] = UNREADABLE
    _problems = (low.retopro.bake_json if low is not None else '', found)
    return found


def file_problems(context) -> dict[str, str]:
    """The last answer of `check_files`, as long as it is about the present bake. For draw."""
    low = find_low(context)
    return _problems[1] if low is not None and low.retopro.bake_json == _problems[0] else {}


def _readable(path: str) -> bool:
    """Whether the file is an image. Reads only its header, because maps can be large."""
    import OpenImageIO as oiio
    file = oiio.ImageInput.open(path)
    if file is None:
        oiio.geterror()                                 # else it is printed when Blender quits
        return False
    file.close()
    return True


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _image(entry: dict):
    """The image of a map, loaded when necessary, or None when it can no longer be read."""
    path = entry['file']
    on_disk = os.path.isfile(path) and _readable(path)
    image = next((i for i in bpy.data.images if i.library is None and i.source == 'FILE' and i.filepath
                  and _same_path(bpy.path.abspath(i.filepath), path)), None)
    if not on_disk and (image is None or image.packed_file is None):
        return None                                     # Blender would paint the whole mesh magenta
    if image is None:
        try:
            image = bpy.data.images.load(path)
        except RuntimeError:
            return None
        image.name = entry.get('image') or image.name
    elif on_disk and not image.has_data and image.packed_file is None:
        image.reload()                                  # the file may have been missing the last time
    space = entry.get('colorspace')
    if space:
        mesh_bridge.set_colorspace(image, space)
    return image


def _images(context) -> dict:
    manifest = bake_api.last_bake(context)
    found = {kind: _image(bake_api.map_info(context, kind)) for kind in MAP_LABELS
             if manifest and kind in manifest['maps']}
    return {kind: image for kind, image in found.items() if image is not None}


# ----------------------------------------------------------------------------------------- material

def _new_material(low):
    name = low.name + PREVIEW_SUFFIX
    material = bpy.data.materials.get((name, None))
    if material is None or material.users or not material.get(KEY_PREVIEW):     # else left over from a regenerated low
        material = bpy.data.materials.new(name)
        material[KEY_PREVIEW] = True
    if material.node_tree is None:
        material.use_nodes = True                       # deprecated, and only needed when there is no tree yet
    return material


def is_shown(low) -> bool:
    """True when the preview material is on `low`. Cheap, for draw."""
    return any(s.material is not None and s.material.get(KEY_PREVIEW) for s in low.material_slots)


def _shared(low, material) -> bool:
    """True when something else than `low` uses the material too, for example a backup copy made with Shift-D."""
    own = sum(m == material for m in low.data.materials)
    own += sum(s.link == 'OBJECT' and s.material == material for s in low.material_slots)
    return material.users - material.use_fake_user > own


def _preview_material(low, replace: bool):
    """The preview material in the slots of `low`. None when the user has put other materials there, unless
    `replace` is set."""
    slots = low.material_slots
    old = next((s.material for s in slots if s.material is not None and s.material.get(KEY_PREVIEW)), None)
    if old is not None:
        targets = [s for s in slots if s.material == old]
    elif replace or not any(s.material for s in slots):
        targets = list(slots)
    else:
        return None
    material = old
    if old is None:
        material = _new_material(low)
    elif old.library is not None or _shared(low, old):
        material = old.copy()                           # the copy belongs to the user, so leave its look alone
        material.name = low.name + PREVIEW_SUFFIX
    if not targets:
        low.data.materials.append(material)
    for slot in targets:
        if slot.material == material:
            continue
        if slot.material is not None and not slot.material.get(KEY_PREVIEW):
            if slot.link == 'OBJECT':
                slot.material.use_fake_user = True      # nothing else might keep the user's material in the file
            slot.link = 'OBJECT'                        # the mesh keeps the user's material
        slot.material = material
    return material


class _Tree:
    """The nodes of the preview. Ours are recognised by a custom property, the others by their type."""

    def __init__(self, tree):
        self.tree = tree
        self.used = set()

    def own(self, part: str, node_type: str, x: float, y: float):
        """Our node with this part, new when there is none yet. Anything the user has set on it stays."""
        self.used.add(part)
        node = next((n for n in self.tree.nodes if n.get(_KEY_NODE) == part and n.bl_idname == node_type), None)
        if node is None:
            node = self.tree.nodes.new(node_type)
            node[_KEY_NODE] = part
            node.location = x, y
        return node

    def drop_unused(self) -> None:
        seen = set()
        for node in list(self.tree.nodes):
            part = node.get(_KEY_NODE)
            if part is not None and (part not in self.used or part in seen):
                self.tree.nodes.remove(node)
            else:
                seen.add(part)

    def shader(self):
        """The Principled BSDF and the output, wherever the user has moved them."""
        nodes = self.tree.nodes
        output = self.tree.get_output_node('ALL') or nodes.new('ShaderNodeOutputMaterial')
        surface = output.inputs['Surface']
        linked = surface.links[0].from_node if surface.links else None
        if linked is not None and linked.type == 'BSDF_PRINCIPLED':
            return linked, output
        principled = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if principled is None:
            principled = nodes.new('ShaderNodeBsdfPrincipled')
        self.link(principled.outputs['BSDF'], surface)
        return principled, output

    def link(self, source, target) -> None:
        """Make `source` the only thing connected to `target`; None disconnects it."""
        if source is not None and any(k.from_socket == source for k in target.links):
            return
        for link in list(target.links):
            self.tree.links.remove(link)
        if source is not None:
            self.tree.links.new(source, target)


def _socket(sockets, identifier: str):
    return next(s for s in sockets if s.identifier == identifier)       # the Mix node has several with one name


def _build(context, low, material, images: dict, mode: str) -> None:
    props = settings(context).result
    tree = _Tree(material.node_tree)
    principled, output = tree.shader()
    manifest = bake_api.last_bake(context) or {}
    layer = manifest.get('uv_layer') or ''
    layer = layer if layer in low.data.uv_layers else ''            # '' is the map that is active for rendering
    colors = {}
    if images:
        # Without this node the images would follow the active map, which need not be the one that was baked.
        uv = tree.own('UV', 'ShaderNodeUVMap', -1100, 0)
        uv.uv_map = layer
    for row, (kind, image) in enumerate(images.items()):
        node = tree.own(kind, 'ShaderNodeTexImage', -850, 450 - 300 * row)
        node.image = image
        tree.link(uv.outputs['UV'], node.inputs['Vector'])
        colors[kind] = node.outputs['Color']

    normal = displacement = None
    if 'NORMAL' in images:
        node = tree.own('NORMAL_MAP', 'ShaderNodeNormalMap', -300, -250)
        node.space = 'TANGENT'
        node.uv_map = layer
        node.convention = bake_api.map_info(context, 'NORMAL').get('convention', 'OPENGL')
        tree.link(colors['NORMAL'], node.inputs['Color'])
        normal = node.outputs['Normal']
    if 'HEIGHT' in images:
        entry = bake_api.map_info(context, 'HEIGHT')
        node = tree.own('DISPLACEMENT', 'ShaderNodeDisplacement', 50, -350)
        node.inputs['Midlevel'].default_value = entry.get('midlevel', 0.0)
        # The map holds world distances as they were at the bake, and OBJECT space multiplies by the scale that the
        # retopo has when it is rendered. Dividing by its scale at the bake makes both right: a retopo that was
        # scaled before the bake, and one that was scaled together with the source afterwards. A map that was baked
        # after another one and kept has the scale of its own bake.
        scale = entry.get('scale', 1.0) / (entry.get('low_scale') or manifest.get('low_scale') or 1.0)
        node.space = 'OBJECT'
        if not entry.get('low_even', manifest.get('low_even', True)):
            # Baked on a retopo that was stretched: OBJECT space would stretch the distances and tilt the directions.
            # WORLD space takes them as they are, so a scale that was changed since has to be put in here.
            node.space = 'WORLD'
            scale *= bake_api.world_scale(low)[0]
        node.inputs['Scale'].default_value = scale
        tree.link(colors['HEIGHT'], node.inputs['Height'])
        displacement = node.outputs['Displacement']

    base = colors.get('COLOR') if props.use_color else None
    if 'AO' in images:
        node = tree.own('MIX', 'ShaderNodeMix', -300, 150)
        node.data_type = 'RGBA'
        node.blend_type = 'MULTIPLY'
        _socket(node.inputs, 'Factor_Float').default_value = 1.0
        _socket(node.inputs, 'A_Color').default_value = principled.inputs['Base Color'].default_value
        tree.link(base, _socket(node.inputs, 'A_Color'))
        tree.link(colors['AO'], _socket(node.inputs, 'B_Color'))
        if props.use_ao:
            base = _socket(node.outputs, 'Result_Color')

    # Both together would count the detail twice.
    tree.link(base, principled.inputs['Base Color'])
    tree.link(normal if mode == 'NORMAL' else None, principled.inputs['Normal'])
    tree.link(displacement if mode == 'DISPLACEMENT' else None, output.inputs['Displacement'])
    material.displacement_method = 'DISPLACEMENT' if mode == 'DISPLACEMENT' and displacement is not None else 'BUMP'
    tree.drop_unused()


# ------------------------------------------------------------------------------------- displacement

def displacement_level(corners: int, wanted: int) -> int:
    """The largest level up to `wanted` that stays below MAX_FACES. Four corners count as one quad."""
    level = max(wanted, 0)
    while level > 0 and corners * 4 ** (level - 1) > MAX_FACES:
        level -= 1
    return level


def _subdivide(context, low, wanted: int) -> None:
    corners = len(low.data.loops)
    if any(m.show_viewport for m in low.modifiers):     # the user's own modifiers come first
        depsgraph = context.evaluated_depsgraph_get()
        corners = len(low.evaluated_get(depsgraph).data.loops)
    level = displacement_level(corners, wanted)
    if level:
        modifier = low.modifiers.new(PREVIEW_MODIFIER_NAME, 'SUBSURF')
        modifier.subdivision_type = 'SIMPLE'            # Catmull-Clark would change the surface
        modifier.uv_smooth = 'NONE'
        modifier.levels = modifier.render_levels = level


# --------------------------------------------------------------------------------------------- both

def apply(context, *, replace: bool = False) -> bool:
    """Bring material and modifier in line with the settings. Reads the disk: for operators, enter and updates.

    Returns False when nothing can be shown: there is no low-res, or it has a material of the user's own and
    `replace` is off."""
    low = find_low(context)
    if low is None:
        return False
    remove_preview_modifier(low)
    material = _preview_material(low, replace)
    if material is None:
        return False
    props = settings(context).result
    images = _images(context)
    _build(context, low, material, images, props.preview_mode)
    if props.preview_mode == 'DISPLACEMENT' and 'HEIGHT' in images:
        _subdivide(context, low, props.displacement_levels)
    return True


def on_change(self, context) -> None:
    """Update callback of the settings. On the other screens the change waits until Done is entered."""
    if self.id_data == context.scene and settings(context).wizard.step == 'DONE':
        apply(context)
