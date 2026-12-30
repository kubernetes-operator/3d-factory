"""User-defined inspection policy and content-verified physical photos."""
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import math

from workers.cad.storage import FactoryError

PHOTO_ROLES = ("overall", "front", "side", "top", "bottom", "defect")
FAILURES = ("First Layer Failure", "Warping", "Layer Shift", "Stringing", "Bridging", "Overhang",
            "Adhesion Failure", "Dimensional Error", "Structural Failure", "Other")
NUMERIC = ("x", "y", "z", "wall", "flatness")
VISUAL = ("fillet", "divider_joint", "layer_adhesion", "bridge", "overhang", "surface", "bed_marks")
MAX_PHOTO = 8 * 1024 * 1024


def text(value, limit=1500):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise FactoryError("A nonempty inspection or evidence statement is required")
    return value.strip()


def quantity(value, minimum=0):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise FactoryError("Invalid measured quantity")
    return float(value)


def timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise FactoryError("Use an ISO timestamp with a timezone")
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None or instant > datetime.now(timezone.utc):
        raise FactoryError("A timezone and an observed time are required")
    return instant.astimezone(timezone.utc)


def policy(data):
    tolerances, criteria, photos = (data[key] for key in ("tolerance_mm", "criteria", "required_photos"))
    if set(tolerances) != set(NUMERIC) or set(criteria) != set(VISUAL):
        raise FactoryError("Specify each numeric tolerance and visual inspection criterion")
    if (not isinstance(photos, list) or "overall" not in photos or len(set(photos)) != len(photos) or
            set(photos) - set(PHOTO_ROLES)):
        raise FactoryError("Specify valid required photos including the overall physical print")
    return {"tolerance_mm": {key: quantity(tolerances[key]) for key in NUMERIC},
            "criteria": {key: text(criteria[key]) for key in VISUAL}, "required_photos": sorted(photos)}


def inspection(data, rules, nominal):
    if set(data) != set(NUMERIC + VISUAL):
        raise FactoryError("Every required inspection must have an explicit PASS or FAIL")
    results = {}
    for item in NUMERIC:
        value = quantity(data[item]["value_mm"], 0 if item == "flatness" else .000001)
        error = value - nominal[item]
        tolerance = rules["tolerance_mm"][item]
        judged = "PASS" if abs(error) <= tolerance or math.isclose(abs(error), tolerance, abs_tol=1e-9) else "FAIL"
        if judged != data[item]["result"]:
            raise FactoryError(f"{item}: result conflicts with the measured error and policy")
        results[item] = {"result": judged, "value_mm": value, "nominal_mm": nominal[item],
                         "error_mm": error, "tolerance_mm": tolerance}
    for item in VISUAL:
        result = data[item]["result"]
        if result not in {"PASS", "FAIL"}:
            raise FactoryError(f"{item}: explicit PASS or FAIL required")
        results[item] = {"result": result, "measurement": text(data[item]["measurement"]),
                         "criterion": rules["criteria"][item]}
    return results


def image_record(contents):
    from PIL import Image

    if not 0 < len(contents) <= MAX_PHOTO:
        raise FactoryError("Photo must be at most 8 MiB")
    try:
        with Image.open(BytesIO(contents), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > 24_000_000 or getattr(image, "n_frames", 1) != 1:
                raise FactoryError("Expected a single photo under 24 megapixels")
            extension = {"PNG": "png", "JPEG": "jpg"}[image.format]
            image.verify()
        # verify() checks the container; load() rejects truncated JPEG data.
        with Image.open(BytesIO(contents), formats=("PNG", "JPEG")) as image:
            image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise FactoryError("Invalid PNG or JPEG photo") from exc
    return {"sha256": hashlib.sha256(contents).hexdigest(), "bytes": len(contents), "extension": extension}
