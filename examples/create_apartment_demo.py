#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Create the original, low-poly apartment demo with the batch GLB add-on.

Run in a disposable Blender process, for example:

    blender --background --factory-startup --python-exit-code 1 \
        --python examples/create_apartment_demo.py -- /absolute/path/to/demo

All dimensions are metres. Each joined asset keeps its own useful Blender
origin. Alternating placement modes exercise both direct scene placement and
restoration from the add-on's embedded ``extras.batch_glb`` metadata.
No external textures, saved scenes, or user preferences are used.
"""

import argparse
import json
import math
from pathlib import Path
import struct
import sys

import bpy
from mathutils import Vector


REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
from batch_glb_origin import _ensure_exporter, _export_object  # noqa: E402


PARTS = []
ASSETS = []


def linear(value):
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def material(name, hex_color, roughness=0.7, metallic=0.0):
    color = [linear(int(hex_color[i:i + 2], 16) / 255) for i in (0, 2, 4)]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*color, 1)
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Metallic'].default_value = metallic
    mat.diffuse_color = (*color, 1)
    return mat


def finish_part(obj, mat):
    obj.data.materials.append(mat)
    PARTS.append(obj)
    return obj


def box(center, size, mat, bevel=0.012, rotation=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        modifier = obj.modifiers.new('Soft edges', 'BEVEL')
        modifier.width = min(bevel, min(size) * 0.45)
        modifier.segments = 2
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    obj.rotation_euler.z = rotation
    return finish_part(obj, mat)


def cylinder(center, radius, depth, mat, vertices=24, radius_top=None):
    if radius_top is None:
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=vertices, radius=radius, depth=depth, location=center,
        )
    else:
        bpy.ops.mesh.primitive_cone_add(
            vertices=vertices, radius1=radius, radius2=radius_top,
            depth=depth, location=center,
        )
    obj = bpy.context.object
    for poly in obj.data.polygons:
        poly.use_smooth = len(poly.vertices) == 4
    return finish_part(obj, mat)


def ellipsoid(center, scale, mat, rotation=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, location=center)
    obj = bpy.context.object
    obj.scale = scale
    obj.rotation_euler = rotation
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return finish_part(obj, mat)


def rod(start, end, radius, mat, vertices=10):
    start, end = Vector(start), Vector(end)
    obj = cylinder((start + end) / 2, radius, (end - start).length, mat, vertices)
    obj.rotation_euler = (end - start).to_track_quat('Z', 'Y').to_euler()
    return obj


def asset(filename, label, pivot):
    """Join the current parts and set the origin without changing geometry."""
    if not PARTS:
        raise ValueError(f'No geometry for {label}')
    bpy.ops.object.select_all(action='DESELECT')
    for obj in PARTS:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = PARTS[0]
    bpy.ops.object.join()
    obj = bpy.context.object
    obj.name = filename
    obj.data.name = filename + ' geometry'
    bpy.context.scene.cursor.location = pivot
    bpy.ops.object.origin_set(type='ORIGIN_CURSOR')
    ASSETS.append((obj, filename + '.glb', label, tuple(pivot)))
    PARTS.clear()
    return obj


def legs(cx, cy, half_width, half_depth, height, mat, thickness=0.045):
    for x_sign in (-1, 1):
        for y_sign in (-1, 1):
            box((cx + x_sign * half_width, cy + y_sign * half_depth, height / 2),
                (thickness, thickness, height), mat, 0.008)


def plant(cx, cy, base_z, scale, pot_mat, leaves, stem_mat):
    cylinder((cx, cy, base_z + 0.17 * scale), 0.18 * scale, 0.34 * scale,
             pot_mat, radius_top=0.24 * scale)
    soil = M['soil']
    cylinder((cx, cy, base_z + 0.34 * scale), 0.215 * scale, 0.02 * scale, soil)
    for index in range(9):
        angle = index * 2.39996
        distance = (0.24 + (index % 3) * 0.055) * scale
        height = (0.56 + (index % 4) * 0.17) * scale
        center = (cx + math.cos(angle) * distance, cy + math.sin(angle) * distance,
                  base_z + height)
        rod((cx, cy, base_z + 0.32 * scale), center, 0.012 * scale, stem_mat)
        ellipsoid(center, (0.19 * scale, 0.075 * scale, 0.025 * scale),
                  leaves[index % len(leaves)], (0, -0.38, angle))


def make_scene():
    global M
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1
    M = {
        'oak': material('Natural oak', 'CBA779'),
        'oak_light': material('Light oak', 'D8BB91'),
        'oak_warm': material('Warm oak', 'C4A078'),
        'oak_dark': material('Oak end grain', 'B68E63'),
        'white': material('Warm plaster', 'ECE9E2'),
        'trim': material('Ivory trim', 'F7F2E9'),
        'slate': material('Slate blue upholstery', '526E7B', 0.92),
        'slate_light': material('Blue cushions', '718A94', 0.92),
        'cream': material('Natural linen', 'E8DFCD', 0.94),
        'rug': material('Woven oatmeal', 'C6BB9F', 0.96),
        'rug_border': material('Woven ivory border', 'E1D8C6', 0.96),
        'sage': material('Sage cabinetry', '87958A'),
        'stone': material('Pale limestone', 'D3D0C3', 0.6),
        'dark': material('Graphite metal', '303B3A', 0.42, 0.55),
        'brass': material('Brushed brass', 'B09564', 0.35, 0.75),
        'glass': material('Soft blue window pane', 'AFC6CA', 0.24),
        'terracotta': material('Terracotta', 'B77555', 0.82),
        'leaf': material('Forest leaves', '3B6750', 0.86),
        'leaf_light': material('Young leaves', '6C8B58', 0.86),
        'soil': material('Potting soil', '443A30'),
        'book_blue': material('Blue book cloth', '4F7284'),
        'book_red': material('Clay book cloth', 'AB6A52'),
        'paper': material('Book pages', 'E9DEC8'),
        'art': material('Ochre artwork', 'B58A51'),
        'tv_bezel': material('TV charcoal bezel', '182026', 0.35, 0.2),
        'tv_screen': material('TV dark glass', '10232E', 0.16, 0.15),
        'tv_led': material('TV status light', 'B4D8CE', 0.3),
    }

    # 1. A staggered oak plank floor; plank variation uses geometry and colour.
    box((0, 0, -0.09), (8.06, 6.06, 0.12), M['oak_dark'], 0.01)
    woods = [M['oak'], M['oak_light'], M['oak_warm']]
    for column in range(16):
        x = -3.75 + column * 0.5
        breaks = [-3, -1, 1, 3] if column % 2 == 0 else [-3, -2, 0, 2, 3]
        for segment, (start, end) in enumerate(zip(breaks, breaks[1:])):
            box((x, (start + end) / 2, -0.025), (0.495, end - start - 0.006, 0.05),
                woods[(column * 7 + segment * 2) % 3], 0.002)
    asset('Floor', 'Oak floor', (0, 0, 0))

    # 2. Two cutaway walls, with an actual opening for the bedroom window.
    box((-4.04, 0, 1.35), (0.16, 6.08, 2.7), M['white'])
    box((0, 3.04, 0.45), (8, 0.16, 0.9), M['white'])
    box((0, 3.04, 2.55), (8, 0.16, 0.3), M['white'])
    box((-1.6, 3.04, 1.65), (4.8, 0.16, 1.5), M['white'])
    box((3.6, 3.04, 1.65), (0.8, 0.16, 1.5), M['white'])
    box((-3.94, 0, 0.055), (0.035, 6, 0.11), M['trim'], 0.003)
    box((0, 2.94, 0.055), (8, 0.035, 0.11), M['trim'], 0.003)
    asset('Walls', 'Cutaway walls', (0, 0, 0))

    # 3. A solid softly coloured window pane gives a stable, self-contained demo.
    box((2, 3.045, 1.65), (2.36, 0.025, 1.46), M['glass'], 0)
    for x in (0.83, 2, 3.17):
        box((x, 2.98, 1.65), (0.065, 0.08, 1.5), M['trim'], 0.004)
    for z in (0.93, 2.37):
        box((2, 2.98, z), (2.4, 0.08, 0.065), M['trim'], 0.004)
    box((2, 2.89, 0.895), (2.55, 0.35, 0.055), M['stone'], 0.008)
    asset('Window', 'Bedroom window', (2, 3, 0.9))

    # 4. Kitchen cabinets, an inset sink and a simple four-ring hob.
    kx, ky = -2.05, 2.52
    box((kx, ky, 0.085), (3.35, 0.61, 0.17), M['dark'])
    box((kx, ky, 0.49), (3.45, 0.68, 0.72), M['sage'])
    for index in range(5):
        x = kx - 1.38 + index * 0.69
        box((x, ky - 0.354, 0.49), (0.67, 0.035, 0.69), M['sage'], 0.01)
        box((x + 0.2, ky - 0.38, 0.72), (0.12, 0.025, 0.018), M['brass'], 0.005)
    box((kx, ky, 0.89), (3.55, 0.76, 0.075), M['stone'])
    box((-1.45, ky, 0.932), (0.7, 0.43, 0.015), M['dark'], 0.03)
    box((-1.45, ky, 0.942), (0.58, 0.32, 0.015), M['slate_light'], 0.045)
    rod((-1.45, 2.8, 0.94), (-1.45, 2.8, 1.22), 0.018, M['brass'])
    rod((-1.45, 2.8, 1.22), (-1.45, 2.59, 1.22), 0.018, M['brass'])
    box((-3.05, ky, 0.935), (0.64, 0.48, 0.012), M['dark'], 0.02)
    for x in (-3.21, -2.9):
        for y in (2.39, 2.66):
            cylinder((x, y, 0.946), 0.09, 0.008, M['slate_light'])
    asset('Kitchen', 'Kitchen counter', (kx, ky, 0))

    # 5. Upper cabinetry adds height without obscuring the room.
    for index in range(3):
        x = -3.22 + index * 0.81
        box((x, 2.77, 1.99), (0.79, 0.4, 0.73), M['cream'])
        box((x, 2.555, 1.99), (0.76, 0.025, 0.69), M['trim'], 0.006)
        box((x + 0.24, 2.53, 1.7), (0.12, 0.025, 0.018), M['brass'], 0.005)
    asset('UpperCabinets', 'Kitchen wall cabinets', (-2.41, 2.77, 1.625))

    # 6. Turn the sofa toward the left wall, around its floor-contact pivot.
    sx, sy = -2.1, 0.22
    legs(sx, sy, 1.09, 0.32, 0.22, M['oak_dark'], 0.085)
    box((sx, sy, 0.31), (2.52, 0.96, 0.24), M['slate'], 0.1)
    box((sx, sy + 0.38, 0.68), (2.52, 0.24, 0.77), M['slate'], 0.1)
    for dx in (-1.17, 1.17):
        box((sx + dx, sy, 0.55), (0.23, 1, 0.6), M['slate'], 0.1)
    for dx in (-0.54, 0.54):
        box((sx + dx, sy - 0.085, 0.49), (1.04, 0.73, 0.2), M['slate_light'], 0.085)
        pillow = box((sx + dx, sy + 0.19, 0.8), (0.98, 0.2, 0.45), M['slate'], 0.09)
        pillow.rotation_euler.x = -0.12
    pillow = box((sx - 0.83, sy - 0.01, 0.77), (0.35, 0.18, 0.37), M['cream'], 0.08)
    pillow.rotation_euler = (0.1, -0.2, -0.15)
    sofa = asset('Sofa', 'Slate blue sofa', (sx, sy, 0))
    sofa.rotation_euler.z = -math.pi / 2

    # 7–9. A woven-look rug, low coffee table, and removable books and vase.
    box((-2.1, -1.35, 0.012), (3.1, 2.14, 0.024), M['rug_border'], 0.03)
    box((-2.1, -1.35, 0.027), (2.93, 1.97, 0.012), M['rug'], 0.02)
    asset('Rug', 'Oatmeal rug', (-2.1, -1.35, 0))

    tx, ty = -2.1, -1.33
    for angle in (0, 2.0944, 4.1888):
        x, y = tx + math.cos(angle) * 0.43, ty + math.sin(angle) * 0.34
        rod((x, y, 0.04), (x * 0.2 + tx * 0.8, y * 0.2 + ty * 0.8, 0.4), 0.032, M['dark'])
    top = cylinder((tx, ty, 0.43), 0.65, 0.065, M['oak_light'], 40)
    top.scale.y = 0.81
    asset('CoffeeTable', 'Oak coffee table', (tx, ty, 0))

    box((tx - 0.18, ty - 0.04, 0.483), (0.31, 0.24, 0.035), M['book_blue'], 0.004, -0.12)
    box((tx - 0.18, ty - 0.04, 0.505), (0.28, 0.22, 0.018), M['paper'], 0.003, -0.12)
    box((tx - 0.16, ty - 0.03, 0.526), (0.29, 0.21, 0.025), M['book_red'], 0.004, 0.08)
    cylinder((tx + 0.24, ty + 0.07, 0.54), 0.075, 0.15, M['terracotta'], radius_top=0.05)
    rod((tx + 0.24, ty + 0.07, 0.61), (tx + 0.27, ty + 0.08, 0.84), 0.005, M['oak_dark'])
    ellipsoid((tx + 0.27, ty + 0.08, 0.79), (0.065, 0.023, 0.015), M['leaf_light'], (0, -0.4, 0.3))
    asset('CoffeeTableBooks', 'Books and small vase', (tx, ty, 0.463))

    # 10. Bed slats, linen mattress and two separate pillows, joined as one asset.
    bx, by = 2.1, 1.67
    legs(bx, by, 0.72, 0.91, 0.25, M['oak_dark'], 0.08)
    box((bx, by, 0.29), (1.8, 2.12, 0.18), M['oak'], 0.03)
    box((bx, by + 1.02, 0.57), (1.84, 0.1, 0.96), M['oak'], 0.04)
    box((bx, by, 0.46), (1.72, 2.04, 0.24), M['cream'], 0.09)
    box((bx, by - 0.28, 0.59), (1.75, 1.48, 0.07), M['trim'], 0.04)
    box((bx, by - 0.72, 0.635), (1.78, 0.55, 0.055), M['sage'], 0.025)
    for dx in (-0.42, 0.42):
        box((bx + dx, by + 0.69, 0.63), (0.69, 0.44, 0.14), M['trim'], 0.065)
    asset('Bed', 'Linen double bed', (bx, by, 0))

    # 11. A compact bedside cabinet with a brass pull.
    nx, ny = 3.42, 2.22
    legs(nx, ny, 0.2, 0.2, 0.12, M['oak_dark'], 0.045)
    box((nx, ny, 0.34), (0.54, 0.52, 0.46), M['oak'], 0.018)
    box((nx, ny - 0.273, 0.39), (0.48, 0.025, 0.25), M['oak_light'], 0.006)
    cylinder((nx, ny - 0.3, 0.39), 0.025, 0.027, M['brass']).rotation_euler.x = math.pi / 2
    box((nx, ny, 0.585), (0.59, 0.57, 0.05), M['oak_light'], 0.012)
    asset('BedsideTable', 'Oak bedside table', (nx, ny, 0))

    # 12. Round dining table with a small ceramic bowl.
    dx, dy = 1.88, -1.65
    cylinder((dx, dy, 0.05), 0.31, 0.07, M['dark'])
    cylinder((dx, dy, 0.38), 0.08, 0.64, M['dark'])
    cylinder((dx, dy, 0.74), 0.67, 0.07, M['oak_light'], 48)
    cylinder((dx, dy, 0.82), 0.14, 0.07, M['cream'], radius_top=0.2)
    asset('DiningTable', 'Round dining table', (dx, dy, 0))

    # 13–14. Chairs are kept as individual assets, with floor-contact origins.
    for filename, label, cx, cy, angle in [
        ('DiningChairA', 'Dining chair · left', 0.83, -1.65, math.pi / 2),
        ('DiningChairB', 'Dining chair · right', 2.93, -1.65, -math.pi / 2),
    ]:
        def chair_point(x, y, z):
            return (cx + math.cos(angle) * x - math.sin(angle) * y,
                    cy + math.sin(angle) * x + math.cos(angle) * y, z)
        for x in (-0.19, 0.19):
            for y in (-0.19, 0.19):
                rod(chair_point(x, y, 0.02), chair_point(x * 0.87, y * 0.87, 0.44),
                    0.025, M['oak_dark'])
        box((cx, cy, 0.45), (0.49, 0.49, 0.075), M['oak'], 0.025, angle)
        box((cx, cy, 0.5), (0.43, 0.43, 0.04), M['cream'], 0.02, angle)
        for x in (-0.2, 0.2):
            rod(chair_point(x, 0.2, 0.44), chair_point(x, 0.26, 0.91), 0.022, M['oak_dark'])
        box(chair_point(0, 0.245, 0.78), (0.47, 0.055, 0.28), M['oak'], 0.02, angle)
        asset(filename, label, (cx, cy, 0))

    # 15–16. Two plants supply scale and colour using only simple geometry.
    plant(-3.28, -2.3, 0, 1.05, M['terracotta'], [M['leaf'], M['leaf_light']], M['leaf'])
    asset('TallPlant', 'Terracotta floor plant', (-3.28, -2.3, 0))
    plant(-0.61, 2.52, 0.93, 0.37, M['trim'], [M['leaf'], M['leaf_light']], M['leaf'])
    asset('CounterPlant', 'Kitchen herb plant', (-0.61, 2.52, 0.93))

    # 17. A brass floor lamp beside the sofa.
    lx, ly = -3.55, 1.65
    cylinder((lx, ly, 0.035), 0.22, 0.07, M['dark'])
    cylinder((lx, ly, 0.85), 0.018, 1.65, M['brass'])
    cylinder((lx, ly, 1.64), 0.29, 0.33, M['cream'], 32, radius_top=0.18)
    asset('FloorLamp', 'Linen floor lamp', (lx, ly, 0))

    # 18. Original geometric artwork on the left wall, no external image assets.
    art_y = -1.5
    box((-3.925, art_y, 1.78), (0.045, 1.13, 0.82), M['oak_dark'], 0.005)
    box((-3.895, art_y, 1.78), (0.025, 1.02, 0.71), M['cream'], 0.002)
    art_disk = cylinder((-3.875, art_y - 0.15, 1.85), 0.22, 0.012, M['art'], 32)
    art_disk.rotation_euler.y = math.pi / 2
    box((-3.865, art_y + 0.17, 1.61), (0.012, 0.49, 0.2), M['sage'], 0)
    asset('WallArt', 'Ochre and sage artwork', (-3.94, art_y, 1.37))

    # 19. A wall-mounted TV faces +X, directly toward the sofa's front (-X).
    # Its own pivot is the mounting center; it remains a separately selectable GLB.
    tv_y, tv_z = sy, 1.25
    box((-3.935, tv_y, tv_z), (0.05, 0.38, 0.26), M['dark'], 0.008)
    box((-3.875, tv_y, tv_z), (0.075, 1.48, 0.86), M['tv_bezel'], 0.018)
    box((-3.831, tv_y, tv_z + 0.006), (0.014, 1.39, 0.782), M['tv_screen'], 0.008)
    led = cylinder((-3.82, tv_y, tv_z - 0.412), 0.008, 0.008, M['tv_led'], 12)
    led.rotation_euler.y = math.pi / 2
    asset('Television', 'Wall-mounted TV', (-3.935, tv_y, tv_z))

    bpy.context.view_layer.update()


def validate_glb(path, filename, pivot, mode):
    data = path.read_bytes()
    magic, version, length = struct.unpack_from('<4sII', data)
    assert (magic, version, length) == (b'glTF', 2, len(data)), filename
    json_length, kind = struct.unpack_from('<I4s', data, 12)
    assert kind == b'JSON', filename
    document = json.loads(data[20:20 + json_length])
    roots = document['scenes'][document.get('scene', 0)]['nodes']
    assert len(roots) == 1, filename
    node = document['nodes'][roots[0]]
    metadata = node['extras']['batch_glb']
    expected = [pivot[0], pivot[2], -pivot[1]]
    assert metadata['schemaVersion'] == 1, filename
    assert metadata['coordinateSystem'] == 'glTF_Y_UP', filename
    assert metadata['pivotMode'] == 'OBJECT', filename
    assert metadata['placement'] == mode, filename
    assert metadata['rotationScaleBaked'] is True, filename
    assert all(abs(a - b) < 0.00001 for a, b in zip(metadata['scenePosition'], expected)), filename
    translation = node.get('translation', [0, 0, 0])
    expected_translation = expected if mode == 'SCENE' else [0, 0, 0]
    assert all(abs(a - b) < 0.00001 for a, b in zip(translation, expected_translation)), filename
    assert document.get('meshes') and document.get('materials'), filename
    assert not document.get('images'), 'The demo should be completely texture-free'
    return len(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_directory', type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    output = args.output_directory.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    make_scene()
    _ensure_exporter()
    manifest = {'title': 'Demo apartment', 'models': []}
    total = 0
    modes = {'SCENE': 0, 'ORIGIN': 0}
    for index, (obj, filename, label, pivot) in enumerate(ASSETS):
        mode = 'SCENE' if index % 2 == 0 else 'ORIGIN'
        path = output / filename
        _export_object(bpy.context, obj, path, origin_mode='OBJECT', placement_mode=mode)
        total += validate_glb(path, filename, pivot, mode)
        manifest['models'].append({'file': filename, 'name': label})
        modes[mode] += 1
    manifest_path = output / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    total += manifest_path.stat().st_size
    print(f'APARTMENT_DEMO_OK assets={len(ASSETS)} bytes={total} modes={modes} output={output}')


if __name__ == '__main__':
    main()
