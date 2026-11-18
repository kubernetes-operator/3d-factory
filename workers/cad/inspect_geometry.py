"""Read STEP/STL geometry using the legacy CAD environment."""
import argparse
import json
import math
from pathlib import Path

import build123d
import trimesh


def box_thickness(vertices):
    x, y, z = [sorted({round(float(value), 6) for value in axis})
               for axis in zip(*vertices, strict=True)]
    if (len(x), len(y), len(z)) != (4, 4, 3):
        raise ValueError("Expected the vertex planes of a rectangular open-top box")
    return {
        "wall_mm": [x[1] - x[0], x[3] - x[2], y[1] - y[0], y[3] - y[2]],
        "bottom_mm": z[1] - z[0],
    }


def inspect(path, box_model):
    if path.suffix.lower() in {".step", ".stp"}:
        shape = build123d.import_step(path)
        solids = shape.solids()
        if not shape.is_valid or not solids:
            raise ValueError(f"{path.name}: STEP must contain valid solids")
        box = shape.bounding_box().size
        if box_model:
            vertices = [(v.X, v.Y, v.Z) for v in shape.vertices()]
        result = {
            "dimensions_mm": [box.X, box.Y, box.Z],
            "solid_count": len(solids),
            "volume_mm3": sum(solid.volume for solid in solids),
        }
    else:
        mesh = trimesh.load_mesh(path, process=True)
        if box_model:
            vertices = mesh.vertices
        if not len(mesh.faces):
            raise ValueError(f"{path.name}: STL contains no triangles")
        result = {
            "dimensions_mm": mesh.extents.tolist(),
            "watertight": bool(mesh.is_watertight),
            "volume_mm3": float(mesh.volume),
        }
    values = [*result["dimensions_mm"], result["volume_mm3"]]
    if not all(math.isfinite(value) for value in values) or not any(result["dimensions_mm"]):
        raise ValueError(f"{path.name}: invalid geometry measurements")
    if box_model:
        result.update(box_thickness(vertices))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--box", action="store_true")
    parser.add_argument("result", type=Path)
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    geometry = []
    for path in args.paths:
        try:
            geometry.append(inspect(path, args.box))
        except (ValueError, OSError, RuntimeError) as exc:
            result = {"error": f"{path.name}: geometry validation failed ({exc})"}
            break
    else:
        result = {
            "build123d": build123d.__version__,
            "trimesh": trimesh.__version__,
            "geometry": geometry,
        }
    args.result.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
