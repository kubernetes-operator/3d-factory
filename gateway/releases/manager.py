"""Local review bundles, scoped approvals and manual publication receipts."""
import hashlib
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from workers.cad.storage import (FactoryError, copy_source, directory, json_bytes, open_file, parse_json,
                                 path_parts, read_json, revision_lock, write_json)

from .assets import Assets, archive_kind, check_project_settings, queue_reference
from .design import Requests, digest, event

PURPOSES = {"print": "PRINT_RELEASE", "makerworld": "PUBLICATION"}
LICENSE_CHOICES = ("Standard Digital File License", "CC0", "CC BY", "CC BY-SA", "CC BY-NC",
                   "CC BY-NC-SA", "CC BY-ND", "CC BY-NC-ND")
PUBLIC_FIELDS = ("title", "description_ko", "description_en", "category", "tags", "assembly", "printing",
                 "license", "origin", "attribution", "public_files")
PROFILE_FIELDS = ("profile_id", "profile_version", "printer_model", "slicer_version", "nozzle_diameter",
                  "filament_type", "estimated_print_seconds", "estimated_filament_g", "verified", "approved",
                  "physical_print_verified", "sliced_3mf_sha256", "render_reference")
PRESET_FIELDS = ("nozzle_material", "filament_profile", "process_profile", "config_sha256")
MODEL_URL = re.compile(r"https://makerworld\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?models/[1-9][0-9]*(?:-[a-zA-Z0-9_-]+)?")
CHECKLIST = {
    "print": [
        "Compare SHA-256 with manifest.json before opening files.",
        "On Mac, open the verified Studio project or import the STL as millimeters and save a new project.",
        "Select the exact printer, nozzle, build plate and loaded filament. Review orientation, supports and clearances.",
        "Re-slice in Bambu Studio and inspect all layers. Treat candidate G-code 3MF as reference only.",
        "Confirm bed readiness and obtain the separate job-specific production approvals before printing.",
    ],
    "makerworld": [
        "Compare SHA-256 and upload only files listed in public_files.",
        "Confirm ownership, remix permissions, attribution, license and visibility in the upload form.",
        "Label renders as previews. Use a genuine photo from a successful physical print with the submitted profile.",
        "Verify supported printer, nozzle, filament and Studio project against the current upload guidelines.",
        "After publication approval, sign in to MakerWorld in your browser and use its model upload form.",
        "Review the public page and record its model URL locally.",
    ],
}


def text(value):
    return isinstance(value, str) and bool(value.strip())


class ReleaseManager:
    def __init__(self, root, requests=None, assets=None):
        self.root = root.resolve(strict=True)
        self.requests = requests or Requests(self.root)
        self.assets = assets or Assets(self.root)
        self.cad = self.requests.cad
        self.home = directory(self.cad.runtime.parent / "releases")

    def location(self, kind, release_id):
        if kind not in PURPOSES or not re.fullmatch(r"[a-f0-9]{64}", release_id):
            raise FactoryError("Invalid release type or ID")
        return directory(self.home / kind) / release_id

    def create(self, kind, design_id, version, sku, settings, actor):
        if kind not in PURPOSES or not isinstance(settings, dict):
            raise FactoryError("Expected release type and JSON settings object")
        parent = directory(self.home / kind)
        with revision_lock(self.requests.path(design_id).with_suffix(".lock")):
            versions = self.requests.load(design_id)["versions"]
            request = self.requests.revision(versions, version)
            self.requests.scope(request)
            manifest = self.requests.manifest(request)
            model = next((item for item in manifest["models"] if item["sku"] == sku), None)
            if model is None:
                raise FactoryError("SKU is absent from the verified CAD manifest")
            with TemporaryDirectory(dir=parent, prefix=".draft-") as temp:
                package = directory(Path(temp) / "package")
                material = request["specification"].get("metadata", {}).get("material")
                data = self.collect(package, kind, manifest, model, settings, material)
                release_id = digest(data)
                final = self.location(kind, release_id)
                with revision_lock(parent / f"{release_id}.lock"):
                    if final.exists() or final.is_symlink():
                        return self.view(final, data, versions)
                    record = {"history": []}
                    event(record, "CREATED", actor, purpose=PURPOSES[kind], scope=data["identity"],
                          manifest_sha256=release_id)
                    write_json(package / "manifest.json", data)
                    write_json(package / "audit.json", record)
                    package.rename(final)
                return self.view(final, data, versions)

    def collect(self, package, kind, manifest, model, settings, material):
        design_id, version, sku = manifest["design_id"], manifest["version"], model["sku"]
        cad_folder = self.cad.folder(design_id, version)
        identity = {"design_id": design_id, "version": version, "sku": sku, "cad_manifest_sha256": digest(manifest)}
        files = {}

        def copy(name, path, role, expected=None):
            parts = path.relative_to(self.root).parts
            details = copy_source(self.root, parts, package / name)
            if expected and any(details[key] != expected[key] for key in ("sha256", "bytes")):
                raise FactoryError(f"Source changed after verification: {name}")
            files[name] = {**details, "role": role, "source": "/".join(parts)}
            return details["sha256"]

        copy("model.stl", cad_folder / model["artifacts"]["STL"]["path"], "VERIFIED_STL", model["artifacts"]["STL"])
        listing = {key: settings.get(key) for key in PUBLIC_FIELDS} if kind == "makerworld" else None
        selected_files = listing["public_files"] if listing else None
        if kind == "print" or (isinstance(selected_files, list) and "model.step" in selected_files):
            copy("model.step", cad_folder / model["artifacts"]["STEP"]["path"], "ORIGINAL_STEP", model["artifacts"]["STEP"])

        preview = self.assets.preview(manifest, model)
        png = model["artifacts"]["PNG"]
        path, expected = preview or (cad_folder / png["path"], png)
        copy("preview.png", path, "GPU_RENDER" if preview else "CAD_RENDER", expected)
        if kind == "print":
            blend = model["artifacts"]["BLEND"]
            copy("model.blend", cad_folder / blend["path"], "BLENDER_SCENE", blend)

        profiles = []
        for path, row, profile in self.assets.slices(manifest, model):
            info = self.profile_metadata(row, profile)
            profiles.append(info)
            if kind == "print":
                copy(f'{row["profile_id"]}.gcode.3mf', path, "SLICED_GCODE_3MF", row["artifacts"][path.name])

        project = {"state": "BLOCKED", "reason": "HASH_BOUND_STUDIO_COMPATIBILITY_EVIDENCE_REQUIRED"}
        project_input = settings.get("project")
        if project_input:
            supplied = self.input_path(project_input["file"])
            project_hash = copy("project.3mf", supplied, "BAMBU_STUDIO_PROJECT_3MF")
            if archive_kind(package / "project.3mf") != "BAMBU_STUDIO_PROJECT_3MF":
                raise FactoryError("Sliced G-code archive cannot be supplied as a Studio project")
            if (project_input.get("sha256") != project_hash or
                    project_input.get("stl_sha256") != files["model.stl"]["sha256"] or
                    any(not text(project_input.get(key)) for key in
                        ("checked_by", "studio_version", "evidence", "printer_model", "filament_type")) or
                    type(project_input.get("nozzle_diameter")) not in (int, float) or
                    not 0 < project_input["nozzle_diameter"] <= 2):
                raise FactoryError("Studio compatibility attestation must bind the exact project, STL and configuration")
            project = {"state": "COMPATIBILITY_ATTESTED", **{key: project_input[key] for key in
                       ("sha256", "stl_sha256", "checked_by", "studio_version", "evidence", "printer_model",
                        "filament_type", "nozzle_diameter")}}
            check_project_settings(package / "project.3mf", project)

        physical = None
        if kind == "makerworld":
            photo = settings.get("physical_print")
            if photo:
                supplied = self.input_path(photo["photo"])
                suffix = supplied.suffix.lower()
                if suffix not in {".png", ".jpg", ".jpeg"}:
                    raise FactoryError("Expected a PNG or JPEG physical print photo")
                name = f"physical-print{suffix}"
                photo_hash = copy(name, supplied, "PHYSICAL_PRINT_PHOTO")
                with (package / name).open("rb") as stream:
                    signature = stream.read(8)
                expected = b"\x89PNG\r\n\x1a\n" if suffix == ".png" else b"\xff\xd8\xff"
                if not signature.startswith(expected) or photo_hash in {png["sha256"], files["preview.png"]["sha256"]}:
                    raise FactoryError("Physical photo is invalid or matches a known render")
                if (project["state"] != "COMPATIBILITY_ATTESTED" or photo.get("photo_sha256") != photo_hash or
                        photo.get("project_sha256") != project["sha256"] or
                        any(not text(photo.get(key)) for key in ("verified_by", "evidence"))):
                    raise FactoryError("Physical print attestation must bind the actual photo and compatible project")
                physical = {"state": "USER_ATTESTED", "file": name, **{key: photo[key] for key in
                            ("photo_sha256", "project_sha256", "verified_by", "evidence")}}
        job, printer = queue_reference(self.root, manifest, model, settings.get("job_id"), settings.get("target_printer"))
        if job and job["slices"] != {p["profile_id"]: p["sliced_3mf_sha256"] for p in profiles}:
            raise FactoryError("Existing queue job references a different set of slices")
        selected = settings.get("profile_id")
        chosen = next((row for row in profiles if row["profile_id"] == selected), None)
        if material and ((chosen and chosen["filament_type"].upper() != material.upper()) or
                         (project_input and project["filament_type"].upper() != material.upper())):
            raise FactoryError("Selected profile or Studio project differs from the specified design material")
        if chosen and printer and chosen["printer_model"] != printer["printer_model"]:
            raise FactoryError("Selected candidate does not match the target printer")
        if chosen and job and (job["request"]["requested_nozzle"], job["request"]["requested_filament"]) != (
                chosen["nozzle_diameter"], chosen["filament_type"]):
            raise FactoryError("Selected candidate does not match the queue nozzle and material")
        if project_input and chosen and (
                project["printer_model"], project["nozzle_diameter"], project["filament_type"]
        ) != (chosen["printer_model"], chosen["nozzle_diameter"], chosen["filament_type"]):
            raise FactoryError("Studio project differs from the selected candidate configuration")
        if kind == "print":
            summary = "print-profile-summary.json"
            write_json(package / summary, {
                "identity": identity, "status": "CANDIDATES_NOT_APPROVED",
                "model_dimensions_mm": model["validation"]["stl_dimensions_mm"],
                "actual_installed_nozzle": "UNKNOWN", "actual_loaded_filament": "UNKNOWN",
                "selected_profile": selected, "profiles": profiles, "editable_studio_project": project["state"],
                "preprint_checklist": CHECKLIST["print"],
            })
            files[summary] = {**self.cad.file_record(package, summary), "role": "PRINT_PROFILE_SUMMARY"}
        trial_evidence = {}
        if kind == "makerworld" and settings.get("trial_id"):
            from gateway.trials.manager import TrialManager
            trial_evidence["trial_evidence"] = TrialManager(
                self.root, self.requests, self.assets, self
            ).makerworld_evidence(settings["trial_id"], identity, design_locked=True)
        return {"schema_version": 1, "kind": kind, "identity": identity, "files": files,
                **trial_evidence,
                "model_specification_mm": model["specification_mm"],
                **({"model_parameters": model["parameters"]} if "parameters" in model else {}),
                "geometry_validation": model["validation"], "project_3mf": project, "slicing_profiles": profiles,
                "selected_profile": selected, "job": job,
                "printer": {key: value for key, value in printer.items() if key != "observation"} if printer else None,
                "listing": listing,
                "physical_print": physical, "manual_studio_import": CHECKLIST["print"][1],
                "checklist": CHECKLIST[kind], "upload_api": "UNSUPPORTED" if listing is not None else None}

    def input_path(self, name):
        return self.cad.inbox.joinpath(*path_parts(name))

    @staticmethod
    def profile_metadata(row, profile):
        return {**{key: row[key] for key in PROFILE_FIELDS}, **{key: profile[key] for key in PRESET_FIELDS}}

    @staticmethod
    def audit(folder):
        with open_file(folder, ["audit.json"]) as source:
            return parse_json(source)

    def check(self, folder, data):
        if folder.is_symlink():
            raise FactoryError("Unsafe release directory")
        with open_file(folder, ["manifest.json"]) as source:
            if parse_json(source) != data:
                raise FactoryError("Stored release manifest differs from reviewed manifest")
        if folder.name != digest(data):
            raise FactoryError("Release manifest hash mismatch")
        for name, item in data["files"].items():
            self.cad.check_file(folder, {**item, "path": name})
            if item["role"] != "PRINT_PROFILE_SUMMARY":
                self.cad.check_file(self.root, {**item, "path": item["source"]})

    def publication_held(self):
        path = self.root / "config" / "operator-print-report.json"
        return path.is_file() and read_json(path).get("publication") == "ON_HOLD"

    def blockers(self, data):
        if data["kind"] == "print":
            return [] if any(data["selected_profile"] == item["profile_id"] for item in data["slicing_profiles"]) else [
                "SELECT_VERIFIED_CANDIDATE_PROFILE"]
        info = data["listing"]
        blockers = ["PUBLICATION_ON_HOLD"] if self.publication_held() else []
        blockers += [key for key in ("title", "description_ko", "description_en", "category", "assembly",
                                     "printing", "attribution") if not text(info[key])]
        if not isinstance(info["tags"], list) or not info["tags"] or not all(map(text, info["tags"])):
            blockers.append("tags")
        if info["license"] not in LICENSE_CHOICES:
            blockers.append("license")
        if info["origin"] not in ("ORIGINAL", "REMIX"):
            blockers.append("origin")
        if data["project_3mf"]["state"] != "COMPATIBILITY_ATTESTED":
            blockers.append("COMPATIBLE_PROJECT_3MF")
        photo = data["physical_print"]
        if photo is None:
            blockers.append("PHYSICAL_PRINT_VERIFICATION_AND_PHOTO")
        required = {"model.stl", "project.3mf", photo["file"] if photo else "physical-print.jpg"}
        allowed = required | {"model.step", "preview.png"}
        selected = info["public_files"]
        if (not isinstance(selected, list) or not all(map(text, selected)) or len(selected) != len(set(selected)) or
                not required <= set(selected) <= allowed.intersection(data["files"])):
            blockers.append("EXPLICIT_PUBLIC_FILES")
        return blockers

    def view(self, folder, data, versions):
        self.check(folder, data)
        identity = data["identity"]
        if data.get("trial_evidence"):
            from gateway.trials.manager import TrialManager
            evidence = TrialManager(self.root, self.requests, self.assets, self).makerworld_evidence(
                data["trial_evidence"]["trial_id"], identity, design_locked=True)
            if evidence != data["trial_evidence"]:
                raise FactoryError("Private trial evidence changed")
        request = self.requests.revision(versions, identity["version"])
        current = self.requests.scope(request)
        if current["manifest_sha256"] != identity["cad_manifest_sha256"]:
            raise FactoryError("Release refers to an obsolete CAD manifest")
        manifest = self.requests.manifest(request)
        model = next(item for item in manifest["models"] if item["sku"] == identity["sku"])
        profiles = [self.profile_metadata(row, profile) for _, row, profile in self.assets.slices(manifest, model)]
        if profiles != data["slicing_profiles"]:
            raise FactoryError("Slicing or preset evidence changed. Create a new release draft.")
        link, device = queue_reference(self.root, manifest, identity,
                                       data["job"]["job_id"] if data["job"] else None,
                                       data["printer"]["printer_id"] if data["printer"] else None)
        if link != data["job"] or (device and device["registry_revision"] != data["printer"]["registry_revision"]):
            raise FactoryError("Queue or printer binding changed")
        approval = self.requests.approval(versions, identity["version"])
        purpose = PURPOSES[data["kind"]]
        blockers = self.blockers(data)
        scope = {**identity, "purpose": purpose, "release_manifest_sha256": folder.name,
                 "design_approval_event": approval["event_id"] if approval else None}
        history = self.audit(folder)["history"]
        if any(item["action"] == "SUPERSEDED" for item in history):
            blockers.append("SUPERSEDED_RELEASE")
        active = next((item for item in reversed(history) if item["action"] in {"APPROVED", "REVOKED"}), None)
        approved = active and active["action"] == "APPROVED" and active["scope"] == scope and approval and not blockers
        publication = next((item for item in history if item["action"] == "PUBLISHED"), None)
        return {"release_id": folder.name, "manifest": data, "scope": scope, "review_sha256": digest(scope),
                "state": "PUBLISHED" if publication else f"{purpose}_{'APPROVED' if approved else 'REVIEW'}",
                "readiness": "READY" if approval and not blockers else "BLOCKED",
                "blockers": blockers + ([] if approval else ["DESIGN_APPROVAL"]),
                "approval_active": bool(approved), "publication": publication, "printer_observation": device}

    def operate(self, kind, release_id, action, actor=None, reviewed=None, url=None):
        if (kind == "makerworld" and action in {"approve", "package", "handoff", "record-publication"}
                and self.publication_held()):
            raise FactoryError("MakerWorld 게시가 보류 중입니다.")
        folder = self.location(kind, release_id)
        if folder.is_symlink():
            raise FactoryError("Unsafe release directory")
        with open_file(folder, ["manifest.json"]) as stream:
            data = parse_json(stream)
        if data["kind"] != kind or digest(data) != release_id:
            raise FactoryError("Release ID, type or manifest mismatch")
        design_path = self.requests.path(data["identity"]["design_id"])
        with revision_lock(design_path.with_suffix(".lock")), revision_lock(folder.with_suffix(".lock")):
            audit_path = folder / "audit.json"
            record = self.audit(folder)
            if action == "history":
                return {"release_id": release_id, **record}
            versions = self.requests.load(data["identity"]["design_id"])["versions"]
            if action == "supersede":
                if kind != "makerworld" or url == release_id:
                    raise FactoryError("Expected a different MakerWorld draft")
                existing = next((entry for entry in record["history"] if entry["action"] == "SUPERSEDED"), None)
                if existing:
                    if existing["replacement_release_id"] != url:
                        raise FactoryError("Release already has a replacement")
                    return {"release_id": release_id, "approval_active": False}
                if any(entry["action"] == "PUBLISHED" for entry in record["history"]):
                    raise FactoryError("Published releases cannot be replaced in place")
                self.view(folder, data, versions)
                replacement = self.location(kind, url or "")
                with open_file(replacement, ["manifest.json"]) as stream:
                    successor = parse_json(stream)
                if successor["identity"] != data["identity"] or successor["kind"] != kind:
                    raise FactoryError("Replacement release has a different identity")
                self.check(replacement, successor)
                if any(entry["action"] == "SUPERSEDED" for entry in self.audit(replacement)["history"]):
                    raise FactoryError("Replacement release is already superseded")
                event(record, "SUPERSEDED", actor, scope=data["identity"], replacement_release_id=url)
                write_json(audit_path, record)
                return {"release_id": release_id, "approval_active": False}
            if action == "revoke":
                last = next((item for item in reversed(record["history"]) if item["action"] in
                             {"APPROVED", "REVOKED"}), None)
                if not last or last["action"] != "APPROVED":
                    raise FactoryError("No release approval to revoke")
                event(record, "REVOKED", actor, scope=last["scope"], approval_event=last["event_id"])
                write_json(audit_path, record)
                return {"release_id": release_id, "approval_active": False}
            view = self.view(folder, data, versions)
            if action in {"validate", "preview", "status"}:
                return view
            if action == "approve":
                if view["readiness"] != "READY" or reviewed != view["review_sha256"]:
                    raise FactoryError("Ready release and current review SHA-256 required")
                if not view["approval_active"]:
                    event(record, "APPROVED", actor, scope=view["scope"])
                    write_json(audit_path, record)
                return self.view(folder, data, versions)
            if not view["approval_active"]:
                raise FactoryError("Matching release approval required")
            if action in {"package", "handoff"}:
                result = self._package(folder, data)
                return {**result, "state": view["state"], "handoff": "MANUAL_BROWSER_UPLOAD" if kind == "makerworld"
                        else "MAC_BAMBU_STUDIO", "checklist": data["checklist"]}
            if action != "record-publication" or kind != "makerworld" or not MODEL_URL.fullmatch(url or ""):
                raise FactoryError("Expected a public HTTPS MakerWorld model URL")
            if view["publication"]:
                if view["publication"]["url"] != url:
                    raise FactoryError("Conflicting publication URL already recorded")
                return view
            event(record, "PUBLISHED", actor, scope=view["scope"], url=url, method="USER_REPORTED_MANUAL_UPLOAD")
            write_json(audit_path, record)
            return self.view(folder, data, versions)

    def _package(self, folder, data):
        names = sorted(data["listing"]["public_files"] if data["listing"] else data["files"])
        manifest = {**data, "files": {name: {key: value for key, value in data["files"][name].items()
                                              if key != "source"} for name in names},
                    "release_manifest_sha256": folder.name}
        if data["listing"]:
            manifest.update(job=None, printer=None)
            manifest.pop("trial_evidence", None)
            manifest["slicing_profiles"] = [{key: value for key, value in row.items() if key != "render_reference"}
                                            for row in data["slicing_profiles"]]
        target = folder / "handoff.zip"
        if not target.exists():
            with TemporaryDirectory(dir=folder) as temp:
                staged = Path(temp) / target.name
                with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
                    archive.writestr("manifest.json", json_bytes(manifest))
                    for name in names:
                        with open_file(folder, path_parts(name)) as stream, archive.open(name, "w") as output:
                            while chunk := stream.read(1024 * 1024):
                                output.write(chunk)
                self.check_archive(staged, manifest, names)
                os.replace(staged, target)
        self.check_archive(target, manifest, names)
        return {**self.cad.file_record(folder, target.name), "path": str(target.relative_to(self.root))}

    @staticmethod
    def check_archive(path, manifest, names):
        with open_file(path.parent, [path.name]) as source, ZipFile(source) as archive:
            if sorted(archive.namelist()) != sorted(["manifest.json", *names]) or archive.read("manifest.json") != json_bytes(manifest):
                raise FactoryError("Handoff archive differs from approved manifest")
            for name in names:
                with archive.open(name) as member:
                    if hashlib.file_digest(member, "sha256").hexdigest() != manifest["files"][name]["sha256"]:
                        raise FactoryError("Handoff member SHA-256 mismatch")
