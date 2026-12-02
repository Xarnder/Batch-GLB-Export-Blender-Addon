# Batch-GLB-Export-Blender-Addon

Export selected Blender objects as separate GLBs with their own pivots, original scene positions, and optional baked procedural textures.

**Batch GLB at Origin** exports temporary evaluated copies. Version 1.2 defaults to preserving each existing Blender origin and placing the GLB in its original scene position. Centered exports are still available. Your original objects, materials, origins, and selection stay unchanged.

**Requires Blender 4.2 or newer. Tested in Blender 5.2.3 LTS on macOS.**

## Install

1. **[Download batch_glb_origin-1.2.0.zip](https://github.com/Xarnder/Batch-GLB-Export-Blender-Addon/raw/refs/heads/main/batch_glb_origin-1.2.0.zip)** and keep it zipped.
2. In Blender, open **Edit → Preferences → Add-ons**.
3. Open the drop-down menu in the top right and choose **Install from Disk**.
4. Select the ZIP and install it. Enable **Batch GLB at Origin** if needed.

Use the add-on ZIP linked above for installation; GitHub's **Code → Download ZIP** downloads the entire source repository.

## Use

1. Switch to **Object Mode** and select the objects you want to export.
2. In the 3D Viewport, press **N** and open the **Batch GLB** tab.
3. Choose an export **Folder** using the folder icon.
4. Keep **Object Pivot: Blender Origin** and **Placement: Original Scene** to preserve your layout.
5. For procedural materials, enable **Bake Procedural Materials** and choose a texture size.
6. Click **Export Selected GLBs**.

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
- Preserve existing Blender pivots, or use each local geometry bounding-box center.
- Keep the original scene placement, or export at zero with embedded placement metadata.
- Visible world orientation and size preserved, including parent transforms.
- Viewport-enabled modifiers and the current pose or shape-key mix baked into static geometry.
- Materials, UVs, normals, and supported image textures exported through Blender's built-in glTF exporter, with textures embedded in the GLB.
- Optional Cycles baking of procedural materials, with automatic UVs and a texture size per material.
- Folder selection, pivot, placement, overwrite options, and bake settings stored with the blend file when saved.
- Temporary data cleaned up after an export, including when it fails; other objects in the batch continue exporting.

## Pivots and scene placement

A GLB can store geometry relative to an object's pivot **and** a node position that places that object in the scene. Those are separate things. Load the separate files together and their node positions reconstruct the layout.

| Setting | Default | Alternative |
| --- | --- | --- |
| Object Pivot | **Blender Origin** keeps the existing object origin. | **Geometry Center** uses the evaluated mesh's local bounding-box center. |
| Placement | **Original Scene** stores the original pivot position as a standard GLB node translation. | **World Origin** sets the node translation to zero; the saved position remains in metadata. |

Use **Blender Origin + Original Scene** for the apartment viewer. For the original fully centered behavior, choose **Geometry Center + World Origin**.

For each selected object, the add-on:

1. Creates a temporary mesh from its evaluated geometry at the current frame.
2. If enabled, bakes materials at the source position and transform, before changing geometry coordinates.
3. Expresses the geometry relative to the chosen pivot, baking world rotation, scale, and parent shear into the vertices.
4. Places the export node at the original pivot position or zero, according to Placement.
5. Exports the GLB, embeds its original placement, and removes temporary data.

The exported pivot point is preserved; the exported rotation is identity and scale is one because orientation and size are already in the geometry. Local axis orientation is therefore aligned with the exported world axes. Do not apply the original Blender world matrix again.

Source objects, mesh data, origins, transforms, parents, modifiers, constraints, selection, frame, view layer, and 3D cursor remain intact. Geometry Center is measured before world rotation and scale, so it can differ from a world-axis-aligned bounding-box center.

### Three.js integration

The **3d Apartment Tour** page loads multiple GLBs, restores saved placement, and supports orbit/walk navigation, selecting, hiding, focusing, moving, rotating, and restoring individual assets. Its default apartment is an original 19-object demo.

The exported asset root has `extras.batch_glb`, which Three.js exposes as `object.userData.batch_glb`:

```json
{
  "schemaVersion": 1,
  "objectName": "Chair",
  "pivotMode": "OBJECT",
  "placement": "SCENE",
  "coordinateSystem": "glTF_Y_UP",
  "scenePosition": [2, 3, -4],
  "rotationScaleBaked": true
}
```

`scenePosition` is the chosen pivot in glTF/Three.js Y-up coordinates: Blender `(x, y, z)` becomes `(x, z, -y)`. It uses the same units as the exported vertices. No second axis conversion or transform is needed. Unrelated Blender custom properties are not included.

Use [examples/threejs-placement.mjs](examples/threejs-placement.mjs) with your own loader:

```js
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { prepareAssetRoot } from './threejs-placement.mjs';

const loader = new GLTFLoader();
const gltf = await loader.loadAsync('Chair.glb');
const { root } = prepareAssetRoot(gltf);
scene.add(root); // The destination group should have an identity transform.
// Attach selection or transform controls to root, not gltf.scene.
```

The helper finds the marked asset root (which can contain several material meshes) and **assigns** the saved position. This handles Original Scene and World Origin files without doubling the offset. It never recenters or rescales geometry. Plain GLBs keep their existing transforms.

Version 1.0/1.1 centered files do not contain the original positions. Re-export those files from Blender with 1.2 to reconstruct their layout. Refreshing the web viewer clears locally imported files; it does not upload them.

See the [glTF node transform specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#transformations) and [Three.js GLTFLoader](https://threejs.org/docs/pages/GLTFLoader.html).

## Bake procedural materials

Enable **Bake Procedural Materials** in the sidebar or export file browser. Each used material is baked separately for each object, and its images are embedded in the GLB. Shared source materials remain unchanged.

| Setting | Default | Behavior |
| --- | --- | --- |
| Bake Procedural Materials | Off | Enable to turn procedural shader inputs into image textures. |
| Texture Size | 1024 × 1024 | Choose 256, 512, 1024, 2048, or 4096 pixels per map, per material. |
| Bake Samples | 16 | Increase for higher bake quality; higher values take longer. |
| Bake UVs | Automatic UVs | Create a separate UV map on the export copy. Existing UVs remain available to source textures. |

**Existing UVs** uses the object's render UV map. Its islands must be non-overlapping and contained within the 0–1 UV square. Automatic UVs works on objects that have no UV map and avoids modifying your original UVs.

The baker captures **base color, metallic, roughness, alpha, emission, and tangent-space normals**, including procedural bump detail. Linked transmission, coat weight/roughness/normal, specular level/tint, and anisotropy inputs are also baked for the corresponding glTF material extensions. Constant inputs are retained as values, so unnecessary maps are avoided. Alpha is packed into base color, and Blender's exporter packs metallic and roughness for glTF. Bright emission is preserved using the glTF emissive-strength extension.

Baking uses **Cycles on the CPU** in a temporary scene. Your render engine, bake settings, source materials, node groups, and images are preserved. Texture baking can take several minutes for large objects, many materials, or high resolutions; start at 1024 pixels and increase if needed.

### Supported material layouts

The active material surface must resolve to a **Principled BSDF**, including one inside nested shader node groups. **Noise Texture**, other procedural textures, color ramps, math/mix nodes, and mappings feeding its supported inputs are baked. A shader group's procedural inputs and outputs are supported.

Mix Shader/Add Shader closures, non-Principled surface shaders, linked displacement outputs, and linked Principled inputs without a supported export mapping produce a clear error for that object. Connect a supported Principled surface, or apply displacement to geometry/use a Bump node before baking. This distinction concerns shader closures; mixing colors or procedural textures that feed Principled inputs is supported.

glTF cannot reproduce every Blender shading feature. View-dependent effects, lighting-dependent nodes, object-random values, and undeformed Generated coordinates on deformed meshes may differ on the evaluated copy. Check those materials after export. Unlinked shader parameters are retained where Blender's glTF exporter supports them; the exported asset remains static.

## Filenames and overwriting

Files use the object names with a `.glb` extension. Invalid filename characters become underscores, and naming collisions within a batch receive distinct filenames.

By default, existing files are preserved: another export of `Chair` produces `Chair_001.glb`, then `Chair_002.glb`, and so on. Enable **Overwrite Existing Files** to replace matching files. An existing file is replaced only after the new GLB has exported successfully.

Missing destination folders are created automatically. Blender-relative `//` paths require a saved blend file; absolute paths work in unsaved projects.

## Supported scope

- Exports are **static assets at the current frame**. Animations, armatures as rigs, skins, and morph targets are not included.
- Geometry Nodes, particle, or vertex instances must be realized or converted to mesh geometry first. Objects with unrealized instances are reported as failed.
- Cameras, lights, empties, and other unsupported object types are skipped.
- Geometry without mesh faces, such as loose vertices or edges, is not exported.
- With baking disabled, Blender's normal glTF material limitations apply. With baking enabled, the supported shader inputs described above are converted to textures.

The add-on uses Blender's bundled glTF 2.0 exporter and requires no additional Python packages or downloads.

## Troubleshooting

| Issue | What to check |
| --- | --- |
| Imported models overlap at zero | Re-export old centered files with 1.2. Choose Original Scene, or use the metadata helper for World Origin files. |
| Rotation uses the scene origin | Select the marked asset root, not the outer `gltf.scene` wrapper. |
| Export button is disabled | Use Object Mode and select at least one supported object. |
| No Batch GLB tab | Enable the add-on in Preferences, then press N in the 3D Viewport. |
| “Choose an export folder first” | Set the Folder field before clicking the export button. |
| Relative folder fails in a new project | Save the blend file or choose an absolute folder. |
| “Realize or convert instances” | Add Realize Instances to the relevant Geometry Nodes output, or convert the instances to actual mesh objects. |
| “No mesh faces to export” | Ensure the object produces surface geometry; an un-beveled curve may need bevel or extrusion. |
| “No UV map” while baking | Choose Automatic UVs, or create a render UV map first. |
| “Baking needs a Principled BSDF surface” | Connect a Principled shader to the active material output. It may be inside node groups. |
| “Cannot bake these Principled inputs” | The report names the unsupported linked inputs; simplify those inputs or use another export approach for that shader. |
| An object fails to export | Check Blender's reports for the object name and error. Successful exports from the rest of the batch are retained. |

## Source and development

```text
.
├── README.md
├── batch_glb_origin-1.2.0.zip       # Latest installable extension
├── batch_glb_origin/
│   ├── __init__.py                 # Add-on implementation
│   ├── baking.py                   # Material baking and texture conversion
│   ├── placement.py                # Embedded GLB placement metadata
│   ├── blender_manifest.toml      # Extension metadata
│   ├── README.txt                 # Instructions bundled in the ZIP
│   └── LICENSE.txt
├── examples/
│   ├── threejs-placement.mjs       # Three.js asset-root helper
│   └── create_apartment_demo.py    # Original demo asset generator
└── tests/
    ├── test_batch_glb_origin.py    # Export integration tests
    ├── test_material_baking.py     # Cycles baking and embedded texture tests
    └── test_scene_placement.py     # Pivots, layout, metadata, failure recovery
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
  batch_glb_origin-1.2.0.zip
```

Run the integration tests:

```sh
blender --background --factory-startup --python-exit-code 1 \
  --python tests/test_batch_glb_origin.py

blender --background --factory-startup --python-exit-code 1 \
  --python tests/test_material_baking.py

blender --background --factory-startup --python-exit-code 1 \
  --python tests/test_scene_placement.py
```

The export tests cover geometry and centering, scene preservation, parents and constraints, linked mesh data, modifiers, curves, shape keys, mirrored geometry and normals, materials and embedded textures, filename collisions, overwrite protection, failure recovery, and unrealized instances. The material tests run real Cycles bakes, decode PNGs embedded in the GLB, and check PBR channels, emission brightness, nested groups, UV and coordinate preservation, and cleanup after failures. The placement tests check both pivots and placement modes, parent shear, mirroring, display units, defaults, scene preservation, and safe failure handling. All 18 tests run in fresh Blender processes and use temporary output folders. Set `BATCH_GLB_FIXTURE_DIR` when running the placement tests to retain fixtures for the viewer’s real GLTFLoader tests.

The baking workflow uses Blender's [Cycles baking API](https://docs.blender.org/api/5.0/bpy.ops.object.html#bpy.ops.object.bake).

## License

Licensed under **GNU GPL version 3 or later**. See [LICENSE.txt](batch_glb_origin/LICENSE.txt).
