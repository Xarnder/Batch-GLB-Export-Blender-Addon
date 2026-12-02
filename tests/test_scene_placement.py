"""Real GLB placement tests; run in a fresh Blender background process."""

import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_batch_glb_origin import accessor, addon, read_glb, snapshot  # noqa: E402


def yup(point):
    return (point.x, point.z, -point.y)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='glb-placement-')
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def check_points(self, actual, expected):
        for points, candidates in ((actual, expected), (expected, actual)):
            for point in points:
                self.assertLess(min(math.dist(point, candidate) for candidate in candidates), 0.0001)

    def test_pivots_and_layout_with_parent_shear_mirroring_and_units(self):
        # Deliberately non-unit display scale: metadata must match actual GLB units.
        bpy.context.scene.unit_settings.system = 'METRIC'
        bpy.context.scene.unit_settings.scale_length = 0.01
        parent = bpy.data.objects.new('Scaled parent', None)
        bpy.context.collection.objects.link(parent)
        parent.location = (8, -4, 12)
        parent.rotation_euler = (0.2, -0.7, 0.4)
        parent.scale = (1, 2, 3)
        bpy.ops.mesh.primitive_cube_add(location=(10, 20, 30))
        obj = bpy.context.object
        obj.name = 'Offset café'
        obj.data.transform(Matrix.Translation((4, -3, 7)))
        obj.parent = parent
        obj.rotation_euler = (0.3, 0.5, -0.4)
        obj.scale = (-2, 0.75, 1.5)
        obj['unrelated_private_property'] = 'must not be exported'
        bpy.context.view_layer.update()
        world = obj.matrix_world.copy()
        expected = [yup(world @ vertex.co) for vertex in obj.data.vertices]
        before = snapshot()
        fixture_dir = os.environ.get('BATCH_GLB_FIXTURE_DIR')
        fixtures = []
        for pivot_mode in ('OBJECT', 'GEOMETRY'):
            center = Vector() if pivot_mode == 'OBJECT' else Vector((4, -3, 7))
            pivot = yup(world @ center)
            for mode in ('SCENE', 'ORIGIN'):
                with self.subTest(pivot=pivot_mode, placement=mode):
                    path = self.folder / f'{pivot_mode}_{mode}.glb'
                    addon._export_object(bpy.context, obj, path, origin_mode=pivot_mode, placement_mode=mode)
                    document, binary = read_glb(path)
                    node = document['nodes'][document['scenes'][document.get('scene', 0)]['nodes'][0]]
                    metadata = node['extras']['batch_glb']
                    self.assertEqual(metadata['schemaVersion'], 1)
                    self.assertEqual(metadata['pivotMode'], pivot_mode)
                    self.assertEqual(metadata['placement'], mode)
                    self.assertEqual(metadata['objectName'], obj.name)
                    self.assertEqual(metadata['coordinateSystem'], 'glTF_Y_UP')
                    self.assertTrue(metadata['rotationScaleBaked'])
                    self.assertLess(math.dist(metadata['scenePosition'], pivot), 0.0001)
                    self.assertEqual(set(node['extras']), {'batch_glb'})
                    self.assertNotIn('matrix', node)
                    self.assertEqual(node.get('rotation', [0, 0, 0, 1]), [0, 0, 0, 1])
                    self.assertEqual(node.get('scale', [1, 1, 1]), [1, 1, 1])
                    translation = node.get('translation', [0, 0, 0])
                    self.assertLess(math.dist(translation, pivot if mode == 'SCENE' else (0, 0, 0)), 0.0001)
                    points = []
                    for primitive in document['meshes'][node['mesh']]['primitives']:
                        points.extend(accessor(document, binary, primitive['attributes']['POSITION']))
                    # Restore by assigning the saved translation, never by adding it twice.
                    reconstructed = [tuple(value + pivot[i] for i, value in enumerate(point)) for point in points]
                    self.check_points(reconstructed, expected)
                    self.assertEqual(snapshot(), before)
                    if fixture_dir:
                        target = Path(fixture_dir)
                        target.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(path, target / path.name)
                        fixtures.append({'file': path.name, 'pivot': pivot, 'worldVertices': expected})
        if fixture_dir:
            (Path(fixture_dir) / 'expected.json').write_text(json.dumps(fixtures), encoding='utf-8')

    def test_defaults_preserve_blender_origin_and_scene_position(self):
        bpy.ops.mesh.primitive_cube_add(location=(2, -3, 4))
        obj = bpy.context.object
        obj.data.transform(Matrix.Translation((7, 0, 0)))
        self.assertEqual(bpy.context.scene.batch_glb_origin.origin_mode, 'OBJECT')
        self.assertEqual(bpy.context.scene.batch_glb_origin.placement_mode, 'SCENE')
        self.assertEqual(bpy.ops.export_scene.batch_glb_origin(directory=str(self.folder)), {'FINISHED'})
        document, _ = read_glb(self.folder / 'Cube.glb')
        node = document['nodes'][0]
        self.assertEqual(node['translation'], [2, 4, 3])
        self.assertEqual(node['extras']['batch_glb']['scenePosition'], [2, 4, 3])
        self.assertEqual(node['extras']['batch_glb']['pivotMode'], 'OBJECT')

    def test_metadata_failure_keeps_existing_file_and_scene(self):
        bpy.ops.mesh.primitive_cube_add()
        path = self.folder / 'Cube.glb'
        path.write_bytes(b'previous export')
        before = snapshot()
        with patch.object(addon, 'write_placement', side_effect=ValueError('Metadata write failed')):
            self.assertEqual(bpy.ops.export_scene.batch_glb_origin(directory=str(self.folder), overwrite=True), {'CANCELLED'})
        self.assertEqual(path.read_bytes(), b'previous export')
        self.assertEqual(snapshot(), before)
        self.assertEqual(list(self.folder.iterdir()), [path])


if __name__ == '__main__':
    addon.register()
    try:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PlacementTests))
        if not result.wasSuccessful():
            raise RuntimeError('Scene placement tests failed')
    finally:
        addon.unregister()
