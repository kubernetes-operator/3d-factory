"""Evaluate real observations without treating UNKNOWN as a match."""
from .registry import UNKNOWN, dimensions, number

QUALITY = "STANDARD_020"


def assess(request, source, device, spools, occupied):
    profile = source["profiles"].get(device["printer_model"])
    reasons = []
    if request["target_printer"] and request["target_printer"] != device["printer_id"]:
        reasons.append("TARGET_PRINTER_MISMATCH")
    if device["connection_mode"] == UNKNOWN or device["connection_status"] != "ONLINE":
        reasons.append("CONNECTION_UNCONFIRMED")
    if device["printer_status"] != "IDLE":
        reasons.append("PRINTER_NOT_IDLE")
    if device["last_verified_at"] == UNKNOWN:
        reasons.append("PRINTER_NOT_VERIFIED")
    if occupied:
        reasons.append("PRINTER_RESERVED")
    build = device["build_volume_mm"]
    if not dimensions(build) or not dimensions(source["dimensions_mm"]):
        reasons.append("BUILD_VOLUME_UNKNOWN")
    elif any(part > limit for part, limit in zip(source["dimensions_mm"], build, strict=True)):
        reasons.append("BUILD_VOLUME_EXCEEDED")
    if not profile:
        reasons.append("PRINTER_MODEL_MISMATCH")
        return {"printer_id": device["printer_id"], "reasons": reasons, "profile": None, "material": None}
    if profile["verified"] is not True or profile["approved"] is not True:
        reasons.append("PROFILE_UNAPPROVED")
    if profile["internal_settings_verified"] is not True or type(profile["profile_version"]) is not int or profile["profile_version"] < 1:
        reasons.append("PROFILE_SETTINGS_UNVERIFIED")
    if request["quality_profile"] != QUALITY or not profile["process_profile"].startswith("0.20mm Standard "):
        reasons.append("PROCESS_PROFILE_MISMATCH")
    if device["nozzle_diameter_mm"] != request["requested_nozzle"] or profile["nozzle_diameter"] != request["requested_nozzle"]:
        reasons.append("NOZZLE_DIAMETER_MISMATCH_OR_UNKNOWN")
    if device["nozzle_material"] == UNKNOWN or device["nozzle_material"] != profile["nozzle_material"]:
        reasons.append("NOZZLE_MATERIAL_MISMATCH_OR_UNKNOWN")
    if profile["filament_type"] != request["requested_filament"]:
        reasons.append("FILAMENT_TYPE_MISMATCH")
    product = request.get("requested_filament_product")
    if product and profile["filament_profile"].partition(" @")[0] != f"Bambu {product}":
        reasons.append("FILAMENT_PRODUCT_PRESET_MISMATCH")
    count = request["requested_quantity"]
    grams, seconds = profile["estimated_filament_g"], profile["estimated_print_seconds"]
    needed = grams * count if number(grams, 0.001) else None
    duration = seconds * count if number(seconds, 0.001) else None
    if needed is None or duration is None:
        reasons.append("ESTIMATES_UNAVAILABLE")
    material, failures = None, set()
    for spool in spools:
        failure = spool_reasons(device, spool, request, profile, needed)
        if not failure:
            material = spool
            break
        failures.update(failure)
    if material is None:
        reasons.extend(sorted(failures) if failures else ["MATERIAL_UNCONFIRMED"])
    backlog, utilization = device["reserved_work_seconds"], device["utilization_ratio"]
    return {
        "printer_id": device["printer_id"], "reasons": reasons, "profile": profile, "material": material,
        "estimated_filament_g": needed, "estimated_seconds": duration,
        "expected_completion_seconds": duration + backlog if duration is not None and number(backlog) else None,
        "reserved_work_seconds": backlog, "utilization_ratio": utilization,
    }


def spool_reasons(device, spool, request, profile, needed):
    checks = []
    ams, slot = spool["ams_id"], spool["slot_id"]
    slots = device["ams_slots"]
    if not (
        type(device["ams_attached"]) is bool and (
            (ams, slot) == ("EXTERNAL", "SPOOL")
            or (device["ams_attached"] and isinstance(slots, list)
                and {"ams_id": ams, "slot_id": slot} in slots)
        )
    ):
        checks.append("SPOOL_LOCATION_UNCONFIRMED")
    if spool["filament_type"] != request["requested_filament"] or spool["filament_profile_id"] != profile["filament_profile"]:
        checks.append("FILAMENT_PROFILE_MISMATCH_OR_UNKNOWN")
    if request["requested_color"] == UNKNOWN or spool["filament_color"] != request["requested_color"]:
        checks.append("COLOR_MISMATCH_OR_UNKNOWN")
    compatibility = spool["nozzle_compatibility"]
    if not isinstance(compatibility, list) or {
        "diameter_mm": device["nozzle_diameter_mm"], "material": device["nozzle_material"],
    } not in compatibility:
        checks.append("SPOOL_NOZZLE_COMPATIBILITY_UNCONFIRMED")
    remaining = spool["estimated_remaining_g"]
    if spool["remaining_is_verified"] is not True or not number(remaining) or needed is None:
        checks.append("REMAINING_MATERIAL_UNCONFIRMED")
    elif remaining < needed:
        checks.append("INSUFFICIENT_MATERIAL")
    return checks


def rank(candidate):
    finish = candidate["expected_completion_seconds"]
    backlog, utilization = candidate["reserved_work_seconds"], candidate["utilization_ratio"]
    return (
        finish if finish is not None else float("inf"),
        backlog if number(backlog) else float("inf"),
        utilization if number(utilization) else float("inf"),
        candidate["estimated_seconds"], candidate["printer_id"],
    )
