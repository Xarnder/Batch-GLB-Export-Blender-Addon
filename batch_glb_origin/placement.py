# SPDX-License-Identifier: GPL-3.0-or-later
"""Embed placement data without exporting unrelated Blender custom properties."""

import json
import os
from pathlib import Path
import shutil
import struct
import tempfile


def placement_data(source_name, pivot_world, origin_mode, placement_mode):
    return {
        'schemaVersion': 1,
        'objectName': source_name,
        'pivotMode': origin_mode,
        'placement': placement_mode,
        'coordinateSystem': 'glTF_Y_UP',
        'scenePosition': [float(pivot_world.x), float(pivot_world.z), float(-pivot_world.y)],
        'rotationScaleBaked': True,
    }


def write_placement(filepath, metadata):
    """Rewrite only the JSON chunk, streaming the untouched embedded buffers."""
    temporary = None
    try:
        with filepath.open('rb') as source:
            magic, version, total = struct.unpack('<4sII', source.read(12))
            if magic != b'glTF' or version != 2 or total != filepath.stat().st_size:
                raise ValueError('Invalid GLB header while adding scene placement')
            json_length, kind = struct.unpack('<I4s', source.read(8))
            if kind != b'JSON':
                raise ValueError('GLB must begin with a JSON chunk')
            document = json.loads(source.read(json_length))
            scene = document['scenes'][document.get('scene', 0)]
            if len(scene.get('nodes', [])) != 1:
                raise ValueError('Expected exactly one exported asset root')
            node = document['nodes'][scene['nodes'][0]]
            node.setdefault('extras', {})['batch_glb'] = metadata
            encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
            encoded += b' ' * (-len(encoded) % 4)
            output_length = total - json_length + len(encoded)
            descriptor, name = tempfile.mkstemp(prefix='.placement_', suffix='.glb', dir=filepath.parent)
            temporary = Path(name)
            with os.fdopen(descriptor, 'wb') as output:
                output.write(struct.pack('<4sIII4s', b'glTF', 2, output_length, len(encoded), b'JSON'))
                output.write(encoded)
                shutil.copyfileobj(source, output)
        os.replace(temporary, filepath)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
