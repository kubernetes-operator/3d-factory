"""Generate and validate a two-storey open-front dollhouse kit in millimetres."""
import json
from pathlib import Path
import sys

from build123d import Align, Box, Cylinder, Pos, export_step, export_stl, fillet
import trimesh


def rounded_box(width, depth, height, radius=1.5):
    solid = Box(width, depth, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return fillet(solid.edges(), radius)


def storey(width, depth, height):
    wall, floor = 4, 5
    shell = rounded_box(width, depth, height)
    cavity = Pos(0, -wall, floor) * rounded_box(width - 2 * wall, depth + wall, height, 1.6)
    shell -= cavity
    # A through-cut for each room, with rounded opening corners.
    for slot in (-1, 1):
        cutter = Pos(slot * width / 4, depth / 2 - wall, height * .28) * rounded_box(
            width * .32, 20, height * .48, 4
        )
        shell -= cutter
    sharp = [edge for edge in shell.edges() if edge.geom_type.name == "LINE"]
    return fillet(sharp, .7)


def furniture():
    return {
        "bed": rounded_box(36, 48, 9) + Pos(0, 20, 5) * rounded_box(36, 7, 16),
        "bathtub": fillet((rounded_box(29, 48, 14) -
                         Pos(0, 0, 4) * rounded_box(21, 40, 14, 3)).edges(), .8),
        "chair": rounded_box(22, 20, 13) + Pos(0, 7, 10) * rounded_box(22, 6, 18),
        "dining-table": rounded_box(28, 22, 17) + Pos(0, 0, 14) * rounded_box(41, 30, 6),
        "desk": rounded_box(32, 17, 15) + Pos(0, 0, 12) * rounded_box(43, 24, 6),
        "stool": round_platform(9, 12),
        "cabinet": rounded_box(32, 16, 29) + Pos(0, -7, 11) * rounded_box(26, 5, 6),
        "sink": fillet((rounded_box(35, 22, 19) -
                       Pos(0, 0, 13) * rounded_box(21, 12, 10, 2)).edges(), .8),
    }


def round_platform(radius, height):
    part = Cylinder(radius, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return fillet(part.edges(), 1)


def save(part, target, name):
    if not part.is_valid or len(part.solids()) != 1 or part.volume <= 0:
        raise ValueError(f"{name}: expected one valid solid")
    step = target / f"{name}.step"
    stl = target / f"{name}.stl"
    export_step(part, step)
    export_stl(part, stl, tolerance=.004, angular_tolerance=.06)
    mesh = trimesh.load_mesh(stl)
    mesh.update_faces(mesh.nondegenerate_faces() & mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    if not mesh.is_watertight or not mesh.is_winding_consistent or len(mesh.split()) != 1:
        raise ValueError(f"{name}: invalid exported mesh")
    mesh.export(stl)
    if not trimesh.load_mesh(stl).is_volume:
        raise ValueError(f"{name}: exported STL is not a closed solid")
    return {"name": name, "dimensions_mm": [round(float(x), 3) for x in mesh.extents],
            "watertight": True}


def main():
    configuration, target = (Path(x) for x in sys.argv[1:])
    spec = json.loads(configuration.read_text())
    width, depth, height = (spec[k] for k in ("width_mm", "depth_mm", "height_mm"))
    if not (160 <= width <= 240 and 100 <= depth <= 155 and 200 <= height <= 280):
        raise ValueError("Dollhouse dimensions exceed the supported modular kit range")
    floor = storey(width, depth, height / 2)
    parts = {"floor-1": floor, "floor-2": floor, "lobby-floor": round_platform(min(36, depth * .3), 4),
             "room-divider": rounded_box(6, depth * .43, height * .3, 1.4),
             "fireplace": fillet((rounded_box(39, 13, 32) -
                                  Pos(0, -7, 3) * rounded_box(24, 14, 24, 3)).edges(), .8),
             **furniture()}
    checks = [save(part, target, name) for name, part in parts.items()]
    (target / "geometry.json").write_text(json.dumps(checks))


if __name__ == "__main__":
    main()
