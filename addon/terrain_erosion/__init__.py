"""Terrain with erosion: the one thing Prisma3D has and Blender does not.

Blender ships a Displace modifier and noise textures, but nothing that carves
valleys. This add-on generates a heightmap and runs droplet-based hydraulic
erosion over it, so ridges form, sediment collects in the low ground, and the
result looks like land instead of a bumpy plane.

Pure Python plus numpy (Blender bundles numpy), so it needs no extra binaries.
"""

bl_info = {
    "name": "Terrain Erosion",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Terrain",
    "description": "Procedural terrain with hydraulic erosion",
    "category": "Add Mesh",
}

import math
import random

import bpy
import numpy as np
from bpy.props import FloatProperty, IntProperty, EnumProperty

PRESETS = {
    'MOUNTAINS': dict(roughness=0.62, octaves=6, droplets=60000, erode=0.30, deposit=0.28),
    'HILLS': dict(roughness=0.45, octaves=4, droplets=40000, erode=0.22, deposit=0.30),
    'PLATEAU': dict(roughness=0.30, octaves=3, droplets=25000, erode=0.14, deposit=0.34),
    'ISLANDS': dict(roughness=0.52, octaves=5, droplets=50000, erode=0.26, deposit=0.26),
}


def _value_noise(shape, octaves, roughness, seed):
    """Cheap fractal noise: random grids, upsampled and summed."""
    rng = np.random.default_rng(seed)
    total = np.zeros(shape, dtype=np.float64)
    amplitude = 1.0
    total_amp = 0.0
    for octave in range(octaves):
        cells = 2 ** (octave + 2)
        grid = rng.random((cells + 1, cells + 1))
        # Bilinear upsample the coarse grid to the full resolution.
        ys = np.linspace(0, cells, shape[0], endpoint=False)
        xs = np.linspace(0, cells, shape[1], endpoint=False)
        y0 = np.floor(ys).astype(int)
        x0 = np.floor(xs).astype(int)
        fy = (ys - y0)[:, None]
        fx = (xs - x0)[None, :]
        a = grid[y0][:, x0]
        b = grid[y0][:, x0 + 1]
        c = grid[y0 + 1][:, x0]
        d = grid[y0 + 1][:, x0 + 1]
        layer = (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy
        total += layer * amplitude
        total_amp += amplitude
        amplitude *= roughness
    total /= max(total_amp, 1e-9)
    return total


def _erode(heights, droplets, erode_rate, deposit_rate, evaporation=0.02, inertia=0.05, steps=48):
    """Droplet erosion: each drop rolls downhill, cutting and dropping sediment."""
    res_y, res_x = heights.shape
    rng = random.Random(12345)
    sediment = 0.0
    radius = 3
    for _ in range(droplets):
        x = rng.uniform(0, res_x - 2)
        y = rng.uniform(0, res_y - 2)
        dx = dy = 0.0
        speed = 1.0
        water = 1.0
        carried = 0.0
        for _step in range(steps):
            ix, iy = int(x), int(y)
            if ix < 0 or iy < 0 or ix >= res_x - 1 or iy >= res_y - 1:
                break
            # Bilinear gradient.
            fx, fy = x - ix, y - iy
            h = heights
            grad_x = (h[iy, ix + 1] - h[iy, ix]) * (1 - fy) + (h[iy + 1, ix + 1] - h[iy + 1, ix]) * fy
            grad_y = (h[iy + 1, ix] - h[iy, ix]) * (1 - fx) + (h[iy + 1, ix + 1] - h[iy, ix + 1]) * fx
            dx = dx * inertia - grad_x * (1 - inertia)
            dy = dy * inertia - grad_y * (1 - inertia)
            length = math.hypot(dx, dy)
            if length < 1e-6:
                break
            dx /= length
            dy /= length
            x += dx
            y += dy

            height_here = h[iy, ix]
            height_next = h[int(y), int(x)]
            delta = height_next - height_here
            capacity = max(-delta, 0.0) * speed * water

            if carried > capacity or delta > 0:
                amount = min(delta, carried) if delta > 0 else carried * deposit_rate
                amount = max(amount, 0.0)
                _deposit(h, ix, iy, amount, radius)
                carried -= amount
            else:
                amount = min(capacity - carried, -delta) * erode_rate
                _dig(h, ix, iy, amount, radius)
                carried += amount

            speed = math.sqrt(max(speed * speed - delta * 2.0, 0.05))
            water *= (1.0 - evaporation)
            if water < 0.01:
                break
    return heights


def _deposit(h, ix, iy, amount, radius):
    res_y, res_x = h.shape
    y0, y1 = max(0, iy - radius), min(res_y, iy + radius + 1)
    x0, x1 = max(0, ix - radius), min(res_x, ix + radius + 1)
    h[y0:y1, x0:x1] += amount / max((y1 - y0) * (x1 - x0), 1)


def _dig(h, ix, iy, amount, radius):
    res_y, res_x = h.shape
    y0, y1 = max(0, iy - radius), min(res_y, iy + radius + 1)
    x0, x1 = max(0, ix - radius), min(res_x, ix + radius + 1)
    h[y0:y1, x0:x1] -= amount / max((y1 - y0) * (x1 - x0), 1)


def build_terrain(resolution, size, height, preset, seed, droplets, erode, deposit, name="Terrain"):
    heights = _value_noise((resolution, resolution), PRESETS[preset]['octaves'],
                           PRESETS[preset]['roughness'], seed)
    # Island preset falls off towards the edges, the others stay level.
    if preset == 'ISLANDS':
        ys = np.linspace(-1, 1, resolution)[:, None]
        xs = np.linspace(-1, 1, resolution)[None, :]
        falloff = np.clip(1.0 - (xs ** 2 + ys ** 2) * 0.85, 0.0, 1.0)
        heights *= falloff
    heights *= height

    heights = _erode(heights, droplets, erode, deposit)
    heights = np.clip(heights, 0.0, None)

    step = size / (resolution - 1)
    verts = []
    for iy in range(resolution):
        for ix in range(resolution):
            verts.append((ix * step - size / 2.0, iy * step - size / 2.0, float(heights[iy, ix])))
    faces = []
    for iy in range(resolution - 1):
        for ix in range(resolution - 1):
            a = iy * resolution + ix
            faces.append((a, a + 1, a + resolution + 1, a + resolution))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    for poly in mesh.polygons:
        poly.use_smooth = True
    return obj, heights


class TERRAIN_OT_generate(bpy.types.Operator):
    bl_idname = "terrain.generate"
    bl_label = "Generate terrain"
    bl_description = "Build an eroded terrain mesh"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(
        name="Preset",
        items=[(k, k.title(), "") for k in PRESETS],
        default='MOUNTAINS',
    )
    resolution: IntProperty(name="Resolution", default=192, min=32, max=512, step=32)
    size: FloatProperty(name="Size (m)", default=200.0, min=1.0, max=5000.0)
    height: FloatProperty(name="Height (m)", default=35.0, min=0.1, max=1000.0)
    seed: IntProperty(name="Seed", default=7, min=0, max=100000)
    droplets: IntProperty(name="Droplets", default=45000, min=0, max=300000, step=5000)
    erode: FloatProperty(name="Erosion", default=0.28, min=0.0, max=1.0, step=1)
    deposit: FloatProperty(name="Deposit", default=0.28, min=0.0, max=1.0, step=1)

    def execute(self, context):
        obj, heights = build_terrain(
            self.resolution, self.size, self.height, self.preset, self.seed,
            self.droplets, self.erode, self.deposit,
        )
        obj["terrain_min"] = float(heights.min())
        obj["terrain_max"] = float(heights.max())
        self.report({'INFO'}, f"{obj.name}: {len(obj.data.vertices)} verts, peak {heights.max():.1f} m")
        return {'FINISHED'}


class TERRAIN_OT_preset(bpy.types.Operator):
    bl_idname = "terrain.preset"
    bl_label = "Use preset"
    bl_description = "Fill in the numbers for a landscape type"

    preset: EnumProperty(name="Preset", items=[(k, k.title(), "") for k in PRESETS], default='MOUNTAINS')

    def execute(self, context):
        scene = context.scene
        for key, value in PRESETS[self.preset].items():
            if key == "droplets":
                scene.terrain_droplets = value
            elif key == "erode":
                scene.terrain_erode = value
            elif key == "deposit":
                scene.terrain_deposit = value
        scene.terrain_preset = self.preset
        return {'FINISHED'}


class TERRAIN_PT_panel(bpy.types.Panel):
    bl_label = "Terrain Erosion"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Terrain"

    def draw(self, context):
        scene = context.scene
        layout = self.layout
        prefs = context.preferences.addons.get("touch_ui")
        scale = prefs.preferences.button_scale if prefs else 1.5

        col = layout.column(align=True)
        col.prop(scene, "terrain_preset", text="")
        sub = col.column(align=True)
        sub.scale_y = scale * 0.85
        for key in PRESETS:
            op = sub.operator("terrain.preset", text=key.title())
            op.preset = key

        box = layout.box()
        box.prop(scene, "terrain_resolution")
        box.prop(scene, "terrain_size")
        box.prop(scene, "terrain_height")
        box.prop(scene, "terrain_seed")
        box.prop(scene, "terrain_droplets")
        box.prop(scene, "terrain_erode")
        box.prop(scene, "terrain_deposit")

        col = layout.column(align=True)
        col.scale_y = scale
        col.operator("terrain.generate", text="Generate", icon='MESH_GRID')


classes = (TERRAIN_OT_generate, TERRAIN_OT_preset, TERRAIN_PT_panel)


def register():
    bpy.types.Scene.terrain_preset = EnumProperty(
        name="Preset", items=[(k, k.title(), "") for k in PRESETS], default='MOUNTAINS')
    bpy.types.Scene.terrain_resolution = IntProperty(name="Resolution", default=192, min=32, max=512, step=32)
    bpy.types.Scene.terrain_size = FloatProperty(name="Size (m)", default=200.0, min=1.0, max=5000.0)
    bpy.types.Scene.terrain_height = FloatProperty(name="Height (m)", default=35.0, min=0.1, max=1000.0)
    bpy.types.Scene.terrain_seed = IntProperty(name="Seed", default=7, min=0, max=100000)
    bpy.types.Scene.terrain_droplets = IntProperty(name="Droplets", default=45000, min=0, max=300000, step=5000)
    bpy.types.Scene.terrain_erode = FloatProperty(name="Erosion", default=0.28, min=0.0, max=1.0, step=1)
    bpy.types.Scene.terrain_deposit = FloatProperty(name="Deposit", default=0.28, min=0.0, max=1.0, step=1)
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
    for prop in ("terrain_preset", "terrain_resolution", "terrain_size", "terrain_height",
                 "terrain_seed", "terrain_droplets", "terrain_erode", "terrain_deposit"):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)


if __name__ == "__main__":
    register()
