"""Local trial evidence management. The queue is consulted without mutations."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from gateway.artifacts import Artifacts
from gateway.queue import GATES, PrintQueue, load_job
from gateway.registry import UNKNOWN, identifier, materials, printer
from gateway.releases.assets import Assets
from gateway.releases.design import Requests, digest, event
from gateway.releases.manager import ReleaseManager
from gateway.store import Store
from workers.cad.design import ROOT, now
from workers.cad.storage import FactoryError, directory, open_file, parse_json, revision_lock, write_json

from .quality import FAILURES, PHOTO_ROLES, image_record, inspection, policy, quantity, text, timestamp

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
HASH = re.compile(r"[a-f0-9]{64}")
CREATE_FIELDS = {"trial_id", "design_id", "version", "sku", "printer_id", "profile_id"}
STATE_BEFORE = {
    "prepare": {"DRAFT", "READY_FOR_REVIEW", "APPROVED_FOR_MANUAL_PRINT"},
    "approve": {"READY_FOR_REVIEW"}, "start": {"APPROVED_FOR_MANUAL_PRINT"},
    "finish": {"PRINTING_REPORTED"}, "photo": {"PRINT_COMPLETED", "PRINT_FAILED", "QA_PENDING", "QA_FAILED"},
    "qa-policy": {"PRINT_COMPLETED", "QA_PENDING", "QA_FAILED"},
    "inspect": {"QA_PENDING"}, "correction": {"PRINT_FAILED", "QA_FAILED"}, "qualify": {"QA_PASSED"},
}


class TrialManager:
    def __init__(self, root=ROOT, requests=None, assets=None, releases=None, queue=None):
        self.root = root.resolve(strict=True)
        self.requests = requests or Requests(self.root)
        self.cad = self.requests.cad
        self.assets = assets or Assets(self.root)
        self.releases = releases or ReleaseManager(self.root, self.requests, self.assets)
        self.queue = queue or PrintQueue(Store(self.root), Artifacts(self.root))
        self.folder = directory(self.cad.runtime.parent / "trials")

    def path(self, trial_id):
        if not isinstance(trial_id, str) or not ID.fullmatch(trial_id):
            raise FactoryError("Invalid trial ID")
        return self.folder / f"{trial_id}.json"

    def record(self, trial_id):
        with open_file(self.folder, [self.path(trial_id).name]) as stream:
            return parse_json(stream)

    def list(self, design_id=None, version=None, sku=None):
        rows = []
        for path in sorted(self.folder.glob("*.json")):
            if not ID.fullmatch(path.stem):
                continue
            row = self.record(path.stem)
            req = row["request"]
            if all(value is None or req[key] == value for key, value in (
                ("design_id", design_id), ("version", version), ("sku", sku),
            )):
                rows.append(self.view(row))
        return rows

    def source(self, request):
        design, version, sku = (request[key] for key in ("design_id", "version", "sku"))
        folder = self.cad.folder(design, version)
        receipt = self.cad.receipt(design, version)
        self.cad.check_sources(folder, receipt)
        manifest = self.cad.manifest(folder, receipt)
        model = next((row for row in manifest["models"] if row["sku"] == sku), None)
        if model is None:
            raise FactoryError("Unknown trial SKU")
        match = next(((path, row, profile) for path, row, profile in self.assets.slices(manifest, model)
                      if row["profile_id"] == request["profile_id"]), None)
        if match is None:
            raise FactoryError("A verified candidate 3MF must match the selected profile")
        _, row, profile = match
        with self.queue.store.transaction() as db:
            device = printer(db, request["printer_id"])
        if device["printer_model"] != profile["printer_model"]:
            raise FactoryError("Printer model does not match the candidate profile")
        return manifest, model, device, {
            "cad_manifest_sha256": digest(manifest), "stl_sha256": model["artifacts"]["STL"]["sha256"],
            "gcode_sha256": row["sliced_3mf_sha256"], "config_sha256": profile["config_sha256"],
            "profile_id": profile["profile_id"], "profile_version": profile["profile_version"],
            "printer_model": profile["printer_model"], "candidate_nozzle_mm": profile["nozzle_diameter"],
            "candidate_filament": profile["filament_type"], "layer_height_mm": .20,
        }

    def create(self, request, actor):
        if set(request) != CREATE_FIELDS or type(request["version"]) is not int:
            raise FactoryError("A trial ID, design version, SKU, printer and profile are required")
        path = self.path(request["trial_id"])
        for key in ("design_id", "sku", "printer_id", "profile_id"):
            identifier(request[key])
        with revision_lock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                previous = self.record(request["trial_id"])
                if previous["request"] != request:
                    raise FactoryError("Trial ID is already in use")
                return self.view(previous)
            _, _, _, source = self.source(request)
            row = {"schema_version": 1, "state": "DRAFT", "request": request, "source": source,
                   "actual": None, "approval": None, "output": None, "policy": None, "qa": None,
                   "qualification": None, "photos": {}, "corrections": [], "history": []}
            event(row, "TRIAL_DRAFT_CREATED", actor, scope=source)
            write_json(path, row)
            return self.view(row)

    def current(self, row):
        manifest, model, device, source = self.source(row["request"])
        if source != row["source"]:
            raise FactoryError("Trial CAD, profile or 3MF changed")
        if row["actual"] and (row["actual"]["printer_revision"] != device["revision"] or
                              device["nozzle_diameter_mm"] != row["actual"]["nozzle_mm"]):
            raise FactoryError("Trial printer revision or nozzle changed")
        return manifest, model, device

    def queue_job(self, row, job_id, actual):
        req = row["request"]
        with self.queue.store.transaction() as db:
            job = load_job(db, job_id)
            body, upstream = json.loads(job["request"]), json.loads(job["source"])
        if (job["status"] == "CANCELLED" or body["target_printer"] not in (None, req["printer_id"]) or
                (body["design_id"], body["design_version"], body["sku"], body["requested_nozzle"],
                 body["requested_filament"], body["requested_color"]) !=
                (req["design_id"], req["version"], req["sku"], actual["nozzle_mm"], actual["filament_type"],
                 actual["filament_color"]) or
                upstream["artifact_manifest"]["sha256"] != row["source"]["cad_manifest_sha256"] or
                upstream["profiles"][row["source"]["printer_model"]]["profile_id"] != req["profile_id"] or
                upstream["profiles"][row["source"]["printer_model"]]["sliced_3mf_sha256"] != row["source"]["gcode_sha256"]):
            raise FactoryError("Queue job is not bound to this trial")
        return job["request_hash"]

    def print_release(self, row, release_id, versions=None):
        req, source = row["request"], row["source"]
        if versions is None:
            value = self.releases.operate("print", release_id, "validate")
        else:
            # A caller already holds the shared design lock.
            folder = self.releases.location("print", release_id)
            with open_file(folder, ["manifest.json"]) as stream:
                manifest = parse_json(stream)
            if manifest["kind"] != "print":
                raise FactoryError("Expected a print release")
            value = self.releases.view(folder, manifest, versions)
        data = value["manifest"]
        if (data["identity"] != {"design_id": req["design_id"], "version": req["version"], "sku": req["sku"],
                                 "cad_manifest_sha256": source["cad_manifest_sha256"]} or
                data["selected_profile"] != req["profile_id"] or
                data["files"][f'{req["profile_id"]}.gcode.3mf']["sha256"] != source["gcode_sha256"] or
                (data["printer"] and data["printer"]["printer_id"] != req["printer_id"]) or
                (data["job"] and data["job"]["job_id"] != row["actual"]["job_id"])):
            raise FactoryError("Print release is not bound to this trial")
        return value

    def prepare(self, row, data):
        _, _, device = self.current({**row, "actual": None})
        actual = {key: identifier(data[key]) for key in ("job_id", "print_release_id", "filament_type", "filament_color")}
        actual["nozzle_mm"] = quantity(data["nozzle_mm"], .1)
        if (data.get("confirmed") is not True or actual["nozzle_mm"] != device["nozzle_diameter_mm"] or
                actual["nozzle_mm"] != row["source"]["candidate_nozzle_mm"] or
                actual["filament_type"] != row["source"]["candidate_filament"] or actual["filament_color"] == UNKNOWN):
            raise FactoryError("Confirm actual nozzle and material matching the registered printer and candidate")
        actual["printer_revision"] = device["revision"]
        actual["inspection_reference"] = text(data["evidence"])
        actual["job_request_hash"] = self.queue_job(row, actual["job_id"], actual)
        self.print_release({**row, "actual": actual}, actual["print_release_id"])
        row.update(state="READY_FOR_REVIEW", actual=actual, approval=None)
        row["review_sha256"] = self.review_hash(row)

    @staticmethod
    def review_hash(row):
        return digest({"request": row["request"], "source": row["source"], "actual": row["actual"]})

    def approval_evidence(self, row, live=False, design_locked=False):
        manifest, _, _ = self.current(row)
        req, actual = row["request"], row["actual"]
        lock = self.requests.path(req["design_id"]).with_suffix(".lock")
        with nullcontext() if design_locked else revision_lock(lock):
            versions = self.requests.load(req["design_id"])["versions"]
            design = self.requests.approval(versions, req["version"])
            release = self.print_release(row, actual["print_release_id"], versions)
            if not design or not release["approval_active"]:
                raise FactoryError("Active design and print handoff approvals are required")
            folder = self.releases.location("print", actual["print_release_id"])
            release_event = next(entry["event_id"] for entry in reversed(self.releases.audit(folder)["history"])
                                 if entry["action"] == "APPROVED")
        if self.queue_job(row, actual["job_id"], actual) != actual["job_request_hash"]:
            raise FactoryError("Pinned trial queue request changed")
        from gateway.review.service import ReviewService
        candidate = {"profile_id": req["profile_id"], "sliced_3mf_sha256": row["source"]["gcode_sha256"],
                     "config_sha256": row["source"]["config_sha256"]}
        gui_scope = ReviewService.gui_scope(manifest, req["sku"], candidate)
        try:
            with open_file(self.root, ["var", "review", "studio-gui.json"]) as stream:
                gui = next((entry for entry in reversed(parse_json(stream)["history"]) if entry["scope"] == gui_scope), None)
        except FileNotFoundError:
            gui = None
        if not gui or gui["result"] != "PASSED":
            raise FactoryError("A passing Mac Studio GUI review for the exact candidate is required")
        evidence = {"design_approval": design["event_id"], "print_approval": release_event, "gui_review": gui["event_id"]}
        if live:
            result = self.queue.evaluate(actual["job_id"], persist=False)
            chosen = next((item for item in result["candidates"] if item["printer_id"] == req["printer_id"]), None)
            if (not chosen or not chosen["compatible"] or set(chosen["approvals"]) != set(GATES) or
                    any(gate["state"] != "APPROVED" for gate in chosen["approvals"].values())):
                raise FactoryError("All existing job-specific Queue approval gates must pass")
            evidence["queue_scope"] = chosen["scope"]
            evidence["queue_approvals_sha256"] = digest(chosen["approvals"])
            evidence["material_location"] = [chosen["material"]["ams_id"], chosen["material"]["slot_id"]]
            evidence["material_sha256"] = digest(chosen["material"])
        return evidence

    def active_approval(self, row, live=False, design_locked=False):
        evidence = self.approval_evidence(row, live, design_locked)
        if not row["approval"] or row["approval"]["review_sha256"] != self.review_hash(row) or any(
                row["approval"]["evidence"].get(key) != value for key, value in evidence.items()):
            raise FactoryError("Trial approval is stale")

    def store_photo(self, row, data):
        role, contents = data["role"], data["contents"]
        if role not in PHOTO_ROLES or data.get("confirmed") is not True:
            raise FactoryError("Confirm a physical photo for the selected trial view")
        metadata = image_record(contents)
        manifest, model, _, _ = self.source(row["request"])
        captured = timestamp(data["captured_at"])
        if captured < timestamp(row["output"]["started_at"]):
            raise FactoryError("Photo predates the trial")
        render_hashes = {m["artifacts"]["PNG"]["sha256"] for m in manifest["models"]}
        preview = self.assets.preview(manifest, model)
        if preview:
            render_hashes.add(preview[1]["sha256"])
        if metadata["sha256"] in render_hashes:
            raise FactoryError("Known render cannot be used as a physical photo")
        folder = directory(directory(self.folder / "photos") / row["request"]["trial_id"])
        name = f'{metadata["sha256"]}.{metadata["extension"]}'
        target = folder / name
        if not target.exists():
            with NamedTemporaryFile(dir=folder, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(contents)
                    stream.flush()
                    os.fsync(stream.fileno())
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
        self.cad.check_file(folder, {**metadata, "path": name})
        row["photos"][role] = {**metadata, "path": name, "captured_at": captured.isoformat()}
        return {"role": role, "sha256": metadata["sha256"]}

    def validate_qa(self, row, design_locked=False):
        self.current(row)
        self.active_approval(row, design_locked=design_locked)
        if row["state"] != "QA_PASSED" or not row["output"] or row["output"]["result"] != "SUCCESS":
            raise FactoryError("A completed, successful trial and passing QA are required")
        qa = row["qa"]
        if qa["scope"] != self.qa_scope(row):
            raise FactoryError("Trial inspection or photo evidence changed")
        self.check_photos(row)

    @staticmethod
    def qa_scope(row):
        return digest({key: row[key] for key in ("request", "source", "actual", "output", "policy", "photos")})

    def check_photos(self, row):
        if not set(row["policy"]["required_photos"]) <= set(row["photos"]):
            raise FactoryError("QA policy requires more physical photos")
        for record in row["photos"].values():
            self.cad.check_file(self.folder, {**record, "path": f'photos/{row["request"]["trial_id"]}/{record["path"]}'})

    def current_material(self, row):
        evidence = row["approval"]["evidence"]
        with self.queue.store.transaction() as db:
            installed = materials(db, row["request"]["printer_id"])
        match = next((item for item in installed
                      if [item["ams_id"], item["slot_id"]] == evidence["material_location"]), None)
        if not match or digest(match) != evidence["material_sha256"]:
            raise FactoryError("The trial's verified spool observation changed")

    def apply(self, trial_id, action, data, actor):
        path = self.path(trial_id)
        if action not in STATE_BEFORE:
            raise FactoryError("Unknown trial action")
        with revision_lock(path.with_suffix(".lock")):
            row = self.record(trial_id)
            if row["state"] not in STATE_BEFORE[action]:
                raise FactoryError(f"{action} is unavailable from {row['state']}")
            details = self.transition(row, action, data, actor)
            event(row, "TRIAL_" + action.upper().replace("-", "_"), actor, state=row["state"], **details)
            write_json(path, row)
            return self.view(row)

    def transition(self, row, action, data, actor):
        if action == "prepare":
            self.prepare(row, data)
        elif action == "approve":
            if data.get("review_sha256") != self.review_hash(row):
                raise FactoryError("Trial review hash must be explicitly approved")
            evidence = self.approval_evidence(row, live=True)
            row.update(state="APPROVED_FOR_MANUAL_PRINT", approval={"actor": actor, "at": now(),
                       "evidence": evidence, "review_sha256": self.review_hash(row)})
        elif action == "start":
            self.active_approval(row, live=True)
            if data.get("used_3mf_sha256") != row["source"]["gcode_sha256"]:
                raise FactoryError("Reported 3MF must match the approved candidate SHA-256")
            started = timestamp(data["started_at"])
            if started < timestamp(row["approval"]["at"]):
                raise FactoryError("Reported start precedes manual trial approval")
            row.update(state="PRINTING_REPORTED", output={"started_at": started.isoformat(),
                       "used_3mf_sha256": data["used_3mf_sha256"], "start_evidence": text(data["evidence"])})
        elif action == "finish":
            self.finish(row, data)
        elif action == "photo":
            return self.store_photo(row, data)
        elif action == "qa-policy":
            row.update(state="QA_PENDING", policy=policy(data), qa=None)
        elif action == "inspect":
            return self.inspect(row, data, actor)
        elif action == "correction":
            if data["kind"] not in {"DESIGN_CHANGE_REQUEST", "PROFILE_CHANGE_REQUEST"} or data["cause"] not in FAILURES:
                raise FactoryError("Choose a recognized failure and correction destination")
            target = (row["source"]["cad_manifest_sha256"] if data["kind"] == "DESIGN_CHANGE_REQUEST"
                      else digest(row["source"]["config_sha256"]))
            request = {"id": f'{row["request"]["trial_id"]}-{len(row["corrections"]) + 1}', "kind": data["kind"],
                       "cause": data["cause"], "requested_change": text(data["description"]), "target_sha256": target,
                       "state": "OPEN", "actor": actor, "at": now()}
            row["corrections"].append(request)
            return {"correction_id": request["id"]}
        elif action == "qualify":
            self.validate_qa(row)
            self.current_material(row)
            if data.get("qa_sha256") != digest(row["qa"]):
                raise FactoryError("Explicit approval of the current QA hash required")
            if row["qualification"]:
                raise FactoryError("This exact trial already has a qualification record")
            row["qualification"] = {"state": "PRODUCTION_QUALIFIED", "actor": actor, "at": now(),
                                    "qa_sha256": data["qa_sha256"], "scope": self.qa_scope(row),
                                    "evidence": text(data["evidence"])}
        return {}

    def finish(self, row, data):
        ended = timestamp(data["ended_at"])
        duration = (ended - timestamp(row["output"]["started_at"])).total_seconds()
        if duration <= 0 or data["result"] not in {"SUCCESS", "FAILURE"}:
            raise FactoryError("A positive print duration and explicit result are required")
        failure = data.get("failure") if data["result"] == "FAILURE" else None
        if data["result"] == "FAILURE" and failure not in FAILURES:
            raise FactoryError("Choose a recognized print failure")
        grams = data.get("filament_g")
        grams = quantity(grams, .000001 if data["result"] == "SUCCESS" else 0) if grams is not None else None
        if data["result"] == "SUCCESS" and grams is None:
            raise FactoryError("Record the actual filament usage for a successful print")
        row["output"].update(ended_at=ended.isoformat(), duration_seconds=duration, filament_g=grams,
                             result=data["result"], failure=failure, result_evidence=text(data["evidence"]))
        row["state"] = "PRINT_COMPLETED" if data["result"] == "SUCCESS" else "PRINT_FAILED"

    def inspect(self, row, data, actor):
        self.check_photos(row)
        _, model, _ = self.current(row)
        self.active_approval(row)
        inspected = timestamp(data["inspected_at"])
        observed_times = [row["output"]["ended_at"], *(p["captured_at"] for p in row["photos"].values())]
        if any(inspected < timestamp(value) for value in observed_times):
            raise FactoryError("Inspection predates its print or photo evidence")
        spec = model["specification_mm"]
        result = inspection(data["items"], row["policy"],
                            {"x": spec["width_mm"], "y": spec["depth_mm"], "z": spec["height_mm"],
                             "wall": spec["wall_mm"], "flatness": 0})
        row["qa"] = {"items": result, "inspector": actor, "inspected_at": inspected.isoformat(),
                     "policy": row["policy"], "photo_sha256": {role: photo["sha256"] for role, photo in row["photos"].items()},
                     "scope": self.qa_scope(row)}
        row.setdefault("qa_history", []).append(row["qa"])
        row["state"] = "QA_PASSED" if all(item["result"] == "PASS" for item in result.values()) else "QA_FAILED"
        return {"qa_sha256": digest(row["qa"])}

    def view(self, row):
        approval = "NOT_APPROVED"
        if row["approval"]:
            try:
                self.active_approval(row, live=row["state"] == "APPROVED_FOR_MANUAL_PRINT")
                approval = "ACTIVE"
            except (ValueError, OSError, KeyError):
                approval = "STALE"
        status = "NOT_QUALIFIED"
        if row["qualification"]:
            try:
                self.validate_qa(row)
                self.current_material(row)
                status = ("PRODUCTION_QUALIFIED" if row["qualification"]["qa_sha256"] == digest(row["qa"])
                          and row["qualification"]["scope"] == self.qa_scope(row) else "STALE")
            except (ValueError, OSError, KeyError):
                status = "STALE"
        return {**row, "manual_approval_status": approval, "qualification_status": status,
                "qa_sha256": digest(row["qa"]) if row["qa"] else None}

    def makerworld_evidence(self, trial_id, identity, *, design_locked=False):
        row = self.record(trial_id)
        request = row["request"]
        if ((request["design_id"], request["version"], request["sku"], row["source"]["cad_manifest_sha256"]) !=
                (identity["design_id"], identity["version"], identity["sku"], identity["cad_manifest_sha256"])):
            raise FactoryError("Trial evidence belongs to a different model revision")
        self.validate_qa(row, design_locked)
        return {"trial_id": trial_id, "qa_sha256": digest(row["qa"]), "scope": self.qa_scope(row),
                "photos": {role: item["sha256"] for role, item in row["photos"].items()},
                "purpose": "PRIVATE_QA_REFERENCE"}
