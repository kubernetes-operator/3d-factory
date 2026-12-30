"""Import Studio inventory without persisting private values into the registry."""
import csv
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid
from contextlib import contextmanager

from gateway.monitor.worker import observation
from gateway.registry import MODELS, UNKNOWN, identifier, invalidate_printer, printer
from gateway.store import Store, audit, encoded, fingerprint
from workers.cad.design import ROOT, now
from workers.cad.storage import FactoryError, directory, parse_json

EXAMPLE = Path("config/device-mapping.example.csv")
PRIVATE = Path("var/gateway")
FLEET = {f"{model}-{n:02d}": model for model, count in MODELS.items() for n in range(1, count + 1)}
REQUIRED = {"printer_id", "model"}
IDENTITY_FIELDS = ("device_serial", "display_name", "ip_address", "firmware")
FIELDS = REQUIRED | set(IDENTITY_FIELDS) | {"identity_verified"}


@contextmanager
def private_file(path, *, text=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r", encoding="utf-8-sig", newline="") if text else os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise FactoryError("Use an owner-only regular file in var/gateway")
        yield stream


def normalize(rows):
    if not isinstance(rows, list) or len(rows) != len(FLEET):
        raise FactoryError(f"Mapping must contain exactly {len(FLEET)} fleet rows")
    result, aliases, serials = [], set(), set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not REQUIRED <= set(row) <= FIELDS:
            raise FactoryError(f"Invalid mapping columns at row {index}")
        if any(not isinstance(v, str) for k, v in row.items() if k != "identity_verified"):
            raise FactoryError(f"Invalid or missing text field at row {index}")
        key = row["printer_id"].strip()
        if key not in FLEET or key in aliases:
            raise FactoryError(f"Invalid or duplicate printer alias at row {index}")
        if row["model"].strip() != FLEET[key]:
            raise FactoryError(f"Printer model mismatch for {key}")
        values = {field: row.get(field, UNKNOWN).strip() or UNKNOWN for field in IDENTITY_FIELDS}
        serial = values["device_serial"].upper()
        values["device_serial"] = serial
        if serial != UNKNOWN:
            if not re.fullmatch(r"[A-Z0-9-]{3,64}", serial):
                raise FactoryError(f"Invalid serial format for {key}")
            if serial in serials:
                raise FactoryError(f"Duplicate device serial for {key}")
            serials.add(serial)
        if values["ip_address"] != UNKNOWN:
            try:
                values["ip_address"] = str(ipaddress.ip_address(values["ip_address"]))
            except ValueError:
                raise FactoryError(f"Invalid IP address for {key}") from None
        name = values["display_name"]
        firmware = values["firmware"]
        if len(name) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise FactoryError(f"Invalid display name for {key}")
        if firmware != UNKNOWN and not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,4}", firmware):
            raise FactoryError(f"Invalid firmware version for {key}")
        confirmation = row.get("identity_verified")
        if (confirmation is not None and type(confirmation) is not bool) or (confirmation and serial == UNKNOWN):
            raise FactoryError(f"Identity confirmation requires a known serial for {key}")
        aliases.add(key)
        result.append({"printer_id": key, "model": FLEET[key], "identity_verified": confirmation, **values})
    return sorted(result, key=lambda row: row["printer_id"])


def csv_rows(stream):
    reader = csv.DictReader(stream, strict=True)
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)) or not REQUIRED <= set(headers) <= FIELDS:
        raise FactoryError("Invalid CSV headers")
    rows = []
    for row in reader:
        confirmation = row.get("identity_verified", "")
        if confirmation not in {"true", "false", "UNKNOWN", ""}:
            raise FactoryError("Invalid CSV identity_verified")
        row["identity_verified"] = {"true": True, "false": False}.get(confirmation)
        rows.append(row)
    return rows


def read_mapping(root, supplied):
    path = root / supplied
    example = path == root / EXAMPLE
    if not example and (path.parent != root / PRIVATE or path.suffix.lower() not in {".csv", ".json"}
                        or path.parent.resolve() != root / PRIVATE):
        raise FactoryError("Keep mapping input directly inside var/gateway")
    try:
        if example:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = normalize(csv_rows(stream))
            if any(row[field] != UNKNOWN for row in rows for field in IDENTITY_FIELDS):
                raise FactoryError("Bundled example must contain only UNKNOWN private fields")
            return rows
        with private_file(path, text=path.suffix.lower() == ".csv") as stream:
            rows = csv_rows(stream) if path.suffix.lower() == ".csv" else parse_json(stream)
        return normalize(rows)
    except FactoryError:
        raise
    except (OSError, csv.Error, ValueError):
        raise FactoryError("Cannot read mapping input") from None


def identity_tag(secret, field, value):
    return hmac.digest(secret, (field + "\0" + value).encode(), "sha256").hex()


class DeviceMapping:
    def __init__(self, store, root):
        self.store = store
        self.key_file = root / PRIVATE / "device-mapping.key"

    def key(self):
        try:
            with private_file(self.key_file) as stream:
                secret = stream.read(33)
            if len(secret) != 32:
                raise FactoryError("Invalid private mapping key")
            return secret
        except FileNotFoundError:
            return None

    def create_key(self):
        directory(self.key_file.parent)
        secret = os.urandom(32)
        fd = os.open(self.key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(secret)
            stream.flush()
            os.fsync(stream.fileno())
        return secret

    def plan(self, db, rows, secret):
        before = []
        plans = []
        stored = {r["printer_id"]: r for r in db.execute("SELECT * FROM studio_device_mapping")}
        if stored and secret is None:
            raise FactoryError("Private mapping key is missing")
        owners = {r["serial_tag"]: r["printer_id"] for r in stored.values() if r["serial_tag"]}
        for row in rows:
            key = row["printer_id"]
            device = printer(db, key)
            if device["printer_model"] != row["model"]:
                raise FactoryError(f"Registry model mismatch for {key}")
            old = stored.get(key)
            if old and old["serial_ref"] != device["device_serial_ref"]:
                raise FactoryError(f"Registry identity changed independently for {key}")
            previous = json.loads(old["field_tags"]) if old else {}
            fields = dict(previous)
            changes, replacements = [], []
            for field in IDENTITY_FIELDS:
                value = row[field]
                if value == UNKNOWN:
                    continue
                tag = identity_tag(secret, field, value) if secret else "NEW"
                if secret is None or previous.get(field) != tag:
                    changes.append(field)
                    if field in previous:
                        replacements.append(field)
                fields[field] = tag
            tag = fields.get("device_serial")
            if secret and tag in owners and owners[tag] != key:
                raise FactoryError(f"Device serial already belongs to another alias: {key}")
            confirmed = bool(old and old["identity_verified"])
            if "device_serial" in changes:
                confirmed = row["identity_verified"] is True
                if device["device_serial_ref"] != UNKNOWN:
                    replacements.append("device_serial_ref")
            elif row["device_serial"] != UNKNOWN and row["identity_verified"] is not None:
                confirmed = row["identity_verified"]
            if confirmed != bool(old and old["identity_verified"]):
                changes.append("identity_verified")
            plans.append((device, fields, confirmed, changes, replacements))
            before.append([device["revision"], previous, bool(old and old["identity_verified"])])
        return plans, fingerprint({"rows": rows, "registry": before})

    def run(self, rows, *, token=None, replace=False, actor="local-operator"):
        identifier(actor)
        with self.store.transaction(write=token is not None) as db:
            secret = self.key()
            plans, expected = self.plan(db, rows, secret)
            if token is None:
                return {"state": "PREVIEW", "preview_token": expected, "changes": [
                    {"printer_id": device["printer_id"], "fields": changes,
                     "replaces_existing": replacements}
                    for device, _, _, changes, replacements in plans
                ]}
            if not hmac.compare_digest(token, expected):
                raise FactoryError("Preview is stale or does not match this input")
            if any(plan[4] for plan in plans) and not replace:
                raise FactoryError("Existing mapping changes require --replace")
            if secret is None and any(plan[3] for plan in plans):
                secret = self.create_key()
                plans, _ = self.plan(db, rows, secret)
            changed = 0
            for device, fields, verified, changes, _ in plans:
                if not changes:
                    continue
                key, old_ref = device["printer_id"], device["device_serial_ref"]
                ref = old_ref
                if "device_serial" in changes:
                    ref = "ref:studio-" + uuid.uuid4().hex
                if ref != old_ref:
                    device.update(device_serial_ref=ref, revision=uuid.uuid4().hex, last_verified_at=UNKNOWN)
                    db.execute("UPDATE printers SET serial_ref=?, body=? WHERE id=?", (ref, encoded(device), key))
                    invalidate_printer(db, key, actor)
                db.execute("""
                    INSERT INTO studio_device_mapping VALUES(?,?,?,?,?,?)
                    ON CONFLICT(printer_id) DO UPDATE SET serial_ref=excluded.serial_ref,
                    serial_tag=excluded.serial_tag, field_tags=excluded.field_tags,
                    identity_verified=excluded.identity_verified, updated_at=excluded.updated_at
                """, (key, ref, fields.get("device_serial"), encoded(fields), int(verified), now()))
                audit(db, key, "STUDIO_DEVICE_MAPPING_APPLIED", actor, {"fields": changes})
                changed += 1
            return {"state": "APPLIED", "updated_count": changed}

    def status(self, selected=None):
        with self.store.transaction() as db:
            result = []
            for key in (selected,) if selected else FLEET:
                device = printer(db, key)
                row = db.execute("SELECT * FROM studio_device_mapping WHERE printer_id=?", (key,)).fetchone()
                fields = json.loads(row["field_tags"]) if row else {}
                current = observation(db, device, time.time())
                state = "REGISTERED"
                if row and row["serial_tag"] and row["identity_verified"]:
                    state = "CONNECTION_PENDING" if "ip_address" in fields else "IDENTITY_VERIFIED"
                if row and (row["serial_ref"] != device["device_serial_ref"] or not self.key_file.is_file()):
                    state = "BLOCKED"
                elif current["conflicts"] or current["state"] in {"BLOCKED", "ERROR", "OFFLINE", "STALE", "UNSUPPORTED"}:
                    state = "BLOCKED"
                elif row and row["serial_tag"] and current["state"] == "FRESH" and current["connection_status"] == "ONLINE":
                    state = "MONITORING_ACTIVE"
                result.append({"printer_id": key, "model": device["printer_model"], "state": state,
                               "identity_verified": bool(row and row["identity_verified"] and state != "BLOCKED"),
                               "known_fields": sorted(fields), "monitoring_state": current["state"]})
            return result


def configure_mapping(groups):
    commands = groups.add_parser("mapping").add_subparsers(dest="action", required=True)
    for action in ("validate", "preview", "import"):
        child = commands.add_parser(action)
        child.add_argument("file", type=Path)
        if action == "import":
            child.add_argument("--apply", required=True, action="store_true")
            child.add_argument("--preview-token", required=True)
            child.add_argument("--replace", action="store_true")
            child.add_argument("--actor", default="local-operator")
    commands.add_parser("status")


def execute_mapping(args):
    if args.action == "status":
        return {"devices": DeviceMapping(Store(), ROOT).status()}
    rows = read_mapping(ROOT, args.file)
    mapping = DeviceMapping(Store(), ROOT)
    if args.action == "validate":
        result = mapping.run(rows)
        return {"state": "VALID", "count": len(rows),
                "serials_provided": sum(r["device_serial"] != UNKNOWN for r in rows),
                "replacements": sum(bool(item["replaces_existing"]) for item in result["changes"])}
    if args.action == "preview":
        return mapping.run(rows)
    if ROOT / args.file == ROOT / EXAMPLE:
        raise FactoryError("The bundled example is for validation and preview")
    return mapping.run(rows, token=args.preview_token, replace=args.replace, actor=args.actor)
