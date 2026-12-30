"""Normalize the original pen-holder request and validate draft geometry constraints."""
from .storage import FactoryError

PRODUCT = "partitioned_pen_holder"
KEYS = ("outer_corner_radius_mm", "divider_count", "divider_thickness_mm",
        "divider_top_inset_mm", "edge_fillet_mm")


def normalize_pen_submission(submission):
    if not isinstance(submission, dict) or submission.get("product_type") != PRODUCT:
        return submission
    submission = {**submission}
    metadata = submission.get("metadata", {})
    if not isinstance(metadata, dict):
        raise FactoryError("Pen holder metadata must be an object")
    if "parameters" not in submission:
        geometry = metadata.get("geometry", {})
        if not isinstance(geometry, dict) or any(geometry.get(key) != value for key, value in {
            "open_top": True, "one_piece_print": True, "corner_style": "rounded_vertical_corners",
            "divider_orientation": "parallel_to_y_axis", "divider_distribution": "equal_spacing_across_x",
        }.items()) or any(key not in geometry for key in KEYS[:-1]):
            raise FactoryError("Expected the original open, one-piece pen holder with equally spaced dividers along X")
        if type(geometry["divider_count"]) is not int or geometry.get("compartment_count") != geometry["divider_count"] + 1:
            raise FactoryError("Compartment count must equal divider count plus one")
        submission["parameters"] = {**{key: geometry[key] for key in KEYS[:-1]}, "edge_fillet_mm": 0.35}
    submission.setdefault("schema_version", 1)
    submission["metadata"] = {**metadata, "design_parameter_status": "DRAFT"}
    if metadata.get("validation_status") == "NEEDS_NEW_GENERATOR":
        submission["metadata"].pop("validation_status")
    return submission


def validate_parameters(spec, p):
    w, d, h, wall, bottom = (spec[key] for key in ("width_mm", "depth_mm", "height_mm", "wall_mm", "bottom_mm"))
    r, count, thickness, inset, fillet = (p[key] for key in KEYS)
    compartment = (w - 2 * wall - thickness * count) / (count + 1)
    if not (wall + 2 * fillet < r < min(w, d) / 2 and min(w, d) > 2 * wall and
            0.15 <= fillet <= 1 and 2 * fillet < min(wall, thickness, bottom, inset) and
            h - bottom - inset > 4 * fillet and compartment > r - wall + 2 * fillet):
        raise FactoryError("Pen holder walls, dividers, clearances or radii cannot form the requested solid")
