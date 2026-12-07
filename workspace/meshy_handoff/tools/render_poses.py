"""Re-import a rigged GLB into an empty scene and render test poses (checks the export round-trip).

    blender -b --factory-startup --python render_poses.py -- <rigged.glb> <out_dir>
    python  render_poses.py --sheet <out_dir>          (outside Blender: builds contact_sheet.png)
"""
import math
import os
import sys

if "--sheet" in sys.argv:
    from PIL import Image, ImageDraw
    out = sys.argv[sys.argv.index("--sheet") + 1]
    names = [n[:-4] for n in sorted(os.listdir(out)) if n.startswith("pose_") and n.endswith(".png")]
    tiles = [Image.open(os.path.join(out, n + ".png")).convert("RGB").resize((400, 400)) for n in names]
    cols = 4
    sheet = Image.new("RGB", (cols * 400, -(-len(tiles) // cols) * 420), "white")
    for k, (name, tile) in enumerate(zip(names, tiles)):
        x, y = (k % cols) * 400, (k // cols) * 420
        sheet.paste(tile, (x, y + 20))
        ImageDraw.Draw(sheet).text((x + 6, y + 4), name[5:], fill="black")
    sheet.save(os.path.join(out, "contact_sheet.png"))
    print("sheet", len(tiles))
    sys.exit(0)

import bpy  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402

glb, out = sys.argv[sys.argv.index("--") + 1:][:2]
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
mesh = next(o for o in bpy.context.scene.objects if o.type == "MESH")
arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
keys = mesh.data.shape_keys.key_blocks
for mat in mesh.data.materials:            # Workbench "Texture" shows the active image node: use base color
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    link = bsdf.inputs["Base Color"].links[0]
    node = link.from_node
    while node.type != "TEX_IMAGE":
        node = next(i for i in node.inputs if i.is_linked).links[0].from_node
    mat.node_tree.nodes.active = node
print("IMPORTED shape keys:", [k.name for k in keys], "bones:", [b.name for b in arm.pose.bones])

sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sc.display.shading.color_type = "TEXTURE"
sc.display.shading.light = "STUDIO"
sc.render.resolution_x = sc.render.resolution_y = 600
cam_data = bpy.data.cameras.new("cam")
cam_data.type = "ORTHO"
cam = bpy.data.objects.new("cam", cam_data)
sc.collection.objects.link(cam)
sc.camera = cam


def pose(shapes=None, neck=(0, 0, 0), head=(0, 0, 0)):
    for k in keys[1:]:
        k.value = (shapes or {}).get(k.name, 0.0)
    for name, rot in (("Neck", neck), ("Head", head)):
        pb = arm.pose.bones[name]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = Euler(rot)
    bpy.context.view_layer.update()


def shoot(name, centre, direction, scale):
    c = Vector(centre)
    cam_data.ortho_scale = scale
    cam.location = c + Vector(direction) * 4
    cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.render.filepath = os.path.join(out, f"pose_{name}.png")
    bpy.ops.render.render(write_still=True)


FRONT, SIDE = (0, -1, 0), (1, 0, 0)
MOUTH, EYES, FULL = (0, -0.4, -0.1), (0, -0.4, 0.3), (0, 0, 0)
nod, turn, tilt = 0.35, 0.5, 0.3
cases = [
    ("01_neutral_mouth", {}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("02_jawOpen_front", {"jawOpen": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("03_jawOpen_side", {"jawOpen": 1}, (0, 0, 0), MOUTH, SIDE, 0.7),
    ("04_jawOpen_half", {"jawOpen": 0.5}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("05_jaw+mouthClose", {"jawOpen": 1, "mouthClose": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("06_neutral_eyes", {}, (0, 0, 0), EYES, FRONT, 0.6),
    ("07_blink_both", {"eyeBlinkLeft": 1, "eyeBlinkRight": 1}, (0, 0, 0), EYES, FRONT, 0.6),
    ("08_blink_left_only", {"eyeBlinkLeft": 1}, (0, 0, 0), EYES, FRONT, 0.6),
    ("09_neutral_side", {}, (0, 0, 0), FULL, SIDE, 2.2),
    ("10_nod_down", {}, (nod, 0, 0), FULL, SIDE, 2.2),
    ("11_turn", {}, (0, turn, 0), FULL, FRONT, 2.2),
    ("12_tilt", {}, (0, 0, tilt), FULL, FRONT, 2.2),
    ("13_nod+jawOpen", {"jawOpen": 1}, (nod, 0, 0), FULL, SIDE, 2.2),
    # Phase B mouth shapes (bug-fixes.md 6B); on a GLB without them these render neutral.
    ("14_mouthFunnel", {"mouthFunnel": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("15_mouthPucker", {"mouthPucker": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("16_mouthPucker_side", {"mouthPucker": 1}, (0, 0, 0), MOUTH, SIDE, 0.7),
    ("17_mouthSmile_LR", {"mouthSmileLeft": 1, "mouthSmileRight": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("18_mouthStretch_LR", {"mouthStretchLeft": 1, "mouthStretchRight": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("19_mouthRollLower", {"mouthRollLower": 1}, (0, 0, 0), MOUTH, SIDE, 0.7),
    ("20_mouthUpperUp_LR", {"mouthUpperUpLeft": 1, "mouthUpperUpRight": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("21_mouthPress_LR", {"mouthPressLeft": 1, "mouthPressRight": 1}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("22_mouthShrugLower", {"mouthShrugLower": 1}, (0, 0, 0), MOUTH, SIDE, 0.7),
    ("23_viseme_AA_teeth", {"jawOpen": 0.52, "mouthStretchLeft": 0.15, "mouthStretchRight": 0.15,
                            "mouthUpperUpLeft": 0.10, "mouthUpperUpRight": 0.10}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("24_viseme_OO", {"jawOpen": 0.18, "mouthPucker": 0.85, "mouthFunnel": 0.35}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("25_viseme_EE", {"jawOpen": 0.26, "mouthSmileLeft": 0.42, "mouthSmileRight": 0.42,
                      "mouthStretchLeft": 0.45, "mouthStretchRight": 0.45}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("26_viseme_OH", {"jawOpen": 0.42, "mouthFunnel": 0.72, "mouthPucker": 0.30}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("27_viseme_FV", {"jawOpen": 0.10, "mouthRollLower": 0.45, "mouthShrugLower": 0.55,
                      "mouthUpperUpLeft": 0.18, "mouthUpperUpRight": 0.18}, (0, 0, 0), MOUTH, FRONT, 0.6),
    ("28_viseme_MBP", {"mouthPressLeft": 0.45, "mouthPressRight": 0.45, "mouthRollLower": 0.20}, (0, 0, 0), MOUTH, FRONT, 0.6),
]
if "mouthSmile" in keys:
    # Human head (rendering-instructions.md Section 3 shape set): its own framing and shapes.
    HM, HE, HF = (0.03, -0.4, -0.03), (0.04, -0.4, 0.27), (0, 0, 0.25)
    cases = [
        ("01_neutral_full", {}, (0, 0, 0), HF, FRONT, 1.6),
        ("02_neutral_mouth", {}, (0, 0, 0), HM, FRONT, 0.42),
        ("03_jawOpen", {"jawOpen": 1}, (0, 0, 0), HM, FRONT, 0.42),
        ("04_jawOpen_side", {"jawOpen": 1}, (0, 0, 0), HM, SIDE, 0.5),
        ("05_jawOpen_half", {"jawOpen": 0.5}, (0, 0, 0), HM, FRONT, 0.42),
        ("06_jaw+mouthClose", {"jawOpen": 0.6, "mouthClose": 0.6}, (0, 0, 0), HM, FRONT, 0.42),
        ("07_mouthFunnel", {"mouthFunnel": 1}, (0, 0, 0), HM, FRONT, 0.42),
        ("08_mouthPucker_side", {"mouthPucker": 1}, (0, 0, 0), HM, SIDE, 0.5),
        ("09_mouthSmile", {"mouthSmile": 1}, (0, 0, 0), HM, FRONT, 0.42),
        ("10_mouthFrown", {"mouthFrown": 1}, (0, 0, 0), HM, FRONT, 0.42),
        ("11_mouthUpperUp", {"mouthUpperUp": 1}, (0, 0, 0), HM, FRONT, 0.42),
        ("12_viseme_AA", {"jawOpen": 0.52, "mouthFunnel": 0.15}, (0, 0, 0), HM, FRONT, 0.42),
        ("13_neutral_eyes", {}, (0, 0, 0), HE, FRONT, 0.6),
        ("14_blink_both", {"eyeBlinkLeft": 1, "eyeBlinkRight": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("15_blink_left", {"eyeBlinkLeft": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("16_eyeSquint", {"eyeSquint": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("17_eyeWide", {"eyeWide": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("18_browInnerUp", {"browInnerUp": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("19_browDown", {"browDown": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("20_cheekSquint_LR", {"cheekSquintLeft": 1, "cheekSquintRight": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("21_hairBangsSway", {"hairBangsSway": 1}, (0, 0, 0), HE, FRONT, 0.6),
        ("22_side", {}, (0, 0, 0), HF, SIDE, 1.6),
        ("23_nod+talk", {"jawOpen": 0.5}, (nod, 0, 0), HF, SIDE, 1.6),
        ("24_turn+tilt", {}, (0, turn, tilt), HF, FRONT, 1.6),
    ]
for name, shapes, rot, centre, direction, scale in cases:
    # SkeletalState split: Neck takes 40% of the head rotation, Head the other 60%.
    pose(shapes, neck=tuple(0.4 * r for r in rot), head=tuple(0.6 * r for r in rot))
    shoot(name, centre, direction, scale)
print("RENDERED", len(cases))
