"""Generate a polygonal or round holder, or a solid tapered stand.

Use the factory CAD Python environment with build123d. All dimensions use mm.
Choose a new output directory, and inspect each exported STL in your slicer.
"""
import argparse
from math import cos, pi
from pathlib import Path

from build123d import Align, Cone, Pos, export_step, export_stl


def make_tool(shape, width, height, wall, bottom):
    """Use across-flats width for polygons and outside diameter for round tools."""
    if not (0 < 2 * wall < width and 0 < bottom < height):
        raise ValueError("Wall and floor must fit inside the requested envelope")
    z_min = (Align.CENTER, Align.CENTER, Align.MIN)
    if shape in {"polygon-tube", "polygon-frustum"}:
        from build123d import BuildPart, BuildSketch, Mode, Plane, RegularPolygon, extrude, loft
        base_radius = width / (2 * cos(pi / 6))
        # Use identical orientation for both loft sections.
        upper_radius = base_radius * (1.2 if shape == "polygon-frustum" else 1)
        inset = wall / cos(pi / 6)
        if shape == "polygon-tube":
            with BuildPart() as model:
                with BuildSketch():
                    RegularPolygon(base_radius, 6)
                extrude(amount=height)
                with BuildSketch(Plane.XY.offset(bottom)):
                    RegularPolygon(base_radius - inset, 6)
                extrude(amount=height - bottom + 1, mode=Mode.SUBTRACT)
        else:
            slope = (upper_radius - base_radius) / height
            with BuildPart() as model:
                with BuildSketch():
                    RegularPolygon(base_radius, 6)
                with BuildSketch(Plane.XY.offset(height)):
                    RegularPolygon(upper_radius, 6)
                loft()
                with BuildSketch(Plane.XY.offset(bottom)):
                    RegularPolygon(base_radius + slope * bottom - inset, 6)
                with BuildSketch(Plane.XY.offset(height + 1)):
                    RegularPolygon(upper_radius + slope - inset, 6)
                loft(mode=Mode.SUBTRACT)
        part = model.part
    elif shape == "cylinder":
        from build123d import Cylinder
        part = Cylinder(width / 2, height, align=z_min) - Pos(0, 0, bottom) * Cylinder(
            width / 2 - wall, height - bottom + 1, align=z_min
        )
    else:
        # A flat-topped cone is safer to handle than a pointed desktop tool.
        part = Cone(width / 2, width * .21, height, align=z_min)
    if not part.is_valid or len(part.solids()) != 1 or part.volume <= 0:
        raise ValueError("Expected one valid 3D solid")
    return part


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shape", choices=["polygon-tube", "polygon-frustum", "cylinder", "cone"])
    parser.add_argument("output", type=Path, help="A new directory for the STEP and STL files")
    parser.add_argument("--width", type=float, default=86)
    parser.add_argument("--height", type=float, default=90)
    parser.add_argument("--wall", type=float, default=2.8)
    parser.add_argument("--bottom", type=float, default=3.0)
    args = parser.parse_args()
    part = make_tool(args.shape, args.width, args.height, args.wall, args.bottom)
    args.output.mkdir()
    export_step(part, args.output / f"{args.shape}.step")
    export_stl(part, args.output / f"{args.shape}.stl")


if __name__ == "__main__":
    main()
