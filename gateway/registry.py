"""Manually maintained printer and mounted-material observations."""
import ipaddress
import json
import math
import re
import sqlite3
import uuid

from workers.cad.design import now
from workers.cad.storage import FactoryError
from .store import audit, encoded

UNKNOWN = "UNKNOWN"
MODELS = {"A1": 7, "P1S": 2, "P2S": 1, "X2D": 1}
FIELDS = (
    "device_serial_ref", "display_name", "location", "ip_address", "firmware_version",
    "connection_mode", "connection_status", "printer_status", "nozzle_diameter_mm", "nozzle_material",
    "ams_attached", "ams_slots", "last_seen_at", "last_verified_at",
    "build_volume_mm", "reserved_work_seconds", "utilization_ratio", "monitor_host",
)
MATERIAL_FIELDS = (
    "filament_type", "filament_brand", "filament_color", "filament_profile_id", "estimated_remaining_g",
    "remaining_is_verified", "nozzle_compatibility",
)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", value):
        raise FactoryError("Invalid or missing identifier")
    return value


def number(value, minimum=0):
    return type(value) in (int, float) and math.isfinite(value) and value >= minimum


def dimensions(value):
    return isinstance(value, list) and len(value) == 3 and all(number(x, 0.001) for x in value)


def printers(db):
    return [json.loads(row["body"]) for row in db.execute("SELECT body FROM printers ORDER BY id")]


def printer(db, printer_id):
    row = db.execute("SELECT body FROM printers WHERE id=?", (printer_id,)).fetchone()
    if not row:
        raise FactoryError(f"Unknown printer: {printer_id}")
    return json.loads(row["body"])


def materials(db, printer_id):
    return [json.loads(row["body"]) for row in db.execute(
        "SELECT body FROM materials WHERE printer_id=? ORDER BY ams_id,slot_id", (printer_id,),
    )]


def validate_printer(record):
    if record["printer_model"] not in MODELS:
        raise FactoryError("Unsupported printer model")
    for key in ("connection_mode", "connection_status", "printer_status"):
        options = {
            "connection_mode": {"CLOUD", "LAN_ONLY", "LAN_DEVELOPER", "FARM_MANAGER", "MOCK"},
            "connection_status": {"ONLINE", "OFFLINE"},
            "printer_status": {"IDLE", "BUSY", "ERROR", "MAINTENANCE"},
        }
        if record[key] not in options[key] | {UNKNOWN}:
            raise FactoryError(f"Invalid {key}")
    monitor_host = record.get("monitor_host", UNKNOWN)
    if monitor_host != UNKNOWN and (not isinstance(monitor_host, str) or
        not re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", monitor_host)):
        raise FactoryError("Invalid monitor host")
    if record["ip_address"] != UNKNOWN:
        ipaddress.ip_address(record["ip_address"])
    if record["device_serial_ref"] != UNKNOWN and not re.fullmatch(r"ref:[A-Za-z0-9_.-]{1,64}", record["device_serial_ref"]):
        raise FactoryError("Use an opaque ref: alias for device_serial_ref")
    for key in ("nozzle_diameter_mm", "reserved_work_seconds", "utilization_ratio"):
        value = record[key]
        if value != UNKNOWN and not number(value, 0.001 if key == "nozzle_diameter_mm" else 0):
            raise FactoryError(f"Invalid {key}")
    if record["utilization_ratio"] != UNKNOWN and record["utilization_ratio"] > 1:
        raise FactoryError("Utilization ratio must be between 0 and 1")
    if record["build_volume_mm"] != UNKNOWN and not dimensions(record["build_volume_mm"]):
        raise FactoryError("Build volume requires three positive millimeter values")
    attached, slots = record["ams_attached"], record["ams_slots"]
    if attached != UNKNOWN and type(attached) is not bool:
        raise FactoryError("ams_attached must be boolean or UNKNOWN")
    if slots != UNKNOWN:
        if not isinstance(slots, list) or (slots and attached is not True):
            raise FactoryError("AMS slots require a confirmed attached AMS")
        if not all(isinstance(slot, dict) and set(slot) == {"ams_id", "slot_id"} for slot in slots):
            raise FactoryError("AMS slots must have ams_id and slot_id")
        pairs = [(identifier(slot["ams_id"]), identifier(slot["slot_id"])) for slot in slots]
        if len(pairs) != len(set(pairs)) or any(ams in {"EXTERNAL", UNKNOWN} or slot == UNKNOWN for ams, slot in pairs):
            raise FactoryError("Invalid or duplicate AMS slot")


def invalidate_printer(db, printer_id, actor):
    row = db.execute("SELECT job_id FROM reservations WHERE printer_id=?", (printer_id,)).fetchone()
    if row:
        db.execute("DELETE FROM reservations WHERE printer_id=?", (printer_id,))
        db.execute("UPDATE jobs SET status='PENDING_REVIEW',updated_at=? WHERE id=?", (now(), row["job_id"]))
        audit(db, row["job_id"], "RESERVATION_RELEASED", actor, {"reason": "INVENTORY_CHANGED", "printer_id": printer_id})


class Registry:
    def __init__(self, store):
        self.store = store

    def list(self):
        with self.store.transaction() as db:
            return printers(db)

    def show(self, printer_id):
        with self.store.transaction() as db:
            return printer(db, printer_id)

    def register(self, data, actor):
        identifier(actor)
        with self.store.transaction(write=True) as db:
            return self._register(db, data, actor, self.source)

    @property
    def source(self):
        return "MOCK" if self.store.mock else "MANUAL"

    def _register(self, db, data, actor, source):
        printer_id = identifier(data["printer_id"])
        if set(data) - {"printer_id", "printer_model", *FIELDS} or "last_verified_at" in data:
            raise FactoryError("Unexpected printer fields")
        record = {
            **dict.fromkeys(FIELDS, UNKNOWN), **data, "printer_id": printer_id,
            "data_source": source, "revision": uuid.uuid4().hex,
        }
        if record["connection_mode"] == "MOCK" and not self.store.mock:
            raise FactoryError("Mock connections require the isolated mock registry")
        validate_printer(record)
        try:
            db.execute("INSERT INTO printers VALUES(?,?,?)", (
                printer_id, None if record["device_serial_ref"] == UNKNOWN else record["device_serial_ref"], encoded(record),
            ))
        except sqlite3.IntegrityError as exc:
            raise FactoryError("Printer ID or device reference is already registered") from exc
        audit(db, printer_id, "PRINTER_REGISTERED", actor, {"source": source})
        return record

    def seed(self):
        with self.store.transaction(write=True) as db:
            for model, count in MODELS.items():
                for index in range(1, count + 1):
                    alias = f"{model}-{index:02}"
                    existing = db.execute("SELECT body FROM printers WHERE id=?", (alias,)).fetchone()
                    if existing:
                        if json.loads(existing["body"])["printer_model"] != model:
                            raise FactoryError(f"Example alias conflicts with registered model: {alias}")
                    else:
                        self._register(db, {"printer_id": alias, "printer_model": model, "display_name": alias},
                                       "example-seed", "EXAMPLE")
            return printers(db)

    def update(self, printer_id, changes, actor, *, verify=False):
        identifier(actor)
        with self.store.transaction(write=True) as db:
            record = printer(db, printer_id)
            if set(changes) - (set(FIELDS) - {"last_verified_at"}):
                raise FactoryError("Attempt to change an immutable printer field")
            if changes or verify:
                record.update(changes, last_verified_at=now() if verify else UNKNOWN, data_source=self.source, revision=uuid.uuid4().hex)
                if record["connection_mode"] == "MOCK" and not self.store.mock:
                    raise FactoryError("Mock connections require the isolated mock registry")
                validate_printer(record)
                try:
                    db.execute("UPDATE printers SET serial_ref=?,body=? WHERE id=?", (
                        None if record["device_serial_ref"] == UNKNOWN else record["device_serial_ref"],
                        encoded(record), printer_id,
                    ))
                except sqlite3.IntegrityError as exc:
                    raise FactoryError("Device reference is already registered") from exc
                invalidate_printer(db, printer_id, actor)
                audit(db, printer_id, "PRINTER_ATTESTED" if verify else "PRINTER_UPDATED", actor,
                      {"fields": sorted(changes), "source": self.source})
            return record

    def materials(self, printer_id):
        with self.store.transaction() as db:
            printer(db, printer_id)
            return materials(db, printer_id)

    def put_material(self, printer_id, data, actor):
        identifier(actor)
        with self.store.transaction(write=True) as db:
            record = printer(db, printer_id)
            ams, slot = identifier(data["ams_id"]), identifier(data["slot_id"])
            if set(data) - {"ams_id", "slot_id", *MATERIAL_FIELDS}:
                raise FactoryError("Unexpected material fields")
            if ams == "EXTERNAL":
                if slot != "SPOOL":
                    raise FactoryError("Use EXTERNAL/SPOOL for an external spool")
            elif record["ams_attached"] is not True or not isinstance(record["ams_slots"], list) or not any(
                item["ams_id"] == ams and item["slot_id"] == slot for item in record["ams_slots"]
            ):
                raise FactoryError("AMS slot has not been recorded for this printer")
            entry = {
                **dict.fromkeys(MATERIAL_FIELDS, UNKNOWN), "remaining_is_verified": False, **data,
                "printer_id": printer_id, "last_updated_at": now(), "observation_id": uuid.uuid4().hex,
            }
            remaining, verified, compatibility = (
                entry["estimated_remaining_g"], entry["remaining_is_verified"], entry["nozzle_compatibility"],
            )
            if type(verified) is not bool or (verified and not number(remaining)) or (
                remaining != UNKNOWN and not number(remaining)
            ):
                raise FactoryError("Verified remaining grams require a nonnegative measured value")
            if compatibility != UNKNOWN and (
                not isinstance(compatibility, list) or not compatibility
                or not all(isinstance(item, dict) and set(item) == {"diameter_mm", "material"}
                           and number(item["diameter_mm"], 0.001) and isinstance(item["material"], str)
                           and item["material"] not in ("", UNKNOWN) for item in compatibility)
            ):
                raise FactoryError("Invalid material nozzle compatibility")
            db.execute("INSERT OR REPLACE INTO materials VALUES(?,?,?,?)", (printer_id, ams, slot, encoded(entry)))
            invalidate_printer(db, printer_id, actor)
            audit(db, printer_id, "MATERIAL_RECORDED", actor, {"ams_id": ams, "slot_id": slot})
            return entry
