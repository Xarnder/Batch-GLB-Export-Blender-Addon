# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake temporary material copies to portable glTF PBR textures with Cycles."""

from dataclasses import dataclass
import math

import bpy
import numpy as np


COLOR_CHANNELS = {'Base Color', 'Emission Color', 'Specular Tint'}
CHANNELS = (
    'Base Color', 'Metallic', 'Roughness', 'Alpha', 'Emission Color',
    'Transmission Weight', 'Coat Weight', 'Coat Roughness',
    'Specular IOR Level', 'Specular Tint', 'Anisotropic', 'Anisotropic Rotation',
)


@dataclass(frozen=True)
class BakeOptions:
    resolution: int = 1024
    samples: int = 16
    uv_mode: str = 'AUTO'


class BakeResources:
    """Own every datablock we create, including ones created before a failure."""

    def __init__(self):
        self.materials = []
        self.groups = []
        self.images = []

    def cleanup(self):
        for material in reversed(self.materials):
            bpy.data.materials.remove(material, do_unlink=True)
        for group in self.groups:
            bpy.data.node_groups.remove(group, do_unlink=True)
        for image in self.images:
            bpy.data.images.remove(image, do_unlink=True)

    def copy_groups(self, tree):
        for node in tree.nodes:
            if node.type == 'GROUP' and node.node_tree is not None:
                group = node.node_tree.copy()
                self.groups.append(group)
                node.node_tree = group
                group.animation_data_clear()
                self.copy_groups(group)

    def image(self, name, resolution, color=False, hdr=False):
        # Only emission needs values above 1. Keep other maps at export precision
        # so objects with many materials do not retain large float buffers.
        image = bpy.data.images.new(name, width=resolution, height=resolution, alpha=True, float_buffer=hdr)
        self.images.append(image)
        image.colorspace_settings.name = 'sRGB' if color else 'Non-Color'
        image.generated_color = (0.0, 0.0, 0.0, 1.0)
        image.file_format = 'PNG'
        image.alpha_mode = 'STRAIGHT'
        return image


def _socket_by_id(sockets, identifier):
    return next(socket for socket in sockets if socket.identifier == identifier)


def _group_output(tree):
    return next(node for node in tree.nodes if node.type == 'GROUP_OUTPUT' and node.is_active_output)


def _principled(input_socket, path=()):
    """Follow the active surface through reroutes and nested shader groups."""
    if not input_socket.is_linked:
        raise ValueError('Material Surface is not connected to a Principled BSDF')
    socket = input_socket.links[0].from_socket
    node = socket.node
    if node.mute:
        bypass = next((link.from_socket for link in node.internal_links if link.to_socket == socket), None)
        if bypass is not None:
            return _principled(bypass, path)
    if node.type == 'REROUTE':
        return _principled(node.inputs[0], path)
    if node.type == 'GROUP':
        output = _group_output(node.node_tree)
        return _principled(_socket_by_id(output.inputs, socket.identifier), (*path, node))
    if node.type == 'GROUP_INPUT' and path:
        return _principled(_socket_by_id(path[-1].inputs, socket.identifier), path[:-1])
    if node.type != 'BSDF_PRINCIPLED':
        raise ValueError(
            f'Baking needs a Principled BSDF surface (node groups are supported); found {node.bl_label}'
        )
    return node, path


def _expose(socket, path):
    """Bring a signal inside copied node groups to the material's root tree."""
    for group_node in reversed(path):
        tree = group_node.node_tree
        socket_type = {'RGBA': 'NodeSocketColor', 'VECTOR': 'NodeSocketVector'}.get(socket.type, 'NodeSocketFloat')
        interface = tree.interface.new_socket(name='Batch GLB Bake', in_out='OUTPUT', socket_type=socket_type)
        output = _group_output(tree)
        tree.links.new(socket, _socket_by_id(output.inputs, interface.identifier))
        socket = _socket_by_id(group_node.outputs, interface.identifier)
    return socket


@dataclass
class Signal:
    value: object
    socket: object = None

    @classmethod
    def from_input(cls, socket, path):
        value = socket.default_value
        if hasattr(value, '__len__'):
            value = tuple(value)
        return cls(value, _expose(socket.links[0].from_socket, path) if socket.is_linked else None)

    def connect(self, tree, target):
        if self.socket is not None:
            tree.links.new(self.socket, target)
        elif target.type == 'RGBA' and isinstance(self.value, (int, float)):
            target.default_value = (self.value, self.value, self.value, 1.0)
        else:
            target.default_value = self.value


class MaterialBake:
    def __init__(self, source, resources):
        self.original = source
        self.material = source.copy() if source is not None else bpy.data.materials.new('Default_Bake')
        resources.materials.append(self.material)
        self.material.name += '_Bake'
        if not self.material.use_nodes:
            self.material.use_nodes = True
            bsdf = self.material.node_tree.nodes.get('Principled BSDF')
            bsdf.inputs['Base Color'].default_value = self.material.diffuse_color
            bsdf.inputs['Roughness'].default_value = self.material.roughness
            bsdf.inputs['Metallic'].default_value = self.material.metallic
        self.material.animation_data_clear()
        self.tree = self.material.node_tree
        self.tree.animation_data_clear()
        resources.copy_groups(self.tree)
        self.output = self.tree.get_output_node('CYCLES')
        if self.output is None:
            raise ValueError('Material has no active Cycles output')
        self.bsdf, path = _principled(self.output.inputs['Surface'])
        self.surface = self.output.inputs['Surface'].links[0].from_socket
        self.defaults = {
            socket.name: tuple(socket.default_value) if hasattr(socket.default_value, '__len__')
            else socket.default_value
            for socket in self.bsdf.inputs if hasattr(socket, 'default_value')
        }
        self.signals = {name: Signal.from_input(self.bsdf.inputs[name], path) for name in CHANNELS}
        self.emission_strength = Signal.from_input(self.bsdf.inputs['Emission Strength'], path)
        self.has_normal = self.bsdf.inputs['Normal'].is_linked
        self.has_coat_normal = self.bsdf.inputs['Coat Normal'].is_linked
        self.coat_normal = Signal.from_input(self.bsdf.inputs['Coat Normal'], path)
        if self.output.inputs['Displacement'].is_linked:
            raise ValueError('Apply displacement to geometry or use a Bump node before baking')
        unsupported = [
            socket.name for socket in self.bsdf.inputs
            if socket.is_linked and socket.name not in CHANNELS
            and socket.name not in {'Normal', 'Coat Normal', 'Emission Strength'}
        ]
        if unsupported:
            raise ValueError('Cannot bake these Principled inputs to glTF: ' + ', '.join(unsupported))

        self.emission = self.tree.nodes.new('ShaderNodeEmission')
        self.emission.inputs['Strength'].default_value = 1.0
        self.target = self.tree.nodes.new('ShaderNodeTexImage')
        self.maps = {}
        self.strength = 1.0

    def needs(self, channel):
        if channel == 'Normal':
            return self.has_normal
        if channel == 'Coat Normal':
            return self.has_coat_normal
        if channel == 'Base Color':
            return True
        if channel == 'Emission Color':
            return self.signals[channel].socket is not None or self.emission_strength.socket is not None
        return self.signals[channel].socket is not None

    def prepare(self, channel, image):
        self.maps[channel] = image
        self.target.image = image
        for node in self.tree.nodes:
            node.select = False
        self.target.select = True
        self.tree.nodes.active = self.target
        if channel in {'Normal', 'Coat Normal'}:
            self.tree.links.new(self.surface, self.output.inputs['Surface'])
            if channel == 'Coat Normal':
                # Bake this lobe's tangent-space normal using a temporary surface.
                surface = self.tree.nodes.new('ShaderNodeBsdfPrincipled')
                self.coat_normal.connect(self.tree, surface.inputs['Normal'])
                self.tree.links.new(surface.outputs['BSDF'], self.output.inputs['Surface'])
            return
        for link in list(self.emission.inputs['Color'].links):
            self.tree.links.remove(link)
        signal = self.signals[channel]
        if channel == 'Emission Color':
            multiply = self.tree.nodes.new('ShaderNodeMixRGB')
            multiply.blend_type = 'MULTIPLY'
            multiply.inputs[0].default_value = 1.0
            signal.connect(self.tree, multiply.inputs[1])
            self.emission_strength.connect(self.tree, multiply.inputs[2])
            self.tree.links.new(multiply.outputs[0], self.emission.inputs['Color'])
        else:
            signal.connect(self.tree, self.emission.inputs['Color'])
        self.tree.links.new(self.emission.outputs[0], self.output.inputs['Surface'])

    def finish(self, resources, uv_name):
        material = bpy.data.materials.new((self.original.name if self.original else 'Default') + '_Baked')
        resources.materials.append(material)
        if not material.use_nodes:
            material.use_nodes = True
        if self.original is not None:
            material.use_backface_culling = self.original.use_backface_culling
        tree = material.node_tree
        bsdf = tree.nodes.get('Principled BSDF')
        for name, value in self.defaults.items():
            if name in bsdf.inputs:
                bsdf.inputs[name].default_value = value

        base = self.maps['Base Color']
        pixels = np.empty(len(base.pixels), dtype=np.float32)
        base.pixels.foreach_get(pixels)
        pixels = pixels.reshape((-1, 4))
        if self.needs('Alpha'):
            alpha = np.empty(len(self.maps['Alpha'].pixels), dtype=np.float32)
            self.maps['Alpha'].pixels.foreach_get(alpha)
            pixels[:, 3] = np.clip(alpha.reshape((-1, 4))[:, 0], 0.0, 1.0)
        else:
            pixels[:, 3] = 1.0
        base.pixels.foreach_set(pixels.ravel())
        base.update()

        if self.needs('Emission Color'):
            emission = self.maps['Emission Color']
            values = np.empty(len(emission.pixels), dtype=np.float32)
            emission.pixels.foreach_get(values)
            values = values.reshape((-1, 4))
            # Cycles writes the target image's color space, including for float
            # buffers. Normalize radiance in linear space, then store sRGB again.
            rgb = np.maximum(values[:, :3], 0.0)
            values[:, :3] = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
            self.strength = max(1.0, float(np.max(values[:, :3])))
            rgb = values[:, :3] / self.strength
            values[:, :3] = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1.0 / 2.4) - 0.055)
            emission.pixels.foreach_set(values.ravel())
            emission.update()
            bsdf.inputs['Emission Strength'].default_value = self.strength

        uv = tree.nodes.new('ShaderNodeUVMap')
        uv.uv_map = uv_name
        for name, image in self.maps.items():
            if name == 'Alpha' or not self.needs(name):
                continue
            texture = tree.nodes.new('ShaderNodeTexImage')
            texture.name = name
            texture.label = name
            texture.image = image
            tree.links.new(uv.outputs['UV'], texture.inputs['Vector'])
            if name in {'Normal', 'Coat Normal'}:
                normal = tree.nodes.new('ShaderNodeNormalMap')
                normal.uv_map = uv_name
                tree.links.new(texture.outputs['Color'], normal.inputs['Color'])
                tree.links.new(normal.outputs['Normal'], bsdf.inputs[name])
            else:
                tree.links.new(texture.outputs['Color'], bsdf.inputs[name])
                if name == 'Base Color' and self.needs('Alpha'):
                    tree.links.new(texture.outputs['Alpha'], bsdf.inputs['Alpha'])
        if self.needs('Alpha') or self.defaults['Alpha'] < 1.0:
            material.surface_render_method = 'DITHERED'
        return material


def _prepare_uvs(obj, options):
    mesh = obj.data
    original_uv = next((layer for layer in mesh.uv_layers if layer.active_render), mesh.uv_layers.active)
    original_uv_name = original_uv.name if original_uv is not None else None
    if options.uv_mode == 'EXISTING':
        if original_uv is None:
            raise ValueError('No UV map: choose Automatic UVs in the bake settings')
        return original_uv.name
    if len(mesh.uv_layers) >= 8:
        raise ValueError('All 8 UV maps are in use; choose Existing UVs or remove an unused map')
    target = mesh.uv_layers.new(name='BatchGLB_Bake')
    target_name = target.name
    mesh.uv_layers.active = target
    try:
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.03, scale_to_bounds=True)
    finally:
        if obj.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
    # A source Image Texture without a Vector link must still read its old UVs.
    # Entering edit mode invalidates RNA references to UV layers; use saved names.
    if original_uv_name is not None:
        mesh.uv_layers[original_uv_name].active_render = True
    return target_name


def _run_bake(channel, uv_name, resolution):
    result = bpy.ops.object.bake(
        'EXEC_DEFAULT', type='NORMAL' if channel in {'Normal', 'Coat Normal'} else 'EMIT',
        use_selected_to_active=False, use_clear=True, uv_layer=uv_name,
        normal_space='TANGENT', margin=max(2, min(32, resolution // 128)), margin_type='EXTEND',
    )
    if 'FINISHED' not in result:
        raise RuntimeError(f'Cycles cancelled the {channel} bake')


def bake_materials(context, obj, options, resources):
    """Called in an isolated scene, with only the temporary object selected."""
    scene = context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = options.samples
    scene.cycles.use_denoising = False
    scene.render.bake.use_selected_to_active = False
    scene.render.bake.target = 'IMAGE_TEXTURES'
    uv_name = _prepare_uvs(obj, options)
    mesh = obj.data
    indices = sorted({polygon.material_index for polygon in mesh.polygons})
    sources = [mesh.materials[i] if i < len(mesh.materials) else None for i in indices]
    plans = []
    by_source = {}
    remap = {}
    for index, source in zip(indices, sources):
        key = source.as_pointer() if source is not None else None
        if key not in by_source:
            try:
                plan = MaterialBake(source, resources)
            except ValueError as exc:
                raise ValueError(f'{source.name if source else "Default material"}: {exc}') from exc
            by_source[key] = len(plans)
            plans.append(plan)
        remap[index] = by_source[key]
    polygon_indices = [remap[polygon.material_index] for polygon in mesh.polygons]
    mesh.materials.clear()
    for plan in plans:
        mesh.materials.append(plan.material)
    for polygon, index in zip(mesh.polygons, polygon_indices):
        polygon.material_index = index

    # Normal passes run with the original shader before routing scalar/color signals.
    for channel in ('Normal', 'Coat Normal', *CHANNELS):
        if not any(plan.needs(channel) for plan in plans):
            continue
        for plan in plans:
            image = resources.image(f'{obj.name}_{plan.material.name}_{channel}', options.resolution,
                                    color=channel in COLOR_CHANNELS, hdr=channel == 'Emission Color')
            plan.prepare(channel, image)
        context.view_layer.update()
        _run_bake(channel, uv_name, options.resolution)

    for i, plan in enumerate(plans):
        mesh.materials[i] = plan.finish(resources, uv_name)
    mesh.uv_layers[uv_name].active_render = True
    mesh.uv_layers.active = mesh.uv_layers[uv_name]
