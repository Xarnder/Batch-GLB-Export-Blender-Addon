"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""

import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import batch_glb_origin as addon  # noqa: E402


def read_glb(path):
    data = path.read_bytes()
    magic, version, length = struct.unpack_from('<4sII', data)
    assert (magic, version, length) == (b'glTF', 2, len(data))
    offset = 12
    document = None
    binary = b''
    while offset < length:
        size, kind = struct.unpack_from('<I4s', data, offset)
        chunk = data[offset + 8:offset + 8 + size]
        if kind == b'JSON':
            document = json.loads(chunk)
        elif kind == b'BIN\x00':
            binary = chunk
        offset += 8 + size
    return document, binary


def accessor(document, binary, index):
    item = document['accessors'][index]
    view = document['bufferViews'][item['bufferView']]
    fmt = {5121: 'B', 5123: 'H', 5125: 'I', 5126: 'f'}[item['componentType']]
    count = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[item['type']]
    item_format = '<' + fmt * count
    stride = view.get('byteStride', struct.calcsize(item_format))
    start = view.get('byteOffset', 0) + item.get('byteOffset', 0)
    return [struct.unpack_from(item_format, binary, start + i * stride) for i in range(item['count'])]


def snapshot():
    return {
        'objects': {
            obj.as_pointer(): (
                obj.name, obj.data.as_pointer() if obj.data else None,
                tuple(tuple(row) for row in obj.matrix_world),
                tuple(tuple(row) for row in obj.matrix_basis),
                obj.parent.as_pointer() if obj.parent else None,
                tuple((m.name, m.type, m.show_viewport) for m in obj.modifiers),
                tuple((c.name, c.type, c.mute, c.influence) for c in obj.constraints),
                tuple((s.link, s.material.as_pointer() if s.material else None) for s in obj.material_slots),
                tuple(c.name for c in obj.users_collection),
                obj.hide_viewport, obj.hide_render,
            ) for obj in bpy.data.objects
        },
        'meshes': {
            mesh.as_pointer(): (
                mesh.name, tuple(tuple(v.co) for v in mesh.vertices),
                tuple(tuple(p.vertices) for p in mesh.polygons),
            ) for mesh in bpy.data.meshes
        },
        'scenes': tuple(scene.as_pointer() for scene in bpy.data.scenes),
        'collections': tuple(c.as_pointer() for c in bpy.data.collections),
        'scene': bpy.context.scene.as_pointer(),
        'view_layer': bpy.context.view_layer.as_pointer(),
        'active': bpy.context.view_layer.objects.active,
        'selected': {obj.name for obj in bpy.context.selected_objects},
        'cursor': tuple(bpy.context.scene.cursor.location),
        'frame': (bpy.context.scene.frame_current, bpy.context.scene.frame_subframe),
        'mode': bpy.context.mode,
    }


def expected_positions(obj):
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    try:
        # Curve Object.bound_box can describe the spline rather than its bevel.
        minimum = Vector(tuple(min(v.co[axis] for v in mesh.vertices) for axis in range(3)))
        maximum = Vector(tuple(max(v.co[axis] for v in mesh.vertices) for axis in range(3)))
        center = (minimum + maximum) / 2.0
        points = [evaluated.matrix_world.to_3x3() @ (v.co - center) for v in mesh.vertices]
        return {(v.x, v.z, -v.y) for v in points}
    finally:
        evaluated.to_mesh_clear()


class BatchGLBTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='batch-glb-test-')
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def cube(self, name='Asset', location=(10, 20, 30)):
        bpy.ops.mesh.primitive_cube_add(location=location)
        obj = bpy.context.object
        obj.name = name
        return obj

    def select(self, *objects):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0] if objects else None
        bpy.context.view_layer.update()

    def export(self, **kwargs):
        kwargs.setdefault('origin_mode', 'GEOMETRY')
        kwargs.setdefault('placement_mode', 'ORIGIN')
        return bpy.ops.export_scene.batch_glb_origin(directory=str(self.folder), **kwargs)

    def check_asset(self, path, expected):
        document, binary = read_glb(path)
        self.assertEqual(len(document['scenes']), 1)
        self.assertEqual(len(document['nodes']), 1)
        self.assertEqual(len(document['scenes'][0]['nodes']), 1)
        self.assertNotIn('animations', document)
        self.assertNotIn('skins', document)
        node = document['nodes'][0]
        self.assertEqual(node.get('translation', [0, 0, 0]), [0, 0, 0])
        self.assertEqual(node.get('rotation', [0, 0, 0, 1]), [0, 0, 0, 1])
        self.assertEqual(node.get('scale', [1, 1, 1]), [1, 1, 1])
        self.assertNotIn('matrix', node)
        actual = set()
        for primitive in document['meshes'][node['mesh']]['primitives']:
            points = accessor(document, binary, primitive['attributes']['POSITION'])
            actual.update(points)
        # Float32 storage and matrix multiplication can differ in their last bits.
        for point in expected:
            self.assertLess(min(math.dist(point, candidate) for candidate in actual), 0.0001)
        for point in actual:
            self.assertLess(min(math.dist(point, candidate) for candidate in expected), 0.0001)
        return document, binary

    def test_batch_center_transforms_dependencies_and_restore(self):
        first = self.cube('Offset Mesh')
        first.data.transform(Matrix.Translation((4, -3, 7)))
        first.rotation_euler = (0.3, 0.5, -0.4)
        first.scale = (2, 0.75, 1.5)
        parent = bpy.data.objects.new('Parent', None)
        bpy.context.collection.objects.link(parent)
        parent.location = (8, -4, 12)
        parent.rotation_euler = (0.2, -0.7, 0.4)
        parent.scale = (1, 2, 3)
        first.parent = parent

        second = bpy.data.objects.new('Linked Copy', first.data)
        bpy.context.collection.objects.link(second)
        second.location = (-20, 7, -2)
        second.rotation_euler = (0.8, -0.1, 0.2)
        second.scale = (-1.25, 2, 0.75)
        follow = second.constraints.new('COPY_LOCATION')
        follow.target = parent

        modified = self.cube('Bevel')
        bevel = modified.modifiers.new('Visible bevel', 'BEVEL')
        bevel.width = 0.15
        bevel.segments = 2
        unrelated = self.cube('Unselected child')
        unrelated.parent = first
        other_scene = bpy.data.scenes.new('Unrelated Scene')
        other_scene.collection.objects.link(unrelated)
        bpy.context.scene.cursor.location = (3, 4, 5)
        bpy.context.scene.frame_set(23, subframe=0.375)
        view_layer = bpy.context.scene.view_layers.new('Working Layer')
        bpy.context.window.view_layer = view_layer
        self.select(first, second, modified, parent)
        expected = {obj.name: expected_positions(obj) for obj in (first, second, modified)}
        before = snapshot()
        self.assertEqual(self.export(), {'FINISHED'})
        self.assertEqual(snapshot(), before)
        self.assertEqual({p.name for p in self.folder.iterdir()}, {name + '.glb' for name in expected})
        for name, positions in expected.items():
            self.check_asset(self.folder / (name + '.glb'), positions)
        self.assertIn('1 unsupported', bpy.context.scene.batch_glb_origin.last_result)

    def test_material_overrides_uvs_and_embedded_texture(self):
        obj = self.cube()
        base = bpy.data.materials.new('Data Material')
        obj.data.materials.append(base)
        material = bpy.data.materials.new('Object Material')
        material.use_nodes = True
        nodes = material.node_tree.nodes
        texture = nodes.new('ShaderNodeTexImage')
        texture.image = bpy.data.images.new('Embedded texture', width=2, height=2)
        texture.image.generated_color = (0.2, 0.6, 0.3, 1.0)
        material.node_tree.links.new(texture.outputs['Color'], nodes.get('Principled BSDF').inputs['Base Color'])
        obj.material_slots[0].link = 'OBJECT'
        obj.material_slots[0].material = material
        self.select(obj)
        expected = expected_positions(obj)
        before = snapshot()
        self.assertEqual(self.export(), {'FINISHED'})
        self.assertEqual(snapshot(), before)
        document, _ = self.check_asset(self.folder / 'Asset.glb', expected)
        self.assertEqual([m['name'] for m in document['materials']], ['Object Material'])
        self.assertTrue(all('bufferView' in image and 'uri' not in image for image in document['images']))
        self.assertIn('TEXCOORD_0', document['meshes'][0]['primitives'][0]['attributes'])

    def test_current_shape_key_and_curve_geometry(self):
        obj = self.cube('Shape')
        obj.shape_key_add(name='Basis')
        key = obj.shape_key_add(name='Raised')
        key.data[0].co.z += 3
        key.value = 0.65
        bpy.ops.curve.primitive_bezier_curve_add(location=(15, -7, 2))
        curve = bpy.context.object
        curve.name = 'Curve'
        curve.data.bevel_depth = 0.2
        self.select(obj, curve)
        expected = {item.name: expected_positions(item) for item in (obj, curve)}
        before = snapshot()
        self.assertEqual(self.export(), {'FINISHED'})
        self.assertEqual(snapshot(), before)
        self.assertAlmostEqual(key.value, 0.65)
        for name, points in expected.items():
            doc, _ = self.check_asset(self.folder / (name + '.glb'), points)
            self.assertTrue(all('targets' not in p for p in doc['meshes'][0]['primitives']))

    def test_mirrored_geometry_has_outward_normals(self):
        obj = self.cube()
        obj.data.normals_split_custom_set([n.vector.copy() for n in obj.data.corner_normals])
        obj.scale = (-2, 0.75, 3)
        obj.rotation_euler = (0.3, 0.2, 0.1)
        self.select(obj)
        self.assertEqual(self.export(), {'FINISHED'})
        document, binary = self.check_asset(self.folder / 'Asset.glb', expected_positions(obj))
        for primitive in document['meshes'][0]['primitives']:
            positions = accessor(document, binary, primitive['attributes']['POSITION'])
            normals = accessor(document, binary, primitive['attributes']['NORMAL'])
            indices = [i[0] for i in accessor(document, binary, primitive['indices'])]
            for i in range(0, len(indices), 3):
                a, b, c = (Vector(positions[index]) for index in indices[i:i + 3])
                face_normal = (b - a).cross(c - a).normalized()
                self.assertGreater(face_normal.dot((a + b + c) / 3), 0)
                for index in indices[i:i + 3]:
                    self.assertGreater(face_normal.dot(Vector(normals[index])), 0.999)

    def test_filenames_collision_and_overwrite(self):
        first = self.cube('Part/One')
        second = self.cube('Part:One')
        self.select(first, second)
        old_file = self.folder / 'Part_One.glb'
        old_file.write_bytes(b'original contents')
        self.assertEqual(self.export(), {'FINISHED'})
        self.assertEqual(old_file.read_bytes(), b'original contents')
        self.assertTrue((self.folder / 'Part_One_001.glb').exists())
        self.assertTrue((self.folder / 'Part_One_002.glb').exists())
        self.assertEqual(self.export(overwrite=True), {'FINISHED'})
        read_glb(old_file)
        self.assertEqual(addon._safe_stem('CON'), '_CON')
        self.assertEqual(addon._safe_stem('../../'), '_.._')
        staged = self.folder / 'staged.glb'
        staged.write_bytes(b'new data')
        with self.assertRaises(FileExistsError):
            addon._publish_file(staged, old_file, False)
        read_glb(old_file)

    def test_export_failure_restores_state_and_continues_batch(self):
        first = self.cube('A Fail')
        second = self.cube('B Succeed')
        self.select(first, second)
        original_file = self.folder / 'A Fail.glb'
        original_file.write_bytes(b'keep me')
        before = snapshot()
        real_exporter = addon._run_gltf_export

        def fail_first(path):
            if path.name == 'A Fail.glb':
                path.write_bytes(b'partial export')
                raise RuntimeError('Deliberate test failure')
            return real_exporter(path)

        with patch.object(addon, '_run_gltf_export', side_effect=fail_first):
            self.assertEqual(self.export(overwrite=True), {'FINISHED'})
        self.assertEqual(snapshot(), before)
        self.assertEqual(original_file.read_bytes(), b'keep me')
        self.check_asset(self.folder / 'B Succeed.glb', expected_positions(second))
        self.assertEqual(len(list(self.folder.iterdir())), 2)
        self.assertIn('1 failed', bpy.context.scene.batch_glb_origin.last_result)

    def test_empty_geometry_and_unsupported_selection(self):
        mesh = bpy.data.meshes.new('Empty mesh')
        empty = bpy.data.objects.new('Empty geometry', mesh)
        bpy.context.collection.objects.link(empty)
        self.select(empty)
        before = snapshot()
        self.assertEqual(self.export(), {'CANCELLED'})
        self.assertEqual(snapshot(), before)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.select()
        self.assertFalse(bpy.ops.export_scene.batch_glb_origin.poll())
        obj = self.cube()
        self.select(obj)
        bpy.ops.object.mode_set(mode='EDIT')
        self.assertFalse(bpy.ops.export_scene.batch_glb_origin.poll())
        bpy.ops.object.mode_set(mode='OBJECT')

    def test_unrealized_geometry_nodes_instances_are_reported(self):
        obj = self.cube('Instanced Geometry')
        group = bpy.data.node_groups.new('Instances', 'GeometryNodeTree')
        group.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
        source = group.nodes.new('NodeGroupInput')
        instance = group.nodes.new('GeometryNodeInstanceOnPoints')
        primitive = group.nodes.new('GeometryNodeMeshCube')
        output = group.nodes.new('NodeGroupOutput')
        group.links.new(source.outputs['Geometry'], instance.inputs['Points'])
        group.links.new(primitive.outputs['Mesh'], instance.inputs['Instance'])
        group.links.new(instance.outputs['Instances'], output.inputs['Geometry'])
        modifier = obj.modifiers.new('Instancing', 'NODES')
        modifier.node_group = group
        self.select(obj)
        before = snapshot()
        with self.assertRaisesRegex(ValueError, 'Realize or convert'):
            addon._export_object(bpy.context, obj, self.folder / 'instances.glb')
        self.assertEqual(snapshot(), before)
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == '__main__':
    addon.register()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BatchGLBTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            raise RuntimeError('Batch GLB integration tests failed')
    finally:
        addon.unregister()
