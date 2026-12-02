Batch GLB at Origin — 1.2.0
===========================

Install (Blender 4.2 or newer)
----------------------------
1. Keep batch_glb_origin-1.2.0.zip zipped.
2. Open Edit > Preferences > Add-ons.
3. Use the top-right drop-down > Install from Disk.
4. Choose the ZIP and install. Enable "Batch GLB at Origin" if needed.

Use
---
1. In Object Mode, select the objects you want to export.
2. In the 3D Viewport, press N and open the "Batch GLB" tab.
3. Choose a Folder using the folder icon.
4. Choose Object Pivot: Blender Origin, Placement: Original Scene.
5. For procedural materials, enable "Bake Procedural Materials".
6. Click "Export Selected GLBs".

Alternatively, use File > Export > Batch GLB at Origin (.glb), then choose
a directory in the file browser. F3 > Export Selected GLBs works too.

What it does
------------
Each selected mesh, curve, surface, or text object becomes its own GLB file,
named after the object. Cameras, lights, empties and other unsupported types
are skipped. Only each selected object's own geometry is included; children
are separate objects and must be selected if you want their own files.

For each object, the add-on evaluates its geometry at the current frame,
including viewport-enabled modifiers and the current pose/shape-key mix.
Object Pivot defaults to Blender Origin, keeping the existing pivot. Geometry
Center instead uses the evaluated local bounding-box center.

Placement defaults to Original Scene, using the original pivot position as the
GLB node translation. World Origin exports at zero, with the original position
saved in extras.batch_glb metadata. Geometry Center + World Origin gives the
centered behavior from versions 1.0 and 1.1.

World rotation, scale, and parent shear are baked into geometry; the export
node has identity rotation and unit scale. The pivot point is preserved, but
its local axes align with the exported world axes. Do not apply the original
Blender world matrix again.

The 3d Apartment Tour viewer restores metadata positions automatically.
Three.js exposes extras as object.userData.batch_glb. scenePosition is already
Y-up: Blender (x, y, z) becomes (x, z, -y). Assign the saved position to the
marked asset root, not the outer gltf.scene group; do not add it twice.
Old centered exports have no placement data and need to be re-exported.
See the repository README and examples/threejs-placement.mjs for integration.

All changes happen on a disposable mesh in a temporary scene. Your actual
objects, mesh data, origins, transforms, parents, modifiers, selection, active
object, current frame, and 3D cursor stay as they were. Temporary data is
removed even if an export fails. A failed object does not stop the other
objects from exporting.

Files and materials
-------------------
Existing files are preserved by default: repeated names receive _001, _002,
etc. Enable "Overwrite Existing Files" to replace matching files instead.
An existing file is only replaced after its new GLB has exported successfully.
Invalid filename characters become underscores; naming collisions within a
batch always receive distinct names. Missing destination folders are created.

Materials, UVs, normals, and supported image textures are handled by Blender's
built-in glTF exporter. Textures are embedded in the GLB.

Bake procedural materials
-------------------------
Enable "Bake Procedural Materials" to bake each material for each object into
image textures before export. The source materials and node groups stay intact.

Texture Size: 256, 512, 1024 (default), 2048, or 4096 pixels per map/material.
Bake Samples: 16 by default; increase for quality at the cost of baking time.
Bake UVs: Automatic UVs creates a separate unwrap on the temporary mesh while
preserving source UVs used by existing textures. Existing UVs uses the render
UV map, which must have non-overlapping islands within the 0–1 UV square.

Baked channels include base color, roughness, metallic, alpha, emission, and
tangent-space normals/bump. Linked transmission, coat, specular, and anisotropy
inputs are also baked for glTF extensions. Constants remain material values.
Alpha is packed into base color. Bright emission uses emissive strength.

Baking runs in Cycles on the CPU, at the original position/transform before
centering. The original render settings, materials, images, and UVs remain
unchanged. Bake settings are saved with the blend file. Start at 1024 pixels;
large batches or high resolutions can take several minutes.

Supported surfaces resolve to one Principled BSDF, including inside nested
node groups. Noise Texture and other procedural textures, ramps, mapping, and math/mix color nodes
feeding supported Principled inputs are supported. Mix Shader/Add Shader
closures, other surface shaders, linked displacement, or unsupported linked
Principled inputs are reported as errors for that object. Apply displacement
to geometry or use a Bump node instead.

View-dependent or lighting-dependent effects, object-random values, and
undeformed Generated coordinates on deformed meshes may differ on the evaluated
copy. glTF shader limitations still apply; verify these materials after export.
With baking off, the normal Blender glTF material export behavior is retained.

Scope
-----
These are static assets, not animated/rigged exports. Shape keys and armature
deformation are baked at the current frame; animation, skins, and morph targets
are not exported. Geometry Nodes/particle/vertex instances must be realized or
converted to actual mesh geometry first; objects with unrealized instances
are reported as failed rather than silently exporting incomplete geometry.
Loose vertices/edges without faces are not exported.

Bounding-box center refers to the object's local geometry, before its world
rotation and scale. For an asymmetric rotated object this need not equal the
center of its world-axis-aligned bounding box.

The folder and overwrite setting are stored with the blend file when saved.
Blender-relative // folders require a saved blend file; an absolute folder
works in an unsaved project.

Requires Blender's bundled glTF 2.0 exporter. No downloads or third-party
Python packages are needed. Tested using Blender 5.2.3 LTS on macOS.

Source references
-----------------
Installation:
https://docs.blender.org/manual/en/5.0/editors/preferences/extensions.html
Export API:
https://docs.blender.org/api/5.2/bpy.ops.export_scene.html
Evaluated geometry:
https://docs.blender.org/api/4.5/bpy.types.BlendDataMeshes.html
Texture baking:
https://docs.blender.org/api/5.0/bpy.ops.object.html#bpy.ops.object.bake

License: GNU GPL version 3 or later. See LICENSE.txt.
