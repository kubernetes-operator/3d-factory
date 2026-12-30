"""Store only validated observations and derive a fresh, fail-closed queue view."""
from datetime import datetime, timezone
import fcntl
import json
import os
import re
import time

from gateway.registry import UNKNOWN, materials, printer, printers
from gateway.store import audit, encoded, fingerprint
from workers.cad.storage import FactoryError, directory

from .transport import CAPABILITIES, TransportError

TTL = 120
LAN_SOURCE = "LIVE_MQTT_LAN_READ_ONLY"
REASONS = {
    "PILOT_A1_01_ONLY", "MISSING_REGISTERED_DEVICE_ADDRESS", "MISSING_REGISTERED_IDENTITY_REFERENCE",
    "MISSING_APPROVED_READ_ONLY_ENDPOINT", "INVALID_MONITOR_CONFIGURATION", "READ_ONLY_ENDPOINT_NOT_APPROVED",
    "UNSUPPORTED_READ_ONLY_TRANSPORT", "RELAY_BINDING_MISMATCH", "INVALID_HTTPS_ENDPOINT",
    "INVALID_CA_REFERENCE", "INVALID_SECRET_REFERENCE", "SECRET_UNAVAILABLE_OR_INSECURE",
    "CA_TRUST_CONFIGURATION_INVALID", "AUTHENTICATION_FAILED", "READ_ONLY_GET_UNAVAILABLE",
    "RELAY_ENDPOINT_CHANGED", "TELEMETRY_TOO_LARGE", "TLS_VERIFICATION_FAILED", "NETWORK_TIMEOUT", "NETWORK_UNAVAILABLE",
    "INVALID_TELEMETRY", "IDENTITY_MISMATCH", "OBSERVATION_TIME_INVALID", "REGISTRY_CHANGED", "DISCONNECTED",
}
FIELDS = (
    "firmware_version", "connection_status", "printer_status", "current_job", "progress_percent",
    "remaining_seconds", "nozzle_diameter", "nozzle_material", "nozzle_temperature", "bed_temperature",
    "ams_attached", "ams_slots", "filament_type", "filament_color", "filament_remaining_g", "bed_ready",
)
STATES = {"IDLE", "PRINTING", "BUSY", "PAUSED", "ERROR", "MAINTENANCE"}
FILAMENTS = {"PLA", "PETG", "TPU", "ABS", "ASA", "PA", "PC", "PVA", "PET", "PLA-CF", "PA-CF", "PETG-CF"}
COLORS = {"WHITE", "BLACK", "RED", "GREEN", "BLUE", "YELLOW", "ORANGE", "GRAY", "GREY", "PURPLE", "PINK", "NATURAL"}
NOZZLES = {"STAINLESS_STEEL", "HARDENED_STEEL", "STEEL", "BRASS"}


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def bounded(value, low, high):
    return value if type(value) in (int, float) and low <= value <= high else UNKNOWN


def label(value, allowed):
    return value if isinstance(value, str) and value in allowed else UNKNOWN


def color(value):
    if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6,8}", value):
        return value.upper()
    return label(value, COLORS)


def slot_rows(value):
    if not isinstance(value, list):
        return UNKNOWN
    rows = []
    seen = set()
    for item in value[:64]:
        if not isinstance(item, dict):
            continue
        ams, slot = item.get("ams_id"), item.get("slot_id")
        if not isinstance(ams, str) or not re.fullmatch(r"AMS-[0-9]{1,2}", ams):
            continue
        if not isinstance(slot, str) or not re.fullmatch(r"[0-9]{1,2}", slot):
            continue
        if (ams, slot) in seen:
            continue
        seen.add((ams, slot))
        rows.append({
            "ams_id": ams, "slot_id": slot, "filament_type": label(item.get("filament_type"), FILAMENTS),
            "filament_color": color(item.get("filament_color")), "filament_remaining_g": UNKNOWN,
        })
    return rows if rows or not value else UNKNOWN


def normalize(device, identity, status, capabilities, material, source, current, ttl):
    if (identity.get("printer_id"), identity.get("printer_model"), identity.get("device_serial_ref")) != (
        device["printer_id"], device["printer_model"], device["device_serial_ref"],
    ):
        raise TransportError("IDENTITY_MISMATCH")
    observed = current
    if source == "LIVE_HTTPS_READ_ONLY":
        raw = status.get("observed_at")
        try:
            if not isinstance(raw, str) or len(raw) > 40:
                raise ValueError
            date = datetime.fromisoformat(raw)
            if date.tzinfo is None:
                raise ValueError
            observed = date.timestamp()
            if not current - ttl < observed <= current:
                raise ValueError
        except (ValueError, OSError, OverflowError):
            raise TransportError("OBSERVATION_TIME_INVALID", "STALE") from None
    firmware = identity.get("firmware_version")
    attached = status.get("ams_attached")
    state = label(status.get("printer_status"), STATES)
    data = {
        "firmware_version": firmware if isinstance(firmware, str) and re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){1,4}", firmware) else UNKNOWN,
        "connection_status": label(status.get("connection_status"), {"ONLINE", "OFFLINE", "ERROR"}),
        "printer_status": state,
        # Job names may contain filenames, paths or credentials supplied by other systems.
        "current_job": "ACTIVE_REDACTED" if state in {"PRINTING", "PAUSED"} and status.get("current_job") else UNKNOWN,
        "progress_percent": bounded(status.get("progress_percent"), 0, 100),
        "remaining_seconds": bounded(status.get("remaining_seconds"), 0, 31_536_000),
        "nozzle_diameter": bounded(status.get("nozzle_diameter"), 0.1, 2),
        "nozzle_material": label(status.get("nozzle_material"), NOZZLES),
        "nozzle_temperature": bounded(status.get("nozzle_temperature"), -50, 500),
        "bed_temperature": bounded(status.get("bed_temperature"), -50, 300),
        "ams_attached": attached if type(attached) is bool else UNKNOWN,
        "ams_slots": [] if attached is False else slot_rows(material.get("ams_slots")) if attached is True else UNKNOWN,
        "filament_type": label(material.get("filament_type"), FILAMENTS),
        "filament_color": color(material.get("filament_color")), "filament_remaining_g": UNKNOWN, "bed_ready": UNKNOWN,
    }
    supported = {key: capabilities.get(key) is True for key in ("status", "materials")}
    return data, supported, observed


def manual_conflicts(device, recorded, data):
    conflicts = []
    for manual, observed in (
        ("firmware_version", "firmware_version"), ("nozzle_diameter_mm", "nozzle_diameter"),
        ("nozzle_material", "nozzle_material"), ("ams_attached", "ams_attached"),
    ):
        if device[manual] != UNKNOWN and data[observed] != UNKNOWN and device[manual] != data[observed]:
            conflicts.append(manual)
    if isinstance(device["ams_slots"], list) and isinstance(data["ams_slots"], list):
        def keys(items):
            return {(item["ams_id"], item["slot_id"]) for item in items}
        if keys(device["ams_slots"]) != keys(data["ams_slots"]):
            conflicts.append("ams_slots")
    spools = {(item["ams_id"], item["slot_id"]): item for item in recorded}
    observed = data["ams_slots"] if isinstance(data["ams_slots"], list) else []
    if data["ams_attached"] is False:
        observed = [{"ams_id": "EXTERNAL", "slot_id": "SPOOL", **{
            key: data[key] for key in ("filament_type", "filament_color")
        }}]
    for slot in observed:
        entry = spools.get((slot["ams_id"], slot["slot_id"]))
        if entry:
            for key in ("filament_type", "filament_color"):
                if entry[key] != UNKNOWN and slot[key] != UNKNOWN and entry[key] != slot[key]:
                    conflicts.append(key)
    return sorted(set(conflicts))


def observation_table(source):
    return "lan_observations" if source == LAN_SOURCE else "monitor_observations"


def observation(db, device, current, source="LIVE_HTTPS_READ_ONLY"):
    table = observation_table(source)
    row = db.execute(f"SELECT * FROM {table} WHERE printer_id=?", (device["printer_id"],)).fetchone()
    result = {
        "printer_id": device["printer_id"], "printer_model": device["printer_model"],
        "data_source": "MOCK" if source == "MOCK" else UNKNOWN,
        **dict.fromkeys(FIELDS, UNKNOWN), "observed_at": UNKNOWN, "last_success_at": UNKNOWN,
        "field_sources": {}, "conflicts": [], "capabilities": CAPABILITIES[device["printer_model"]],
    }
    if row is None:
        return {**result, "state": "UNKNOWN"}
    result["last_success_at"] = stamp(row["last_success"]) if row["last_success"] is not None else UNKNOWN
    state = row["state"]
    payload = json.loads(row["body"])
    if row["source"] != source or row["revision"] != device["revision"]:
        state = "STALE"
    elif state == "FRESH" and not 0 <= current - row["observed"] < row["ttl"]:
        state = "STALE"
    if state == "FRESH":
        data = payload["data"]
        result.update(data, data_source=source, observed_at=stamp(row["observed"]), field_sources=payload["field_sources"],
                      conflicts=manual_conflicts(device, materials(db, device["printer_id"]), data))
        result["capabilities"] = {**result["capabilities"], **payload["capabilities"]}
    else:
        result["connection_status"] = state if state in {"OFFLINE", "ERROR", "STALE"} else UNKNOWN
        if row["reason"]:
            result["reason"] = row["reason"]
    return {**result, "state": state}


class Monitor:
    def __init__(self, store, transport, clock=time.time, sleeper=time.sleep, ttl=TTL):
        if (transport.source == "MOCK") != store.mock:
            raise FactoryError("Monitor transport and storage modes must match")
        if type(ttl) is not int or ttl <= 0:
            raise FactoryError("TTL must be a positive integer")
        self.store, self.transport, self.clock, self.sleep, self.ttl = store, transport, clock, sleeper, ttl
        self.locks = directory(store.path.parent / "monitor-locks")

    def devices(self, selected=None):
        with self.store.transaction() as db:
            return [printer(db, selected)] if selected else printers(db)

    def discover(self, selected=None):
        return self.transport.discover(self.devices(selected))

    def current(self, key):
        table = observation_table(self.transport.source)
        with self.store.transaction(write=True) as db:
            device = printer(db, key)
            result = observation(db, device, self.clock(), self.transport.source)
            if result["state"] == "STALE":
                changed = db.execute(
                    f"UPDATE {table} SET state='STALE' WHERE printer_id=? AND state='FRESH'",
                    (key,),
                ).rowcount
                if changed:
                    audit(db, key, "MONITOR_STATE_CHANGED", "monitor",
                          {"from": "FRESH", "to": "STALE", "source": self.transport.source})
            return result

    def save(self, device, state, reason=None, data=None, capabilities=None, observed=None, retry_after=None):
        now = self.clock()
        key = device["printer_id"]
        table = observation_table(self.transport.source)
        with self.store.transaction(write=True) as db:
            current = printer(db, key)
            if current["revision"] != device["revision"]:
                state, reason, data = "STALE", "REGISTRY_CHANGED", None
            previous = db.execute(f"SELECT * FROM {table} WHERE printer_id=?", (key,)).fetchone()
            last_success = now if state == "FRESH" else previous["last_success"] if previous else None
            payload = {
                "data": data or {}, "capabilities": capabilities or {},
                "field_sources": {k: self.transport.source for k,v in (data or {}).items() if v != UNKNOWN},
            }
            if state == "FRESH":
                payload["field_sources"].update(printer_id=self.transport.source, printer_model=self.transport.source)
            effective = observation(db, current, now, self.transport.source)["state"] if previous else None
            signature = fingerprint({"state": state, "reason": reason, **payload})
            db.execute(f"""
                INSERT OR REPLACE INTO {table}
                (printer_id,revision,source,state,reason,observed,last_success,ttl,retry_after,signature,body)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (key, current["revision"], self.transport.source, state, reason, observed,
                  last_success, self.ttl, retry_after, signature, encoded(payload)))
            view = observation(db, current, now, self.transport.source)
            if not previous or previous["signature"] != signature or effective != state:
                audit(db, key, "MONITOR_STATE_CHANGED", "monitor", {
                    "from": effective, "to": state, "source": self.transport.source,
                    "reason": reason, "observed_fields": sorted(payload["field_sources"]),
                    "conflicts": view["conflicts"],
                })
            return view

    def collect(self, key):
        device, = self.devices(key)
        fd = os.open(self.locks / (fingerprint(key) + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {**self.current(key), "collection": "IN_PROGRESS"}
            with self.store.transaction() as db:
                row = db.execute("SELECT retry_after,revision FROM monitor_observations WHERE printer_id=?", (key,)).fetchone()
                if row and row["revision"] == device["revision"] and (row["retry_after"] or 0) > self.clock():
                    return {**self.current(key), "collection": "BACKOFF"}
            for attempt in range(3):
                session = None
                try:
                    session = self.transport.connect(device)
                    data, capabilities, observed = normalize(
                        device, self.transport.get_identity(session), self.transport.get_status(session),
                        self.transport.get_capabilities(session), self.transport.get_materials(session),
                        self.transport.source, self.clock(), self.ttl,
                    )
                    if data["connection_status"] != "ONLINE":
                        failure = label(data["connection_status"], {"ERROR", "OFFLINE"})
                        return self.save(device, failure, retry_after=self.clock() + 4)
                    return self.save(device, "FRESH", data=data, capabilities=capabilities, observed=observed)
                except TransportError as exc:
                    if exc.retryable and attempt < 2:
                        self.sleep(2 ** attempt)
                        continue
                    reason = exc.reason if exc.reason in REASONS else "INVALID_TELEMETRY"
                    state = exc.state if exc.state in {"BLOCKED", "OFFLINE", "ERROR", "STALE", "UNSUPPORTED"} else "ERROR"
                    return self.save(device, state, reason, retry_after=self.clock() + 8 if exc.retryable else None)
                finally:
                    if session is not None:
                        self.transport.disconnect(session)

    def disconnect(self, key):
        device, = self.devices(key)
        fd = os.open(self.locks / (fingerprint(key) + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self.save(device, "UNKNOWN", "DISCONNECTED")
