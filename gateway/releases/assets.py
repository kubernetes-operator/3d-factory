"""Verified inputs for local release drafts."""
from contextlib import closing
import json
import re
import sqlite3
import time
from xml.etree import ElementTree
from zipfile import ZipFile

from workers.cad.storage import FactoryError, parse_json, path_parts
from workers.render.worker import RenderWorker
from workers.slicing.profiles import numeric, values
from workers.slicing.worker import OUTPUT, SlicingWorker

from gateway.monitor.worker import observation
from gateway.registry import printer

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PACKAGE_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}Types"
PACKAGE_RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationships"


def archive_kind(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or sum(entry.file_size for entry in archive.infolist()) > 512 * 1024**2:
            raise FactoryError("Invalid or oversized 3MF archive")
        for name in names:
            path_parts(name.rstrip("/"))
        if archive.testzip() or not {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= set(names):
            raise FactoryError("Invalid 3MF container")
        documents = {}
        for name, tag in (("[Content_Types].xml", PACKAGE_TYPES), ("_rels/.rels", PACKAGE_RELS),
                          ("3D/3dmodel.model", CORE + "model")):
            if archive.getinfo(name).file_size > 64 * 1024**2:
                raise FactoryError("Oversized 3MF XML")
            data = archive.read(name)
            if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data, re.I):
                raise FactoryError("3MF XML declarations are unsupported")
            try:
                root = ElementTree.fromstring(data)
            except ElementTree.ParseError as exc:
                raise FactoryError("Invalid 3MF XML") from exc
            if root.tag != tag:
                raise FactoryError(f"Unexpected 3MF XML root in {name}")
            documents[name] = root
        if any(re.search(r"\.g(?:code|co)(?:\.|$)", name, re.I) for name in names):
            return "SLICED_GCODE_3MF"
        model = documents["3D/3dmodel.model"]
        objects = {obj.get("id") for obj in model.findall(f"{CORE}resources/{CORE}object")
                   if obj.get("id") and (obj.find(CORE + "mesh") is not None or
                                         obj.find(CORE + "components") is not None)}
        items = model.findall(f"{CORE}build/{CORE}item")
        if (not items or any(item.get("objectid") not in objects for item in items) or
                "Metadata/project_settings.config" not in names):
            raise FactoryError("Missing Bambu Studio project model or settings")
        return "BAMBU_STUDIO_PROJECT_3MF"


def check_project_settings(path, project):
    with ZipFile(path) as archive:
        if archive.getinfo("Metadata/project_settings.config").file_size > 4 * 1024**2:
            raise FactoryError("Oversized Studio settings")
        with archive.open("Metadata/project_settings.config") as source:
            settings = parse_json(source)
    if (settings.get("printer_model") != f'Bambu Lab {project["printer_model"]}' or
            not numeric(settings.get("nozzle_diameter"), project["nozzle_diameter"]) or
            values(settings.get("filament_type")) != [project["filament_type"]]):
        raise FactoryError("Studio project printer, nozzle or filament differs from the attestation")


def queue_reference(root, manifest, model, job_id, target_printer):
    path = root / "var/queue/factory.sqlite3"
    if not job_id and not target_printer:
        return None, None
    if not path.is_file() or path.resolve() != path:
        raise FactoryError("Local print queue registry is unavailable")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        row = db.execute("SELECT id,request,source,status FROM jobs WHERE id=?", (job_id,)).fetchone() if job_id else None
        link = None
        if job_id:
            if row is None or row["status"] == "CANCELLED":
                raise FactoryError("Queue job is missing or cancelled")
            request, source = json.loads(row["request"]), json.loads(row["source"])
            from .design import digest
            if ((request["design_id"], request["design_version"], request["sku"]) !=
                    (manifest["design_id"], manifest["version"], model["sku"]) or
                    source["artifact_manifest"]["sha256"] != digest(manifest) or
                    (request["target_printer"] and request["target_printer"] != target_printer)):
                raise FactoryError("Queue job does not match this model or target printer")
            link = {"job_id": row["id"], "request": request, "source_sha256": digest(source),
                    "slices": {p["profile_id"]: p["sliced_3mf_sha256"] for p in source["profiles"].values()}}
        device = printer(db, target_printer) if target_printer else None
        if device is None:
            return link, None
        observed = observation(db, device, time.time())
        trusted = observed["state"] == "FRESH" and not observed["conflicts"]
        return link, {
            "printer_id": target_printer, "printer_model": device["printer_model"],
            "registry_revision": device["revision"],
            "observation": ({key: observed[key] for key in ("state", "data_source", "observed_at",
                                                            "connection_status", "printer_status")} if trusted else
                            {"state": observed["state"] if not observed["conflicts"] else "CONFLICT"}),
        }


class Assets:
    def __init__(self, root, slicer=None):
        self.root = root
        self.slicer = slicer or SlicingWorker(root)

    def slices(self, manifest, model):
        for _, _, _, source, key in self.slicer.plan(
            manifest["design_id"], manifest["version"], model["sku"], None, None
        ):
            criteria = self.slicer.profiles.definition(key)
            job = self.slicer.job_directory(source, criteria, create=False)
            if not (job / "completed").exists():
                continue
            profile, _ = self.slicer.profiles.load(key)
            row = self.slicer.verify(job, source, profile)
            path = job / "completed" / OUTPUT
            if archive_kind(path) != "SLICED_GCODE_3MF":
                raise FactoryError("Candidate slice contains no G-code")
            yield path, row, profile

    def preview(self, manifest, model):
        renderer = RenderWorker(self.root)
        source = renderer.identity(manifest, model)
        folder = renderer.model_directory(source)
        if not (folder / "result.json").exists():
            return None
        row = renderer.verify(folder, source)
        return folder / "runs" / row["run_id"] / "preview.png", row["artifacts"]["preview.png"]
