# Batch-GLB-Export-Blender-Addon

Export selected Blender objects as separate GLB files, each centered at the world origin, while keeping your scene intact.

**Batch GLB at Origin** evaluates each object's geometry, moves its bounding-box center to `(0, 0, 0)` on a temporary copy, and exports that copy. Your original objects, origins, positions, and selection stay unchanged.

**Requires Blender 4.2 or newer. Tested in Blender 5.2.3 LTS on macOS.**

## Install

1. **[Download batch_glb_origin-1.0.0.zip](https://github.com/Xarnder/Batch-GLB-Export-Blender-Addon/raw/refs/heads/main/batch_glb_origin-1.0.0.zip)** and keep it zipped.
2. In Blender, open **Edit → Preferences → Add-ons**.
3. Open the drop-down menu in the top right and choose **Install from Disk**.
4. Select the ZIP and install it. Enable **Batch GLB at Origin** if needed.

Use the add-on ZIP linked above for installation; GitHub's **Code → Download ZIP** downloads the entire source repository.

## Use

1. Switch to **Object Mode** and select the objects you want to export.
2. In the 3D Viewport, press **N** and open the **Batch GLB** tab.
3. Choose an export **Folder** using the folder icon.
4. Click **Export Selected GLBs**.

You can also use **File → Export → Batch GLB at Origin (.glb)** or search for **Export Selected GLBs** with **F3** to choose a folder and export.

For example, selecting objects named `Chair`, `Table`, and `Lamp` creates:

```text
your-export-folder/
├── Chair.glb
├── Table.glb
└── Lamp.glb
```

Each file contains only that selected object's geometry. Select children separately to export them as their own files.

## Features

- One GLB per selected mesh, curve, surface, or text object.
- Geometry centered at the world origin for each export.
- Visible world orientation and size preserved, including parent transforms.
- Viewport-enabled modifiers and the current pose or shape-key mix baked into static geometry.
- Materials, UVs, normals, and supported image textures exported through Blender's built-in glTF exporter, with textures embedded in the GLB.
- Folder selection and overwrite settings stored with the blend file when saved.
- Temporary data cleaned up after an export, including when it fails; other objects in the batch continue exporting.

## How centering works

For each selected object, the add-on:

1. Creates a temporary mesh from its evaluated geometry at the current frame.
2. Finds the center of that geometry's **local bounding box**.
3. Moves that center to world `(0, 0, 0)` and bakes the object's world rotation, scale, and any parent shear into the copy.
4. Exports the copy from a temporary scene and removes the temporary data.

The exported object has an identity transform and an origin at world zero. The source object's mesh, origin, transforms, parents, modifiers, and constraints remain intact. The original active object, selection, frame, view layer, and 3D cursor are preserved.

The center is measured before world rotation and scale. For an asymmetric rotated object, this can differ from the center of its world-axis-aligned bounding box.

## Filenames and overwriting

Files use the object names with a `.glb` extension. Invalid filename characters become underscores, and naming collisions within a batch receive distinct filenames.

By default, existing files are preserved: another export of `Chair` produces `Chair_001.glb`, then `Chair_002.glb`, and so on. Enable **Overwrite Existing Files** to replace matching files. An existing file is replaced only after the new GLB has exported successfully.

Missing destination folders are created automatically. Blender-relative `//` paths require a saved blend file; absolute paths work in unsaved projects.

## Supported scope

- Exports are **static assets at the current frame**. Animations, armatures as rigs, skins, and morph targets are not included.
- Geometry Nodes, particle, or vertex instances must be realized or converted to mesh geometry first. Objects with unrealized instances are reported as failed.
- Cameras, lights, empties, and other unsupported object types are skipped.
- Geometry without mesh faces, such as loose vertices or edges, is not exported.
- Standard glTF material limitations apply. Arbitrary procedural shaders are not automatically baked to textures.

The add-on uses Blender's bundled glTF 2.0 exporter and requires no additional Python packages or downloads.

## Troubleshooting

| Issue | What to check |
| --- | --- |
| Export button is disabled | Use Object Mode and select at least one supported object. |
| No Batch GLB tab | Enable the add-on in Preferences, then press N in the 3D Viewport. |
| “Choose an export folder first” | Set the Folder field before clicking the export button. |
| Relative folder fails in a new project | Save the blend file or choose an absolute folder. |
| “Realize or convert instances” | Add Realize Instances to the relevant Geometry Nodes output, or convert the instances to actual mesh objects. |
| “No mesh faces to export” | Ensure the object produces surface geometry; an un-beveled curve may need bevel or extrusion. |
| An object fails to export | Check Blender's reports for the object name and error. Successful exports from the rest of the batch are retained. |

## Source and development

```text
.
├── README.md
├── batch_glb_origin-1.0.0.zip       # Installable extension
├── batch_glb_origin/
│   ├── __init__.py                 # Add-on implementation
│   ├── blender_manifest.toml      # Extension metadata
│   ├── README.txt                 # Instructions bundled in the ZIP
│   └── LICENSE.txt
└── tests/
    └── test_batch_glb_origin.py    # Blender integration tests
```

Run these commands from the repository root, with `blender` available on your PATH. Alternatively, replace `blender` with the path to your Blender executable; a typical macOS installation uses `/Applications/Blender.app/Contents/MacOS/Blender`.

Build the installable ZIP:

```sh
blender --background --factory-startup --command extension build \
  --source-dir batch_glb_origin --output-dir .
```

Validate the package:

```sh
blender --background --factory-startup --command extension validate \
  batch_glb_origin-1.0.0.zip
```

Run the integration tests:

```sh
blender --background --factory-startup --python-exit-code 1 \
  --python tests/test_batch_glb_origin.py
```

The eight tests cover exported geometry and centering, scene preservation, parents and constraints, linked mesh data, modifiers, curves, shape keys, mirrored geometry and normals, materials and embedded textures, filename collisions, overwrite protection, failure recovery, and unrealized instances. They run in a fresh Blender process and use temporary output folders.

## License

Licensed under **GNU GPL version 3 or later**. See [LICENSE.txt](batch_glb_origin/LICENSE.txt).
