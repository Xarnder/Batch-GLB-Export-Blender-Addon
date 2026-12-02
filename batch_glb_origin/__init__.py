# SPDX-License-Identifier: GPL-3.0-or-later
"""Export selected objects as separate static GLBs with pivots and placement."""

from array import array
from pathlib import Path
import os
import re
import shutil
import tempfile
import traceback
import unicodedata

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Matrix, Vector

from .baking import BakeOptions, BakeResources, bake_materials
from .placement import placement_data, write_placement


SUPPORTED_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT'}
ORIGIN_MODES = [
    ('OBJECT', 'Blender Origin', "Keep each object's existing Blender origin as its local pivot"),
    ('GEOMETRY', 'Geometry Center', "Use the center of each object's local bounding box as its pivot"),
]
PLACEMENT_MODES = [
    ('SCENE', 'Original Scene', 'Keep the original scene layout in standard GLB node positions'),
    ('ORIGIN', 'World Origin', 'Export at zero; include metadata so your viewer can restore the layout'),
]
BAKE_RESOLUTIONS = [(str(size), f'{size} × {size}', '') for size in (256, 512, 1024, 2048, 4096)]
BAKE_UV_MODES = [
    ('AUTO', 'Automatic UVs', 'Create a separate non-overlapping UV map on the export copy'),
    ('EXISTING', 'Existing UVs', 'Use the render UV map; it must have non-overlapping islands within 0–1'),
]


def _filename_key(name):
    return unicodedata.normalize('NFC', name).casefold()


def _safe_stem(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', name).strip(' .')
    # Leave room for the extension and numeric suffix on common filesystems.
    name = name.encode('utf-8')[:180].decode('utf-8', errors='ignore')
    name = name.rstrip(' .') or 'Object'
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', name.split('.')[0], re.I):
        name = '_' + name
    return name


def _output_paths(objects, folder, overwrite):
    used = set() if overwrite else {_filename_key(p.name) for p in folder.iterdir()}
    paths = []
    for obj in objects:
        stem = _safe_stem(obj.name)
        filename = stem + '.glb'
        number = 1
        while _filename_key(filename) in used:
            filename = f'{stem}_{number:03d}.glb'
            number += 1
        used.add(_filename_key(filename))
        paths.append((obj, folder / filename))
    return paths


def _bounds_center(mesh):
    coordinates = array('f', [0.0]) * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get('co', coordinates)
    center = []
    for axis in range(3):
        values = coordinates[axis::3]
        center.append((min(values) + max(values)) * 0.5)
    return Vector(center)


def _center_mesh(mesh, world_matrix, origin_mode='GEOMETRY'):
    """Bake world rotation/scale around the chosen local pivot.

    Baking the linear matrix also preserves shear from transformed parents.
    Return the pivot's world position separately for node placement and metadata.
    """
    linear = world_matrix.to_3x3()
    center = _bounds_center(mesh) if origin_mode == 'GEOMETRY' else Vector()
    pivot_world = world_matrix @ center
    custom_normals = None
    if mesh.has_custom_normals:
        normal_matrix = linear.inverted_safe().transposed()
        # Keep normals by polygon/vertex so reversing winding is safe too.
        custom_normals = [
            {
                mesh.loops[i].vertex_index:
                (normal_matrix @ mesh.corner_normals[i].vector).normalized()
                for i in polygon.loop_indices
            }
            for polygon in mesh.polygons
        ]
    mesh.transform(linear.to_4x4() @ Matrix.Translation(-center))
    if linear.determinant() < 0.0:
        mesh.flip_normals()
    if custom_normals is not None:
        normals = [(0.0, 0.0, 0.0)] * len(mesh.loops)
        for polygon in mesh.polygons:
            for i in polygon.loop_indices:
                normals[i] = custom_normals[polygon.index][mesh.loops[i].vertex_index]
        mesh.normals_split_custom_set(normals)
    mesh.update()
    return pivot_world


def _ensure_exporter():
    try:
        bpy.ops.export_scene.gltf.get_rna_type()
    except (AttributeError, RuntimeError):
        import addon_utils
        addon_utils.enable('io_scene_gltf2', default_set=False)
        try:
            bpy.ops.export_scene.gltf.get_rna_type()
        except (AttributeError, RuntimeError) as exc:
            raise RuntimeError('Enable the built-in glTF 2.0 add-on in Preferences') from exc


def _run_gltf_export(filepath):
    return bpy.ops.export_scene.gltf(
        'EXEC_DEFAULT',
        filepath=str(filepath),
        check_existing=False,
        export_format='GLB',
        use_active_scene=True,
        use_selection=True,
        use_visible=False,
        use_renderable=False,
        use_active_collection=False,
        export_apply=False,  # The temporary mesh already includes modifiers.
        export_animations=False,
        export_current_frame=True,
        export_skins=False,
        export_morph=False,
        export_cameras=False,
        export_lights=False,
        export_materials='EXPORT',
        export_texcoords=True,
        export_normals=True,
        export_yup=True,
        will_save_settings=False,
    )


def _export_object(context, source, filepath, bake_options=None, origin_mode='OBJECT', placement_mode='SCENE'):
    """Export a disposable evaluated copy; never modify the source object."""
    window = context.window
    original_scene = window.scene
    original_view_layer = window.view_layer
    mesh = None
    export_object = None
    export_scene = None
    transform_parent = None
    bake_resources = BakeResources()
    try:
        depsgraph = context.evaluated_depsgraph_get()
        # Unrealized instances are separate geometry, not part of new_from_object.
        plain_curve = (
            source.type in {'CURVE', 'SURFACE', 'FONT'}
            and source.instance_type == 'NONE'
            and not any(mod.type == 'NODES' for mod in source.modifiers)
        )
        for instance in depsgraph.object_instances:
            if (instance.is_instance and instance.parent is not None
                    and instance.parent.original == source):
                # Blender 5.x exposes a plain curve's own tessellation as a
                # virtual mesh instance. new_from_object already includes it.
                if plain_curve and instance.object.original == source:
                    continue
                raise ValueError('Realize or convert instances to a mesh before exporting')
        evaluated = source.evaluated_get(depsgraph)
        world_matrix = evaluated.matrix_world.copy()
        mesh = bpy.data.meshes.new_from_object(
            evaluated, preserve_all_data_layers=True, depsgraph=depsgraph,
        )
        if mesh is None or not mesh.vertices or not mesh.polygons:
            raise ValueError('No mesh faces to export')
        # Preserve materials assigned to object slots as well as data slots.
        for i, slot in enumerate(evaluated.material_slots):
            if i < len(mesh.materials):
                mesh.materials[i] = slot.material
        # A scene copy makes external coordinate objects available to Cycles.
        # Its settings and view-layer selections are independent of the original.
        export_scene = original_scene.copy() if bake_options else bpy.data.scenes.new('__BatchGLB_Export__')
        export_scene.name = '__BatchGLB_Export__'
        export_scene.unit_settings.system = original_scene.unit_settings.system
        export_scene.unit_settings.scale_length = original_scene.unit_settings.scale_length
        export_scene.frame_set(original_scene.frame_current, subframe=original_scene.frame_subframe)
        export_object = bpy.data.objects.new(source.name + '_Export', mesh)
        export_scene.collection.objects.link(export_object)
        # Baking uses the source transform; export centering happens afterward.
        window.scene = export_scene
        window.view_layer = export_scene.view_layers[0]
        for obj in window.view_layer.objects:
            obj.select_set(False)
        window.view_layer.objects.active = export_object
        export_object.select_set(True)
        if bake_options:
            export_object.color = source.color
            export_object.pass_index = source.pass_index
            # Parent inverse can represent shear, unlike Object.location/rotation/scale.
            transform_parent = bpy.data.objects.new('__BatchGLB_Transform__', None)
            export_scene.collection.objects.link(transform_parent)
            export_object.parent = transform_parent
            export_object.matrix_parent_inverse = world_matrix
            if source.type == 'MESH':
                mesh.use_auto_texspace = False
                mesh.texspace_location = source.data.texspace_location
                mesh.texspace_size = source.data.texspace_size
            window.view_layer.update()
            bake_materials(context, export_object, bake_options, bake_resources)
            export_object.parent = None
            export_object.matrix_world = Matrix.Identity(4)
        pivot_world = _center_mesh(mesh, world_matrix, origin_mode)
        if placement_mode == 'SCENE':
            export_object.location = pivot_world
        window.view_layer.update()
        result = _run_gltf_export(filepath)
        if 'FINISHED' not in result or not filepath.is_file() or filepath.stat().st_size < 20:
            raise RuntimeError('The glTF exporter did not create a GLB file')
        write_placement(filepath, placement_data(source.name, pivot_world, origin_mode, placement_mode))
    finally:
        # The built-in exporter may change window.scene, including before errors.
        window.scene = original_scene
        window.view_layer = original_view_layer
        if export_object is not None:
            bpy.data.objects.remove(export_object, do_unlink=True)
        if mesh is not None:
            bpy.data.meshes.remove(mesh)
        if transform_parent is not None:
            bpy.data.objects.remove(transform_parent, do_unlink=True)
        if export_scene is not None:
            bpy.data.scenes.remove(export_scene)
        bake_resources.cleanup()
        context.window_manager.progress_end()


def _publish_file(staged, destination, overwrite):
    if overwrite:
        # Replace only after a complete successful export.
        os.replace(staged, destination)
        return
    # Exclusive creation also protects a file added since names were planned.
    created = False
    try:
        with destination.open('xb') as output:
            created = True
            with staged.open('rb') as source:
                shutil.copyfileobj(source, output)
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


class BATCHGLB_PG_settings(bpy.types.PropertyGroup):
    origin_mode: EnumProperty(name='Object Pivot', items=ORIGIN_MODES, default='OBJECT')
    placement_mode: EnumProperty(name='Placement', items=PLACEMENT_MODES, default='SCENE')
    directory: StringProperty(
        name='Export Folder', subtype='DIR_PATH',
        description='Folder for the individual GLB files; saved with this blend file',
    )
    overwrite: BoolProperty(
        name='Overwrite Existing Files', default=False,
        description='Replace matching GLBs; when disabled, add _001, _002, etc. to avoid overwriting',
    )
    bake_materials: BoolProperty(
        name='Bake Procedural Materials', default=False,
        description='Bake each material to image textures with Cycles and embed them in the GLB',
    )
    bake_resolution: EnumProperty(name='Texture Size', items=BAKE_RESOLUTIONS, default='1024')
    bake_samples: IntProperty(
        name='Bake Samples', default=16, min=1, max=256,
        description='More samples improve baking quality but take longer',
    )
    bake_uv_mode: EnumProperty(name='Bake UVs', items=BAKE_UV_MODES, default='AUTO')
    last_result: StringProperty(name='Last Export', options={'SKIP_SAVE'})


class BATCHGLB_OT_export(bpy.types.Operator):
    bl_idname = 'export_scene.batch_glb_origin'
    bl_label = 'Export Selected GLBs'
    bl_description = (
        'Export one GLB per selected object with individual pivots and saved scene placement. '
        'Original objects and origins stay unchanged'
    )

    directory: StringProperty(name='Export Folder', subtype='DIR_PATH')
    origin_mode: EnumProperty(name='Object Pivot', items=ORIGIN_MODES, default='OBJECT')
    placement_mode: EnumProperty(name='Placement', items=PLACEMENT_MODES, default='SCENE')
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})
    overwrite: BoolProperty(
        name='Overwrite Existing Files', default=False,
        description='Otherwise use numbered filenames when a file already exists',
    )
    bake_materials: BoolProperty(name='Bake Procedural Materials', default=False)
    bake_resolution: EnumProperty(name='Texture Size', items=BAKE_RESOLUTIONS, default='1024')
    bake_samples: IntProperty(name='Bake Samples', default=16, min=1, max=256)
    bake_uv_mode: EnumProperty(name='Bake UVs', items=BAKE_UV_MODES, default='AUTO')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Switch to Object Mode first')
            return False
        if context.window is None or not any(obj.type in SUPPORTED_TYPES for obj in context.selected_objects):
            cls.poll_message_set('Select at least one mesh, curve, surface, or text object')
            return False
        return True

    def invoke(self, context, event):
        settings = context.scene.batch_glb_origin
        self.directory = settings.directory
        self.overwrite = settings.overwrite
        self.origin_mode = settings.origin_mode
        self.placement_mode = settings.placement_mode
        for name in ('bake_materials', 'bake_resolution', 'bake_samples', 'bake_uv_mode'):
            setattr(self, name, getattr(settings, name))
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        self.layout.prop(self, 'overwrite')
        self.layout.prop(self, 'origin_mode')
        self.layout.prop(self, 'placement_mode')
        _draw_bake_settings(self.layout, self)
        self.layout.label(text='One GLB per object with its own pivot')
        self.layout.label(text='Static geometry at the current frame')

    def execute(self, context):
        settings = context.scene.batch_glb_origin
        directory = self.directory or settings.directory
        if not directory.strip():
            self.report({'ERROR'}, 'Choose an export folder first')
            return {'CANCELLED'}
        if directory.startswith('//') and not bpy.data.filepath:
            self.report({'ERROR'}, 'Save the blend file first or choose an absolute export folder')
            return {'CANCELLED'}

        objects = sorted(
            (obj for obj in context.selected_objects if obj.type in SUPPORTED_TYPES),
            key=lambda obj: obj.name.casefold(),
        )
        skipped = len(context.selected_objects) - len(objects)
        try:
            _ensure_exporter()
            folder = Path(bpy.path.abspath(os.path.expanduser(directory))).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            paths = _output_paths(objects, folder, self.overwrite)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        settings.directory = str(folder) + os.sep
        settings.overwrite = self.overwrite
        settings.origin_mode = self.origin_mode
        settings.placement_mode = self.placement_mode
        for name in ('bake_materials', 'bake_resolution', 'bake_samples', 'bake_uv_mode'):
            setattr(settings, name, getattr(self, name))
        bake_options = (
            BakeOptions(int(self.bake_resolution), self.bake_samples, self.bake_uv_mode)
            if self.bake_materials else None
        )
        succeeded = 0
        failed = 0
        try:
            with tempfile.TemporaryDirectory(prefix='.batch_glb_', dir=folder) as staging:
                for obj, destination in paths:
                    staged = Path(staging) / destination.name
                    try:
                        _export_object(context, obj, staged, bake_options=bake_options,
                                       origin_mode=self.origin_mode, placement_mode=self.placement_mode)
                        _publish_file(staged, destination, self.overwrite)
                        succeeded += 1
                    except Exception as exc:
                        failed += 1
                        self.report({'WARNING'}, f'{obj.name}: {exc}')
                        traceback.print_exc()
        except Exception as exc:
            self.report({'ERROR'}, f'Unable to write export files: {exc}')
            settings.last_result = f'{succeeded} exported; batch interrupted'
            return {'CANCELLED'}

        summary = f'{succeeded} GLB(s) exported'
        if skipped:
            summary += f'; {skipped} unsupported object(s) skipped'
        if failed:
            summary += f'; {failed} failed (see reports)'
        settings.last_result = summary
        self.report({'INFO' if not failed else 'WARNING'}, summary)
        return {'FINISHED'} if succeeded else {'CANCELLED'}


class BATCHGLB_PT_panel(bpy.types.Panel):
    bl_label = 'Batch GLB Export'
    bl_idname = 'BATCHGLB_PT_panel'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Batch GLB'

    def draw(self, context):
        layout = self.layout
        settings = context.scene.batch_glb_origin
        count = sum(obj.type in SUPPORTED_TYPES for obj in context.selected_objects)
        layout.label(text=f'{count} object(s) ready', icon='OUTLINER_OB_MESH')
        layout.prop(settings, 'directory', text='Folder')
        layout.prop(settings, 'overwrite')
        layout.prop(settings, 'origin_mode')
        layout.prop(settings, 'placement_mode')
        _draw_bake_settings(layout, settings)
        row = layout.row()
        row.scale_y = 1.5
        row.operator_context = 'EXEC_DEFAULT'
        operator = row.operator(BATCHGLB_OT_export.bl_idname, icon='EXPORT')
        operator.directory = settings.directory
        operator.overwrite = settings.overwrite
        operator.origin_mode = settings.origin_mode
        operator.placement_mode = settings.placement_mode
        for name in ('bake_materials', 'bake_resolution', 'bake_samples', 'bake_uv_mode'):
            setattr(operator, name, getattr(settings, name))
        if context.mode != 'OBJECT':
            layout.label(text='Switch to Object Mode', icon='INFO')
        layout.label(text='Individual pivots and saved placement')
        layout.label(text='Static meshes at current frame')
        if settings.last_result:
            layout.separator()
            layout.label(text=settings.last_result, icon='INFO')


def _draw_bake_settings(layout, settings):
    layout.prop(settings, 'bake_materials')
    if settings.bake_materials:
        column = layout.column(align=True)
        column.prop(settings, 'bake_resolution')
        column.prop(settings, 'bake_samples')
        column.prop(settings, 'bake_uv_mode')
        column.label(text='Baking may take several minutes', icon='TIME')


def _export_menu(self, context):
    self.layout.operator(BATCHGLB_OT_export.bl_idname, text='Batch GLB at Origin (.glb)')


CLASSES = (BATCHGLB_PG_settings, BATCHGLB_OT_export, BATCHGLB_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.batch_glb_origin = PointerProperty(type=BATCHGLB_PG_settings)
    bpy.types.TOPBAR_MT_file_export.append(_export_menu)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_export_menu)
    del bpy.types.Scene.batch_glb_origin
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == '__main__':
    register()
