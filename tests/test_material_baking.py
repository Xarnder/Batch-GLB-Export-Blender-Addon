"""Real Cycles bakes and embedded-GLB checks; run with Blender in background mode."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_batch_glb_origin import snapshot, read_glb  # noqa: E402
import batch_glb_origin as addon  # noqa: E402
from batch_glb_origin import baking  # noqa: E402


def full_snapshot():
    state = snapshot()
    state['materials'] = tuple((m.as_pointer(), m.name, m.node_tree.as_pointer() if m.node_tree else None)
                               for m in bpy.data.materials)
    state['groups'] = tuple((g.as_pointer(), g.name, len(g.interface.items_tree)) for g in bpy.data.node_groups)
    trees = [m.node_tree for m in bpy.data.materials if m.node_tree] + list(bpy.data.node_groups)
    state['graphs'] = [
        (tree.as_pointer(), tree.nodes.active.as_pointer() if tree.nodes.active else None,
         [(node.as_pointer(), node.name, node.select,
           [(s.identifier, tuple(s.default_value) if hasattr(s.default_value, '__len__') else s.default_value)
            for s in node.inputs if hasattr(s, 'default_value')]) for node in tree.nodes],
         [(link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier)
          for link in tree.links]) for tree in trees
    ]
    state['images'] = tuple((i.as_pointer(), i.name) for i in bpy.data.images)
    state['uvs'] = [
        (mesh.as_pointer(), [
            (uv.name, uv.active_render, [tuple(loop.uv) for loop in uv.data]) for uv in mesh.uv_layers
        ]) for mesh in bpy.data.meshes
    ]
    state['render'] = (bpy.context.scene.render.engine, bpy.context.scene.cycles.device,
                       bpy.context.scene.cycles.samples, bpy.context.scene.render.bake.use_selected_to_active)
    return state


def png_pixels(data):
    """Decode exported RGB/RGBA PNGs independently of Blender's image API."""
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    offset = 8
    compressed = bytearray()
    while offset < len(data):
        length, kind = struct.unpack_from('>I4s', data, offset)
        chunk = data[offset + 8:offset + 8 + length]
        if kind == b'IHDR':
            width, height, bits, color, _, _, interlace = struct.unpack('>IIBBBBB', chunk)
            assert bits in (8, 16) and color in (2, 6) and interlace == 0
        elif kind == b'IDAT':
            compressed.extend(chunk)
        offset += length + 12
    channels = 4 if color == 6 else 3
    bpp = channels * (bits // 8)
    stride = width * bpp
    raw = zlib.decompress(compressed)
    rows = bytearray()
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        mode = raw[start]
        row = bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = row[i - bpp] if i >= bpp else 0
            above = previous[i]
            diagonal = previous[i - bpp] if i >= bpp else 0
            if mode == 1:
                predictor = left
            elif mode == 2:
                predictor = above
            elif mode == 3:
                predictor = (left + above) // 2
            elif mode == 4:
                p = left + above - diagonal
                a, b, c = abs(p - left), abs(p - above), abs(p - diagonal)
                predictor = left if a <= b and a <= c else above if b <= c else diagonal
            else:
                assert mode == 0
                predictor = 0
            row[i] = (row[i] + predictor) & 255
        rows.extend(row)
        previous = row
    return np.frombuffer(rows, dtype='u1' if bits == 8 else '>u2').reshape((-1, channels)) / (2 ** bits - 1)


def texture_pixels(document, binary, texture):
    image = document['images'][document['textures'][texture['index']]['source']]
    assert 'uri' not in image and image['mimeType'] == 'image/png'
    view = document['bufferViews'][image['bufferView']]
    start = view.get('byteOffset', 0)
    return png_pixels(binary[start:start + view['byteLength']])


def srgb_to_linear(values):
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


class MaterialBakingTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.temp = tempfile.TemporaryDirectory(prefix='batch-glb-bake-test-')
        self.folder = Path(self.temp.name)
        bpy.ops.mesh.primitive_cube_add(location=(4, 2, 1))
        self.obj = bpy.context.object
        self.obj.name = 'Procedural Asset'
        self.material = bpy.data.materials.new('Procedural Surface')
        if not self.material.use_nodes:
            self.material.use_nodes = True
        self.obj.data.materials.append(self.material)
        self.tree = self.material.node_tree
        self.bsdf = self.tree.nodes.get('Principled BSDF')

    def tearDown(self):
        self.temp.cleanup()

    def export(self, uv_mode='AUTO'):
        path = self.folder / 'asset.glb'
        addon._export_object(bpy.context, self.obj, path, baking.BakeOptions(64, 1, uv_mode))
        return read_glb(path)

    def test_multiple_materials_pbr_maps_and_cleanup(self):
        checker = self.tree.nodes.new('ShaderNodeTexChecker')
        checker.inputs['Color1'].default_value = (0.05, 0.1, 0.4, 1)
        checker.inputs['Color2'].default_value = (0.7, 0.35, 0.1, 1)
        self.tree.links.new(checker.outputs['Color'], self.bsdf.inputs['Base Color'])
        self.tree.links.new(checker.outputs['Fac'], self.bsdf.inputs['Roughness'])
        self.tree.links.new(checker.outputs['Fac'], self.bsdf.inputs['Metallic'])
        self.tree.links.new(checker.outputs['Fac'], self.bsdf.inputs['Alpha'])
        self.tree.links.new(checker.outputs['Color'], self.bsdf.inputs['Emission Color'])
        self.bsdf.inputs['Emission Strength'].default_value = 3.0
        noise = self.tree.nodes.new('ShaderNodeTexNoise')
        bump = self.tree.nodes.new('ShaderNodeBump')
        bump.inputs['Distance'].default_value = 0.1
        self.tree.links.new(noise.outputs['Fac'], bump.inputs['Height'])
        self.tree.links.new(bump.outputs['Normal'], self.bsdf.inputs['Normal'])
        second = bpy.data.materials.new('Second Material')
        if not second.use_nodes:
            second.use_nodes = True
        second.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value = (0.2, 0.6, 0.3, 1)
        self.obj.data.materials.append(second)
        for face in self.obj.data.polygons:
            face.material_index = face.index % 2
        bpy.context.view_layer.update()
        before = full_snapshot()
        document, binary = self.export()
        self.assertEqual(full_snapshot(), before)
        self.assertEqual(len(document['materials']), 2)
        first = next(m for m in document['materials'] if m['name'].startswith('Procedural'))
        pbr = first['pbrMetallicRoughness']
        base = texture_pixels(document, binary, pbr['baseColorTexture'])
        self.assertGreater(np.ptp(base[:, 0]), 0.3)
        self.assertGreater(np.ptp(base[:, 3]), 0.9)
        self.assertEqual(first['alphaMode'], 'BLEND')
        orm = texture_pixels(document, binary, pbr['metallicRoughnessTexture'])
        self.assertGreater(np.ptp(orm[:, 1]), 0.8)
        self.assertGreater(np.ptp(orm[:, 2]), 0.8)
        normal = texture_pixels(document, binary, first['normalTexture'])
        covered = normal[normal[:, 2] > 0.5]
        self.assertGreater(np.ptp(covered[:, 0]), 0.03)
        emission = texture_pixels(document, binary, first['emissiveTexture'])
        self.assertGreater(np.max(emission[:, :3]), 0.9)
        strength = first['extensions']['KHR_materials_emissive_strength']['emissiveStrength']
        self.assertAlmostEqual(float(srgb_to_linear(emission[:, :3]).max()) * strength, 2.1, delta=0.05)
        self.assertEqual(len(document['nodes']), 1)

    def test_world_position_baked_before_centering(self):
        parent = bpy.data.objects.new('Transform Parent', None)
        bpy.context.collection.objects.link(parent)
        parent.location = (1, 1, 1)
        parent.rotation_euler = (0.1, 0.2, 0.1)
        parent.scale = (1.2, 0.8, 1.5)
        self.obj.rotation_euler = (0.2, 0.1, 0.4)
        self.obj.parent = parent
        geometry = self.tree.nodes.new('ShaderNodeNewGeometry')
        scale = self.tree.nodes.new('ShaderNodeVectorMath')
        scale.operation = 'SCALE'
        scale.inputs['Scale'].default_value = 0.1
        self.tree.links.new(geometry.outputs['Position'], scale.inputs[0])
        self.tree.links.new(scale.outputs['Vector'], self.bsdf.inputs['Base Color'])
        bpy.context.view_layer.update()
        coordinates = [self.obj.matrix_world @ vertex.co * 0.1 for vertex in self.obj.data.vertices]
        expected_min = np.min(coordinates, axis=0)
        expected_max = np.max(coordinates, axis=0)
        before = full_snapshot()
        document, binary = self.export()
        self.assertEqual(full_snapshot(), before)
        image = texture_pixels(document, binary, document['materials'][0]['pbrMetallicRoughness']['baseColorTexture'])
        linear = srgb_to_linear(image[:, :3])
        covered = linear[linear[:, 0] > 0.05]
        self.assertTrue(np.all(covered.min(axis=0) > expected_min - 0.02))
        self.assertTrue(np.all(covered.max(axis=0) < expected_max + 0.02))
        self.assertTrue(np.allclose(covered.max(axis=0), expected_max, atol=0.05))

    def test_automatic_uvs_preserve_source_texture_coordinates(self):
        for loop in self.obj.data.uv_layers.active.data:
            loop.uv = (0.25, 0.5)
        coords = self.tree.nodes.new('ShaderNodeTexCoord')
        self.tree.links.new(coords.outputs['UV'], self.bsdf.inputs['Base Color'])
        bpy.context.view_layer.update()
        before = full_snapshot()
        document, binary = self.export()
        self.assertEqual(full_snapshot(), before)
        image = texture_pixels(document, binary, document['materials'][0]['pbrMetallicRoughness']['baseColorTexture'])
        linear = srgb_to_linear(image[:, :3])
        covered = linear[linear[:, 1] > 0.1]
        self.assertTrue(np.allclose(covered[:, 0], 0.25, atol=0.015))
        self.assertTrue(np.allclose(covered[:, 1], 0.5, atol=0.015))

    def test_principled_inside_nested_node_groups(self):
        outer = bpy.data.node_groups.new('Outer Original', 'ShaderNodeTree')
        outer.interface.new_socket(name='Surface', in_out='OUTPUT', socket_type='NodeSocketShader')
        inner = bpy.data.node_groups.new('Inner Original', 'ShaderNodeTree')
        inner.interface.new_socket(name='Surface', in_out='OUTPUT', socket_type='NodeSocketShader')
        bsdf = inner.nodes.new('ShaderNodeBsdfPrincipled')
        checker = inner.nodes.new('ShaderNodeTexChecker')
        inner.links.new(checker.outputs['Color'], bsdf.inputs['Base Color'])
        output = inner.nodes.new('NodeGroupOutput')
        inner.links.new(bsdf.outputs['BSDF'], output.inputs['Surface'])
        group = outer.nodes.new('ShaderNodeGroup')
        group.node_tree = inner
        output = outer.nodes.new('NodeGroupOutput')
        outer.links.new(group.outputs['Surface'], output.inputs['Surface'])
        group = self.tree.nodes.new('ShaderNodeGroup')
        group.node_tree = outer
        self.tree.links.new(group.outputs['Surface'], self.tree.nodes.get('Material Output').inputs['Surface'])
        bpy.context.view_layer.update()
        before = full_snapshot()
        document, binary = self.export()
        self.assertEqual(full_snapshot(), before)
        image = texture_pixels(document, binary, document['materials'][0]['pbrMetallicRoughness']['baseColorTexture'])
        self.assertGreater(np.ptp(image[:, 0]), 0.3)

    def test_failure_cleans_up_all_bake_data(self):
        bpy.context.view_layer.update()
        before = full_snapshot()
        with patch.object(baking, '_run_bake', side_effect=RuntimeError('Intentional bake failure')):
            with self.assertRaisesRegex(RuntimeError, 'Intentional bake failure'):
                self.export()
        self.assertEqual(full_snapshot(), before)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_batch_toggle_bakes_shared_materials_per_object_without_source_uvs(self):
        for uv in list(self.obj.data.uv_layers):
            self.obj.data.uv_layers.remove(uv)
        self.obj.data.update()
        geometry = self.tree.nodes.new('ShaderNodeNewGeometry')
        scale = self.tree.nodes.new('ShaderNodeVectorMath')
        scale.operation = 'SCALE'
        scale.inputs['Scale'].default_value = 0.1
        self.tree.links.new(geometry.outputs['Position'], scale.inputs[0])
        self.tree.links.new(scale.outputs['Vector'], self.bsdf.inputs['Base Color'])
        second = bpy.data.objects.new('Second Asset', self.obj.data)
        bpy.context.collection.objects.link(second)
        second.location = (7, 2, 1)
        second.select_set(True)
        bpy.context.view_layer.update()
        before = full_snapshot()
        result = bpy.ops.export_scene.batch_glb_origin(
            directory=str(self.folder), bake_materials=True,
            bake_resolution='256', bake_samples=1, bake_uv_mode='AUTO',
        )
        self.assertEqual(result, {'FINISHED'})
        self.assertEqual(full_snapshot(), before)
        self.assertTrue(bpy.context.scene.batch_glb_origin.bake_materials)
        means = []
        for name in ('Procedural Asset', 'Second Asset'):
            document, binary = read_glb(self.folder / (name + '.glb'))
            texture = document['materials'][0]['pbrMetallicRoughness']['baseColorTexture']
            image = texture_pixels(document, binary, texture)
            linear = srgb_to_linear(image[:, :3])
            means.append(float(linear[linear[:, 0] > 0.1, 0].mean()))
        self.assertAlmostEqual(means[1] - means[0], 0.3, delta=0.02)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_unsupported_shader_and_missing_uv_reported(self):
        diffuse = self.tree.nodes.new('ShaderNodeBsdfDiffuse')
        self.tree.links.new(diffuse.outputs[0], self.tree.nodes.get('Material Output').inputs['Surface'])
        bpy.context.view_layer.update()
        before = full_snapshot()
        with self.assertRaisesRegex(ValueError, 'Principled BSDF'):
            self.export()
        self.assertEqual(full_snapshot(), before)
        self.tree.links.new(self.bsdf.outputs[0], self.tree.nodes.get('Material Output').inputs['Surface'])
        for uv in list(self.obj.data.uv_layers):
            self.obj.data.uv_layers.remove(uv)
        self.obj.data.update()
        bpy.context.view_layer.update()
        before = full_snapshot()
        with self.assertRaisesRegex(ValueError, 'No UV map'):
            self.export('EXISTING')
        self.assertEqual(full_snapshot(), before)


if __name__ == '__main__':
    addon.register()
    try:
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(MaterialBakingTests))
        if not result.wasSuccessful():
            raise RuntimeError('Material baking tests failed')
    finally:
        addon.unregister()
