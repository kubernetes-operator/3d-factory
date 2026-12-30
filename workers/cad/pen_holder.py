"""Generate one drafted partitioned pen holder within the CAD worker's write scope."""
import json
from pathlib import Path
import sys

import build123d as cad


def horizontal_edges(shape, height):
    return [edge for edge in shape.edges()
            if all(abs(value - height) < 1e-5
                   for value in (edge.bounding_box().min.Z, edge.bounding_box().max.Z))]


def build(dimensions, parameters):
    w, d, h, wall, bottom = (dimensions[key] for key in
                              ("width_mm", "depth_mm", "height_mm", "wall_mm", "bottom_mm"))
    radius = parameters["outer_corner_radius_mm"]
    count = parameters["divider_count"]
    thickness = parameters["divider_thickness_mm"]
    top = h - parameters["divider_top_inset_mm"]
    rounding = parameters["edge_fillet_mm"]
    shell = cad.extrude(cad.RectangleRounded(w, d, radius), h)
    inner = cad.extrude(cad.Plane.XY.offset(bottom) * cad.RectangleRounded(
        w - 2 * wall, d - 2 * wall, radius - wall), h - bottom + 1)
    shell = shell - inner
    shell = cad.fillet(horizontal_edges(shell, h) + horizontal_edges(shell, 0), rounding)
    clear = w - 2 * wall
    compartment = (clear - count * thickness) / (count + 1)
    for index in range(count):
        x = -clear / 2 + (index + 1) * compartment + (index + 0.5) * thickness
        divider = cad.Pos(x, 0, bottom - 0.1) * cad.Box(thickness, d - wall, top - bottom + 0.1,
                                                        align=(cad.Align.CENTER, cad.Align.CENTER, cad.Align.MIN))
        long_edges = [edge for edge in horizontal_edges(divider, top) if edge.length > (d - wall) / 2]
        divider = cad.fillet(long_edges, rounding)
        shell = shell + divider
    if not shell.is_valid or len(shell.solids()) != 1:
        raise ValueError("Expected one valid fused pen holder solid")
    return shell


if __name__ == "__main__":
    spec, step, stl = map(Path, sys.argv[1:])
    data = json.loads(spec.read_bytes())
    shape = build(data["dimensions"], data["parameters"])
    if not cad.export_step(shape, step) or not cad.export_stl(shape, stl, tolerance=0.004, angular_tolerance=0.06):
        raise ValueError("CAD export failed")
