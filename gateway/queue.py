"""Fail-closed approval and reservation workflow for the local print queue."""
import json
import re
import time
import uuid
from zipfile import BadZipFile

from workers.cad.design import now
from workers.cad.storage import FactoryError
from .matching import QUALITY, assess, rank
from .monitor.worker import observation
from .registry import dimensions, identifier, materials, number, printer, printers
from .store import audit, encoded, fingerprint, history

GATES = {
    "DESIGN_APPROVED": "designer",
    "PROFILE_APPROVED": "profile_reviewer",
    "ARTIFACT_VERIFIED": "qa",
    "PRINTER_COMPATIBLE": "qa",
    "MATERIAL_CONFIRMED": "operator",
    "BED_READY_CONFIRMED": "operator",
    "OPERATOR_APPROVED": "operator",
}
REQUEST = (
    "design_id", "design_version", "sku", "requested_quantity", "requested_filament", "requested_color",
    "requested_nozzle", "quality_profile", "target_printer",
)


def validate_request(data):
    if set(data) - {"requested_filament_product"} != set(REQUEST):
        raise FactoryError("Invalid print request fields")
    for key in ("design_id", "sku", "requested_filament", "requested_color"):
        identifier(data[key])
    if "requested_filament_product" in data:
        product = data["requested_filament_product"]
        if not isinstance(product, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .+()/-]{0,79}", product):
            raise FactoryError("Invalid filament product")
    if data["target_printer"] is not None:
        identifier(data["target_printer"])
    if any(type(data[k]) is not int or data[k] <= 0 for k in ("design_version", "requested_quantity")):
        raise FactoryError("Version and quantity must be positive integers")
    if not number(data["requested_nozzle"], 0.001) or data["quality_profile"] != QUALITY:
        raise FactoryError("Unsupported nozzle or quality request")
    return {**data, "requested_nozzle": float(data["requested_nozzle"])}


def load_job(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise FactoryError(f"Unknown job: {job_id}")
    return row


def release(db, job_id, actor, reason):
    row = db.execute("SELECT printer_id FROM reservations WHERE job_id=?", (job_id,)).fetchone()
    if row:
        db.execute("DELETE FROM reservations WHERE job_id=?", (job_id,))
        db.execute("UPDATE jobs SET status='PENDING_REVIEW',updated_at=? WHERE id=?", (now(), job_id))
        audit(db, job_id, "RESERVATION_RELEASED", actor, {"reason": reason, **dict(row)})


def reap(db, current):
    expired = list(db.execute("SELECT job_id FROM reservations WHERE expires <= ?", (current,)))
    for row in expired:
        release(db, row["job_id"], "system", "APPROVAL_EXPIRED")


def gate_status(db, job, device, scope, current):
    rows = {r["gate"]: r for r in db.execute(
        "SELECT * FROM approvals WHERE job_id=? AND printer_id=?", (job, device),
    )}
    states = {}
    for gate in GATES:
        row = rows.get(gate)
        if row is None:
            state = "PENDING"
        elif row["state"] == "REVOKED":
            state = "REVOKED"
        elif row["scope"] != scope:
            state = "STALE"
        elif row["expires"] <= current:
            state = "EXPIRED"
        else:
            state = "APPROVED"
        states[gate] = {"state": state, "expires_at_epoch": row["expires"] if row else None}
    return states


class PrintQueue:
    def __init__(self, store, artifacts, clock=time.time):
        if not store.mock:
            from .artifacts import Artifacts
            if type(artifacts) is not Artifacts:
                raise FactoryError("Only the verified workspace artifact reader may be used in the offline queue")
        self.store, self.artifacts, self.clock = store, artifacts, clock

    def create(self, request, key, actor):
        identifier(key)
        identifier(actor)
        request = validate_request(request)
        digest = fingerprint(request)
        with self.store.transaction(write=True) as db:
            old = db.execute("SELECT * FROM jobs WHERE idem=?", (key,)).fetchone()
            if old:
                if old["request_hash"] != digest:
                    raise FactoryError("Idempotency key conflicts with an existing request")
                return self.view(db, old)
            duplicate = db.execute("SELECT id FROM jobs WHERE request_hash=? AND status != 'CANCELLED'", (digest,)).fetchone()
            if duplicate:
                raise FactoryError(f"Duplicate active print request: {duplicate['id']}")
            if request["target_printer"]:
                printer(db, request["target_printer"])
            source = self.artifacts.read(request)
            job_id = uuid.uuid4().hex
            stamp = now()
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)", (
                job_id, key, digest, encoded(request), encoded(source), "PENDING_REVIEW", stamp, stamp,
            ))
            audit(db, job_id, "JOB_CREATED", actor, {"request_sha256": digest, "artifact_manifest": source["artifact_manifest"]})
            return self.view(db, load_job(db, job_id))

    def view(self, db, row):
        request, source = json.loads(row["request"]), json.loads(row["source"])
        key = request["target_printer"]
        profile = source["profiles"].get(printer(db, key)["printer_model"]) if key else None
        profiles = source["profiles"]
        reservation = db.execute("SELECT * FROM reservations WHERE job_id=?", (row["id"],)).fetchone()
        if reservation:
            profile = next(p for p in profiles.values() if p["profile_id"] == reservation["profile_id"])
        quantity = request["requested_quantity"]
        def estimate(field):
            return profile[field] * quantity if profile and number(profile[field]) else None
        return {
            "job_id": row["id"], **request, "idempotency_key": row["idem"], "artifact_manifest": source["artifact_manifest"],
            "sliced_3mf_sha256": {p["profile_id"]: p["sliced_3mf_sha256"] for p in profiles.values()},
            "estimated_seconds": estimate("estimated_print_seconds"), "estimated_filament_g": estimate("estimated_filament_g"),
            "job_status": row["status"], "approval_status": "APPROVED_MOCK" if reservation else "PENDING",
            "reservation": dict(reservation) if reservation else None, "dispatch_allowed": False,
            "production_comparison": source["production_comparison"],
            "render_references": {p["profile_id"]: p["render_reference"] for p in profiles.values()},
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def get(self, job_id=None):
        with self.store.transaction(write=True) as db:
            reap(db, self.clock())
            if job_id:
                return self.view(db, load_job(db, job_id))
            return [self.view(db, row) for row in db.execute("SELECT * FROM jobs ORDER BY created_at,id")]

    def cancel(self, job_id, actor):
        identifier(actor)
        with self.store.transaction(write=True) as db:
            row = load_job(db, job_id)
            if row["status"] != "CANCELLED":
                release(db, job_id, actor, "JOB_CANCELLED")
                db.execute("UPDATE jobs SET status='CANCELLED',updated_at=? WHERE id=?", (now(), job_id))
                audit(db, job_id, "JOB_CANCELLED", actor, {})
            return self.view(db, load_job(db, job_id))

    def history(self, job_id):
        with self.store.transaction() as db:
            load_job(db, job_id)
            return history(db, job_id)

    def inputs(self, row):
        request, saved = json.loads(row["request"]), json.loads(row["source"])
        current = self.artifacts.read(request)
        if fingerprint(request) != row["request_hash"] or saved != current or not dimensions(current["dimensions_mm"]):
            raise FactoryError("Pinned design, profile, artifact, or provenance changed")
        return request, current

    def candidate(self, db, row, request, source, device):
        key = device["printer_id"]
        occupied = db.execute(
            "SELECT 1 FROM reservations WHERE printer_id=? AND job_id!=? AND expires>?", (key, row["id"], self.clock()),
        ).fetchone()
        observed = None
        effective = device
        if not self.store.mock:
            observed = observation(db, device, self.clock())
            effective = {**device, "connection_status": observed["connection_status"],
                         "printer_status": observed["printer_status"]}
        candidate = assess(request, source, effective, materials(db, key), occupied is not None)
        if observed is not None:
            candidate["monitoring_state"] = observed["state"]
            if observed["state"] != "FRESH":
                candidate["reasons"].append("MONITOR_" + observed["state"])
            if observed["conflicts"]:
                candidate["reasons"].append("MONITOR_INVENTORY_CONFLICT")
        candidate["scope"] = fingerprint({
            "job_id": row["id"], "request": request, "source": source, "printer": device, "spool": candidate["material"],
        })
        candidate["approvals"] = gate_status(db, row["id"], key, candidate["scope"], self.clock())
        candidate["compatible"] = not candidate["reasons"]
        return candidate

    def evaluate(self, job_id, *, persist=True):
        with self.store.transaction(write=persist) as db:
            if persist:
                reap(db, self.clock())
            row = load_job(db, job_id)
            if row["status"] == "CANCELLED":
                return {"job_id": job_id, "job_status": "CANCELLED", "recommended": None, "candidates": [], "dispatch_allowed": False}
            error, candidates = None, []
            try:
                request, source = self.inputs(row)
                candidates = [self.candidate(db, row, request, source, p) for p in printers(db)]
            except (ValueError, OSError, KeyError, TypeError, BadZipFile) as exc:
                error = str(exc)
            ranked = sorted((item for item in candidates if item["compatible"]), key=rank)
            reservation = db.execute("SELECT * FROM reservations WHERE job_id=?", (job_id,)).fetchone()
            if reservation and not any(
                item["printer_id"] == reservation["printer_id"] and item["scope"] == reservation["scope"]
                and all(g["state"] == "APPROVED" for g in item["approvals"].values()) for item in ranked
            ):
                if persist:
                    release(db, job_id, "system", "REVALIDATION_FAILED")
                reservation = None
            status = "RESERVED_MOCK" if reservation else "PENDING_REVIEW" if ranked else "BLOCKED"
            recommended = ranked[0]["printer_id"] if ranked else None
            if persist:
                detail = {"status": status, "recommended": recommended, "artifact_error": error,
                          "rejected": {p["printer_id"]: p["reasons"] for p in candidates if p["reasons"]}}
                db.execute("UPDATE jobs SET status=?,updated_at=? WHERE id=?", (status, now(), job_id))
                audit(db, job_id, "JOB_EVALUATED", "system", detail)
            return {
                "job_id": job_id, "job_status": status, "recommended": recommended,
                "artifact_error": error, "candidates": candidates, "dispatch_allowed": False,
            }

    def approve(self, job_id, printer_id, gate, actor, role, evidence, ttl=900, revoke=False):
        identifier(actor)
        if gate not in GATES or GATES[gate] != role or not evidence.strip() or len(evidence) > 500:
            raise FactoryError("A permitted role and explicit evidence are required for this approval")
        if type(ttl) is not int or not 1 <= ttl <= 86400:
            raise FactoryError("Approval TTL must be 1 to 86400 seconds")
        with self.store.transaction(write=True) as db:
            current = int(self.clock())
            reap(db, current)
            row = load_job(db, job_id)
            if row["status"] == "CANCELLED":
                raise FactoryError("Cancelled job")
            device = printer(db, printer_id)
            params = (job_id, printer_id, gate)
            old = db.execute("SELECT * FROM approvals WHERE job_id=? AND printer_id=? AND gate=?", params).fetchone()
            if revoke:
                if old is None:
                    raise FactoryError("Approval does not exist")
                if old["state"] != "REVOKED":
                    db.execute("UPDATE approvals SET state='REVOKED' WHERE job_id=? AND printer_id=? AND gate=?", params)
                    release(db, job_id, actor, "APPROVAL_REVOKED")
                    audit(db, job_id, "APPROVAL_REVOKED", actor, {"printer_id": printer_id, "gate": gate,
                          "role": role, "evidence": evidence, "scope": old["scope"]})
                return {"gate": gate, "state": "REVOKED"}
            request, source = self.inputs(row)
            result = self.candidate(db, row, request, source, device)
            profile, scope = result["profile"], result["scope"]
            if not profile or (request["target_printer"] and request["target_printer"] != printer_id):
                raise FactoryError("No artifact profile for this target printer")
            permitted = {
                "DESIGN_APPROVED": source["design_approved"] is True,
                "PROFILE_APPROVED": profile["verified"] is True and profile["approved"] is True,
                "ARTIFACT_VERIFIED": profile["internal_settings_verified"] is True,
                "PRINTER_COMPATIBLE": result["compatible"],
                "MATERIAL_CONFIRMED": result["compatible"] and result["material"] is not None,
                "BED_READY_CONFIRMED": result["compatible"],
                "OPERATOR_APPROVED": result["compatible"] and all(
                    approval["state"] == "APPROVED" for key, approval in result["approvals"].items() if key != gate
                ),
            }
            if not permitted[gate]:
                raise FactoryError(f"Evidence check blocked {gate}: {', '.join(result['reasons'])}")
            if old and old["state"] == "APPROVED" and old["scope"] == scope and old["expires"] > current:
                if (old["actor"], old["role"], old["evidence"]) != (actor, role, evidence):
                    raise FactoryError("Revoke the current approval before replacing its attestation")
                return {"gate": gate, "state": "APPROVED", "expires_at_epoch": old["expires"], "duplicate": True}
            expires = current + ttl
            db.execute("""
                INSERT OR REPLACE INTO approvals(job_id,printer_id,gate,state,scope,actor,role,evidence,expires)
                VALUES(?,?,?,'APPROVED',?,?,?,?,?)
            """, (*params, scope, actor, role, evidence, expires))
            audit(db, job_id, "APPROVAL_RECORDED", actor, {"printer_id": printer_id, "gate": gate,
                  "scope": scope, "role": role, "evidence": evidence, "expires_at_epoch": expires})
            return {"gate": gate, "state": "APPROVED", "expires_at_epoch": expires, "duplicate": False}

    def reserve_mock(self, job_id, printer_id):
        if not self.store.mock:
            raise FactoryError("Reservation is enabled only in isolated mock storage")
        with self.store.transaction(write=True) as db:
            reap(db, self.clock())
            row = load_job(db, job_id)
            if row["status"] == "CANCELLED":
                raise FactoryError("Cancelled job")
            request, source = self.inputs(row)
            result = self.candidate(db, row, request, source, printer(db, printer_id))
            if not result["compatible"] or any(g["state"] != "APPROVED" for g in result["approvals"].values()):
                raise FactoryError("Mock reservation requires compatibility and all current approvals")
            existing = db.execute("SELECT * FROM reservations WHERE job_id=?", (job_id,)).fetchone()
            if existing:
                if existing["printer_id"] == printer_id and existing["scope"] == result["scope"]:
                    return self.view(db, row)
                raise FactoryError("Job already has a different reservation")
            profile, spool = result["profile"], result["material"]
            expires = min(g["expires_at_epoch"] for g in result["approvals"].values())
            db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?)", (
                printer_id, job_id, result["scope"], profile["profile_id"], profile["sliced_3mf_sha256"],
                spool["ams_id"], spool["slot_id"], expires,
            ))
            db.execute("UPDATE jobs SET status='RESERVED_MOCK',updated_at=? WHERE id=?", (now(), job_id))
            audit(db, job_id, "MOCK_RESERVED", "mock-gateway", {"printer_id": printer_id, "scope": result["scope"], "expires_at_epoch": expires})
            return self.view(db, load_job(db, job_id))
