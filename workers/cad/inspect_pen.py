"""Measure exported B-rep and triangle geometry using independent cross sections."""
import json
from pathlib import Path
import sys

import build123d
import numpy as np
import trimesh


def section(mesh, axis, offset):
    normal = np.eye(3)[axis]
    return trimesh.intersections.mesh_plane(mesh, normal, normal * offset)


def crossings(lines, fixed_axis, offset, axis):
    hits = []
    for start, end in lines:
        span = end[fixed_axis] - start[fixed_axis]
        if abs(span) < 1e-9:
            continue
        t = (offset - start[fixed_axis]) / span
        if 0 <= t <= 1:
            hits.append(float(start[axis] + t * (end[axis] - start[axis])))
    result = []
    for value in sorted(hits):
        if not result or abs(result[-1] - value) > 1e-4:
            result.append(value)
    return result


def arc_radius(lines, axes, center, signs, radius, inner_limit=0):
    points = np.unique(lines.reshape(-1, 3)[:, list(axes)], axis=0)
    offsets = (points - np.array(center)) * signs
    # The middle of the arc excludes tangent vertices that also occur on a bevel.
    mask = (np.all((offsets > radius * 0.12) & (offsets < radius * 0.995), axis=1)
            & (np.linalg.norm(offsets, axis=1) > inner_limit))
    curved = offsets[mask]
    radii = np.linalg.norm(curved, axis=1)
    tolerance = min(radius * 0.055, 0.04)
    if (len(curved) < 4 or np.ptp(curved[:, 0]) < radius * 0.30 or
            np.max(np.abs(radii - radius)) > tolerance):
        raise ValueError(f"Missing round geometry at {center} with expected R{radius}")
    return round(float(np.mean(radii)), 4)


def measure(mesh, spec, params):
    w, d, h, wall, bottom = (spec[key] for key in
                              ("width_mm", "depth_mm", "height_mm", "wall_mm", "bottom_mm"))
    count = params["divider_count"]
    top = h - params["divider_top_inset_mm"]
    radius, fillet = params["outer_corner_radius_mm"], params["edge_fillet_mm"]
    across = section(mesh, 2, (top + bottom) / 2)
    x = crossings(across, 1, 0, 0)
    if len(x) != 2 * (count + 2):
        raise ValueError("Cross section has an unexpected number of divider walls or bays")
    bay_edges = x[1:-1]
    bays = [(left, right) for left, right in zip(bay_edges[::2], bay_edges[1::2], strict=True)]
    in_bay = max((bays[0][0] + bays[0][1]) / 2, -w / 2 + radius + fillet / 2)
    along = section(mesh, 0, in_bay)
    y = crossings(across, 0, in_bay, 1)
    if len(y) != 4:
        raise ValueError("Unexpected wall count along depth")
    # Offset the cut from the symmetric CAD tessellation seams.
    through = section(mesh, 1, d * 0.071)
    floors = [crossings(through, 0, (left + right) / 2, 2) for left, right in bays]
    if any(len(floor) != 2 or abs(floor[0]) > 0.01 for floor in floors):
        raise ValueError("Expected open compartments above a planar base")
    corner_radii = [arc_radius(across, (0, 1), (sx * (w / 2 - radius), sy * (d / 2 - radius)),
                               (sx, sy), radius, radius - wall / 2) for sx in (-1, 1) for sy in (-1, 1)]
    rim_radius = arc_radius(along, (1, 2), (d / 2 - fillet, h - fillet), (1, 1), fillet)
    inner_rim = arc_radius(along, (1, 2), (d / 2 - wall + fillet, h - fillet), (-1, 1), fillet)
    bottom_radius = arc_radius(along, (1, 2), (d / 2 - fillet, fillet), (1, -1), fillet)
    divider_radii = [
        [arc_radius(through, (0, 2), (left + fillet, top - fillet), (-1, 1), fillet),
         arc_radius(through, (0, 2), (right - fillet, top - fillet), (1, 1), fillet)]
        for left, right in zip(bay_edges[1:-1:2], bay_edges[2:-1:2], strict=True)
    ]
    planar = np.all(np.abs(mesh.triangles[:, :, 2]) < 1e-5, axis=1)
    base_area = float(mesh.area_faces[planar].sum())
    if base_area < w * d * 0.8:
        raise ValueError("Planar base area is too small")
    return {
        "wall_mm": [x[1] - x[0], x[-1] - x[-2], y[1] - y[0], y[-1] - y[-2]],
        "bottom_mm": min(floor[1] - floor[0] for floor in floors),
        "bay_floor_mm": [floor[1] - floor[0] for floor in floors],
        "bay_widths_mm": [right - left for left, right in bays],
        "divider_thicknesses_mm": [right - left for left, right in
                                   zip(bay_edges[1:-1:2], bay_edges[2:-1:2], strict=True)],
        "outer_corner_radii_mm": corner_radii,
        "outer_rim_fillet_mm": rim_radius, "inner_rim_fillet_mm": inner_rim,
        "bottom_edge_fillet_mm": bottom_radius, "divider_top_fillets_mm": divider_radii,
        "planar_base_area_mm2": base_area,
    }


def inspect(step_path, stl_path, spec):
    step = build123d.import_step(step_path)
    if not step.is_valid or len(step.solids()) != 1:
        raise ValueError("STEP must contain exactly one valid solid")
    vertices, triangles = step.tessellate(0.004, 0.06)
    step_mesh = trimesh.Trimesh(vertices=[tuple(v) for v in vertices], faces=triangles)
    stl = trimesh.load_mesh(stl_path, process=True)
    if not stl.is_volume or stl.body_count != 1:
        raise ValueError("STL must contain one connected, consistently wound watertight volume")
    box = step.bounding_box().size
    return {"build123d": build123d.__version__, "trimesh": trimesh.__version__,
            "geometry": [
                {**measure(step_mesh, spec["dimensions"], spec["parameters"]), "dimensions_mm": [box.X, box.Y, box.Z],
                 "solid_count": 1, "volume_mm3": step.volume},
                {**measure(stl, spec["dimensions"], spec["parameters"]), "dimensions_mm": stl.extents.tolist(),
                 "watertight": True, "volume_mm3": float(stl.volume)},
            ]}


if __name__ == "__main__":
    submission, result, step, stl = map(Path, sys.argv[1:])
    spec = json.loads(submission.read_bytes())
    result.write_text(json.dumps(inspect(step, stl, spec), allow_nan=False), encoding="utf-8")
