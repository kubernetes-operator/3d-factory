"""Offline candidate slicing and immutable provenance linked to the CAD registry."""
import csv
import hashlib
from io import StringIO
import os
from pathlib import Path
import re
import shutil
import uuid
from zipfile import BadZipFile

from workers.cad.design import DesignFactory, ROOT, now
from workers.cad.storage import (
    FactoryError, directory, json_bytes, open_file, parse_json, path_parts, read_json,
    revision_lock, sha256, write_json,
)
from workers.render.worker import RenderWorker

from .engine import OUTPUT, Studio
from .profiles import KINDS, ProfileManager

STATUS = "STRUCTURE_VERIFIED_CANDIDATE"
RESULT_FILES = (OUTPUT, "slicing.log")
PRODUCTION_FIELDS = (
    "product_id", "design_version", "sku", "printer_model", "profile_id", "profile_version",
    "nozzle_diameter", "filament_type", "estimated_print_seconds", "estimated_filament_g",
    "source_stl_sha256", "sliced_3mf_sha256", "slicer_version", "slicing_status", "physical_print_verified",
)


class SlicingWorker:
    def __init__(self, root=ROOT, studio=None):
        self.designs = DesignFactory(root)
        var = self.designs.runtime.parent
        self.runtime = directory(var / "slicing")
        self.production = directory(var / "production")
        self.profiles = ProfileManager(var / "profiles")
        self.studio = studio if studio is not None else Studio()

    def preflight(self):
        attempts = directory(self.runtime / "preflight")
        work = directory(attempts / uuid.uuid4().hex)
        try:
            profiles = [self.profiles.load(key)[0] for key in self.profiles.select()]
            tools = self.studio.preflight(work)
        except (OSError, ValueError, KeyError) as exc:
            write_json(work / "result.json", {"state": "FAILED", "error": str(exc)})
            raise
        result = {"state": "AVAILABLE", **tools, "profiles": [item["profile_id"] for item in profiles]}
        write_json(work / "result.json", result)
        return result

    def plan(self, product, version, sku, profile_id, printer):
        folder = self.designs.folder(product, version)
        receipt = self.designs.receipt(product, version)
        self.designs.check_sources(folder, receipt)
        manifest = self.designs.manifest(folder, receipt)
        profiles = self.profiles.select(profile_id, printer)
        models = [model for model in manifest["models"] if sku is None or model["sku"] == sku]
        if not models:
            raise FactoryError(f"SKU not registered in artifact manifest: {sku}")
        manifest_digest = hashlib.sha256(json_bytes(manifest)).hexdigest()
        for model in models:
            source = {
                "product_id": product, "design_version": version, "sku": model["sku"],
                "model_version": model["model_version"], "submission_sha256": manifest["submission_sha256"],
                "artifact_manifest_sha256": manifest_digest,
                "source_stl": model["artifacts"]["STL"],
                "source_stl_sha256": model["artifacts"]["STL"]["sha256"],
            }
            for selected in profiles:
                yield folder, manifest, model, source, selected

    def job_directory(self, source, profile, create):
        result = self.runtime
        for part in (source["product_id"], str(source["design_version"]), source["sku"],
                     profile["profile_id"], str(profile["profile_version"])):
            result /= part
            if create:
                directory(result)
            elif result.is_symlink():
                raise FactoryError(f"Unsafe slicing workspace: {result}")
        return result

    def walk(self, product, version, sku=None, profile_id=None, printer=None, action="status", timeout=300):
        rows = []
        approval = None
        for folder, manifest, model, source, key in self.plan(product, version, sku, profile_id, printer):
            approval = manifest["approval_status"]
            criteria = self.profiles.definition(key)
            job = self.job_directory(source, criteria, create=action == "submit")
            if action == "submit":
                profile, configs = self.profiles.load(key)
                render = self.render_reference(manifest, model)
                row = self.submit(folder, job, source, profile, configs, render, timeout)
            elif action == "verify":
                profile, _ = self.profiles.load(key)
                row = self.verify(job, source, profile)
            else:
                row = self.status(job, source, criteria)
            rows.append(row)
        return {"design_approval_status": approval, "slices": rows}

    def render_reference(self, manifest, model):
        # Read only the optional sidecar that covers this exact registered BLEND.
        product, version, sku = manifest["design_id"], manifest["version"], model["sku"]
        root = self.runtime.parent / "render"
        if not (root / product / str(version) / sku / "result.json").is_file():
            return None
        renderer = RenderWorker(self.runtime.parent.parent)
        source = renderer.identity(manifest, model)
        folder = renderer.model_directory(source)
        verified = renderer.verify(folder, source)
        return {
            "run_id": verified["run_id"],
            "result": (folder / "result.json").relative_to(self.runtime.parent.parent).as_posix(),
            "result_sha256": sha256(folder / "result.json"),
            "preview_sha256": verified["artifacts"]["preview.png"]["sha256"],
        }

    def submit(self, folder, job, source, profile, configs, render, timeout):
        with revision_lock(job / ".lock"):
            final = job / "completed"
            if final.exists() or final.is_symlink():
                return {**self.verify(job, source, profile), "execution": "REUSED"}
            run = directory(job / "runs") / uuid.uuid4().hex
            run.mkdir(mode=0o700)
            state = {"state": "RUNNING", "run_id": run.name, "started_at": now()}
            write_json(run / "state.json", state)
            write_json(job / "latest.json", {"run_id": run.name})
            work = directory(run / "work")
            draft = directory(run / "publication")
            log, artifact = draft / "slicing.log", draft / OUTPUT
            try:
                stl = work / f'{source["sku"]}.stl'
                self.snapshot(folder, source["source_stl"]["path"], source["source_stl_sha256"], stl)
                for kind in KINDS:
                    name = f"{kind}.json"
                    self.snapshot(configs, name, profile["config_sha256"][kind], work / name)
                # Landlock allows the engine to write only in its own execution directory.
                engine_output, engine_log = work / OUTPUT, work / "slicing.log"
                appimage = self.studio.slice(work, stl, engine_output, engine_log, timeout)
                estimates = self.studio.inspect_result(engine_output, engine_log, profile)
                engine_output.rename(artifact)
                engine_log.rename(log)
                result = {
                    "schema_version": 1, **source,
                    **{key: profile[key] for key in ("printer_model", "profile_id", "profile_version",
                        "nozzle_diameter", "filament_type", "verified", "approved", "config_sha256")},
                    **estimates, "appimage_sha256": appimage, "sliced_3mf_sha256": sha256(artifact),
                    "slicing_status": STATUS, "physical_print_verified": "NO", "render_reference": render,
                    "run_id": run.name, "started_at": state["started_at"], "finished_at": now(),
                    "artifacts": {path.name: self.designs.file_record(draft, path.name) for path in (artifact, log)},
                }
                write_json(draft / "result.json", result)
                write_json(run / "state.json", {
                    **state, "state": "VERIFIED", "finished_at": result["finished_at"],
                })
                draft.rename(final)
            except (OSError, ValueError, KeyError, BadZipFile, KeyboardInterrupt) as exc:
                write_json(run / "state.json", {
                    **state, "state": "FAILED", "error": str(exc) or type(exc).__name__, "finished_at": now(),
                })
                raise FactoryError(f'{source["sku"]} / {profile["profile_id"]}: {exc}. See {run}') from exc
            return {**result, "execution": "GENERATED"}

    def snapshot(self, root, relative, digest, target):
        with open_file(root, path_parts(relative)) as stream, target.open("xb") as output:
            while chunk := stream.read(1024 * 1024):
                output.write(chunk)
        if sha256(target) != digest:
            raise FactoryError(f"Input changed during snapshot: {relative}")

    def status(self, job, source, profile):
        final = job / "completed"
        if final.exists() or final.is_symlink():
            # Any completed row shown or compared has passed integrity verification.
            saved, _ = self.profiles.load(profile["profile_id"])
            return self.verify(job, source, saved)
        latest = job / "latest.json"
        status = {"state": "NOT_SUBMITTED"}
        if latest.is_file():
            run_id = read_json(latest)["run_id"]
            try:
                valid_id = uuid.UUID(hex=run_id).hex == run_id
            except ValueError:
                valid_id = False
            if not valid_id:
                raise FactoryError("Invalid slicing run ID")
            status = read_json(job / "runs" / run_id / "state.json")
            if status["state"] in {"RUNNING", "VERIFIED"}:
                # Publishing is the commit point; a still-running process is not a verified output.
                status["state"] = "RUNNING_OR_INTERRUPTED"
        return {
            **source, **{key: profile[key] for key in ("printer_model", "profile_id", "profile_version",
                "nozzle_diameter", "filament_type", "approved", "verified")},
            "slicing_status": status["state"], "physical_print_verified": "NO", "attempt": status,
        }

    def verify(self, job, source, profile):
        final = job / "completed"
        with open_file(final, ["result.json"]) as stream:
            result = parse_json(stream)
        if (
            not isinstance(result, dict) or result.get("schema_version") != 1 or result.get("slicing_status") != STATUS
            or result.get("physical_print_verified") != "NO"
            or result.get("approved") is not False or result.get("verified") is not False
            or any(result.get(k) != v for k, v in source.items())
            or any(result.get(k) != profile[k] for k in (
                "profile_id", "profile_version", "config_sha256", "printer_model", "nozzle_diameter", "filament_type",
            ))
            or set(result.get("artifacts", {})) != set(RESULT_FILES)
        ):
            raise FactoryError("Slicing result identity, status, or candidate profile mismatch")
        for name, item in result["artifacts"].items():
            if item != self.designs.file_record(final, name):
                raise FactoryError(f"Slicing result SHA-256 or size mismatch: {name}")
        if result["sliced_3mf_sha256"] != result["artifacts"][OUTPUT]["sha256"]:
            raise FactoryError("3MF digest differs from the recorded artifact")
        render = result.get("render_reference")
        if render is not None:
            root = self.runtime.parent.parent
            expected = f'var/render/{source["product_id"]}/{source["design_version"]}/{source["sku"]}/result.json'
            if render["result"] != expected or self.designs.file_record(root, expected)["sha256"] != render["result_sha256"]:
                raise FactoryError("Linked GPU result SHA-256 or path mismatch")
        estimates = self.studio.inspect_result(final / OUTPUT, final / "slicing.log", profile)
        if any(result.get(key) != value for key, value in estimates.items()):
            raise FactoryError("Saved production metrics differ from the official CLI report")
        return result

    def cleanup(self, product, version, sku, profile_id, apply=False):
        """Remove only extracted AppImage payloads for one verified published run."""
        if not sku or not profile_id:
            raise FactoryError("Cleanup requires one SKU and one profile")
        _, _, _, source, key = next(self.plan(product, version, sku, profile_id, None))
        profile, _ = self.profiles.load(key)
        job = self.job_directory(source, profile, create=False)
        if not job.is_dir():
            raise FactoryError("No slicing job exists for cleanup")
        with revision_lock(job / ".lock"):
            if not (job / "completed").is_dir():
                raise FactoryError("Cleanup requires a verified published result")
            result = self.verify(job, source, profile)
            run_id = result["run_id"]
            if not isinstance(run_id, str) or not re.fullmatch("[0-9a-f]{32}", run_id):
                raise FactoryError("Invalid completed slicing run ID")
            with open_file(job, ["runs", run_id, "state.json"]) as stream:
                execution = parse_json(stream)
            if execution.get("state") != "VERIFIED" or execution.get("run_id") != run_id:
                raise FactoryError("Cleanup requires a verified completed execution")
            count = self.cleanup_extracted(job, run_id, apply)
        return {"state": "APPLIED" if apply else "PREVIEW", "run_id": run_id,
                "sku": sku, "profile_id": key, "appimage_extractions": count}

    @staticmethod
    def cleanup_extracted(job, run_id, apply):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(job, flags)
        try:
            for component in ("runs", run_id, "work", "tmp"):
                try:
                    child = os.open(component, flags, dir_fd=fd)
                except FileNotFoundError:
                    return 0
                os.close(fd)
                fd = child
            if apply and not shutil.rmtree.avoids_symlink_attacks:
                raise FactoryError("Safe tree cleanup is unavailable")
            with os.scandir(fd) as entries:
                names = [entry.name for entry in entries if entry.is_dir(follow_symlinks=False)
                         and re.fullmatch(r"appimage_extracted_[0-9a-f]{32}", entry.name)]
            if apply:
                for name in names:
                    shutil.rmtree(name, dir_fd=fd)
            return len(names)
        finally:
            os.close(fd)

    def compare(self, product, version, sku=None):
        result = self.walk(product, version, sku, action="status")
        rows = [{key: item.get(key) for key in PRODUCTION_FIELDS} for item in result["slices"]]
        # Report directory is for a design version; a comparison filter gets its own filenames.
        folder = directory(directory(self.production / product) / str(version))
        prefix = f"printer-comparison-{sku}" if sku is not None else "printer-comparison"
        with revision_lock(folder / ".compare.lock"):
            payload = {
                "schema_version": 1, "status": "CANDIDATES_NOT_APPROVED",
                "design_approval_status": result["design_approval_status"], "records": rows,
            }
            path = folder / f"{prefix}.json"
            csv_path = folder / f"{prefix}.csv"
            buffer = StringIO()
            writer = csv.DictWriter(buffer, fieldnames=PRODUCTION_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
            temp = folder / f".{uuid.uuid4().hex}.csv"
            try:
                temp.write_text(buffer.getvalue(), encoding="utf-8")
                temp.replace(csv_path)
            finally:
                temp.unlink(missing_ok=True)
            write_json(path, payload)
        return {**payload, "json": str(path), "csv": str(csv_path)}
