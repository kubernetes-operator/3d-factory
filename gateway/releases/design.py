"""Versioned design requests backed by the existing CAD registry."""
from copy import deepcopy
import hashlib
from io import StringIO
import os
from pathlib import Path
import pwd
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from workers.cad.design import DesignFactory, now, plan_models, verify_schema
from workers.cad.modeling import DIMENSIONS
from workers.cad.pen_spec import PRODUCT as PEN_HOLDER, normalize_pen_submission
from workers.cad.storage import (FactoryError, directory, json_bytes, open_file, parse_json,
                                 revision_lock, write_json)


def digest(value):
    return hashlib.sha256(json_bytes(value)).hexdigest()


def event(record, action, actor, **details):
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
        raise FactoryError("An explicit local actor identity is required")
    uid = os.geteuid()
    entry = {"event_id": uuid4().hex, "action": action, "actor": actor, "at": now(),
             "local_uid": uid, "local_account": pwd.getpwuid(uid).pw_name, **details}
    record["history"].append(entry)
    return entry


class CadSubmission:
    def validate(self, cad, spec):
        verify_schema(spec, "design-submission")
        with TemporaryDirectory(dir=cad.scratch) as scratch:
            plan_models(spec, Path(scratch), cad.modeling)

    def generate(self, cad, spec, source):
        if source:
            cad.intake(source, register=True, expected_submission=spec)
        else:
            if spec["source_files"]:
                raise FactoryError("Source files require --submission referencing var/design/inbox")
            with TemporaryDirectory(dir=cad.inbox) as scratch:
                stage = Path(scratch) / "design.json"
                write_json(stage, spec)
                cad.intake(stage.relative_to(cad.inbox).as_posix(), register=True, expected_submission=spec)
        cad.generate(spec["design_id"], spec["version"])


class OpenTopBox(CadSubmission):
    labels = ("가로|너비", "세로|깊이", "높이", "벽 두께|벽", "바닥 두께|바닥")

    def text(self, raw, previous):
        if re.search(r"구형|원통|원뿔|구체|sphere|cylinder", raw, re.I):
            return {"product_type": "unsupported"}
        result = deepcopy(previous or {})
        left = raw
        shape = r"뚜껑\s*없는\s*(?:직사각형\s*)?(?:상자|박스)|open_top_box"
        if re.search(shape, raw):
            result["product_type"] = "open_top_box"
            left = re.sub(shape, "", left)
        for key, label in zip(DIMENSIONS, self.labels, strict=True):
            pattern = rf"(?:{label})\s*[:=]?\s*(\d+(?:\.\d+)?)\s*mm(?![a-zA-Z0-9])"
            values = re.findall(pattern, left, re.I)
            if len(values) == 1:
                result[key] = float(values[0])
                left = re.sub(pattern, "", left, flags=re.I)
        materials = re.findall(r"재질\s*[:=]?\s*(PLA|PETG|ABS|ASA|TPU)\b", left, re.I)
        metadata = result.setdefault("metadata", {})
        if len(materials) == 1:
            metadata["material"] = materials[0].upper()
            left = re.sub(r"재질\s*[:=]?\s*" + materials[0] + r"\b", "", left, flags=re.I)
        purpose = r"용도\s*[:=]\s*((?:책상\s*)?(?:소품|부품|문구|케이블)\s*(?:정리|보관))(?=\s*(?:[,;\n]|$))"
        function = re.findall(purpose, left)
        if len(function) == 1:
            metadata["function"] = function[0].strip()
            left = re.sub(purpose, "", left)
        if left.strip(" \t\n\r,;.!"):
            result["_unresolved"] = left.strip()
        return result

ADAPTERS = {"open_top_box": OpenTopBox(), PEN_HOLDER: CadSubmission()}


class Requests:
    def __init__(self, root, cad=None):
        self.root = root
        self.cad = cad or DesignFactory(root)
        self.folder = directory(self.cad.runtime / "requests")

    def path(self, design_id):
        self.cad.lock_path(design_id, 1)
        return self.folder / f"{design_id}.json"

    def load(self, design_id):
        path = self.path(design_id)
        with open_file(self.folder, [path.name]) as source:
            return parse_json(source)

    def update(self, design_id, operation, create=False):
        path = self.path(design_id)
        with revision_lock(path.with_suffix(".lock")):
            book = self.load(design_id) if path.exists() or not create else {"versions": []}
            result = operation(book["versions"])
            write_json(path, book)
            return result

    def request(self, design_id, raw, previous=None, source=None, initial_version=None):
        if not raw.strip():
            raise FactoryError("Design input is empty")
        def add(versions):
            last = versions[-1] if versions else None
            if (last and (raw, previous, source) == (last["raw"], last["previous"], last["inbox_source"])
                    and initial_version in (None, last["version"])):
                return last
            version = last["version"] + 1 if last else initial_version if initial_version is not None else 1
            if (last and previous != last["version"]) or (not last and previous is not None):
                raise FactoryError("Use --previous with the current revision to create a new version")
            if last and initial_version is not None:
                raise FactoryError("--version is only for the initial import")
            self.cad.lock_path(design_id, version)
            record = {"design_id": design_id, "version": version, "previous": previous, "raw": raw,
                      "inbox_source": source, "state": "DRAFT", "created_at": now(), "history": []}
            versions.append(record)
            return record
        return self.update(design_id, add, create=True)

    @staticmethod
    def revision(versions, version):
        record = next((record for record in versions if record["version"] == version), None)
        if record is None:
            raise FactoryError("Unknown design request version")
        return record

    def parse(self, design_id, version, structured=None):
        def parse(versions):
            record = self.revision(versions, version)
            if record["state"] not in {"DRAFT", "NEEDS_INPUT", "NEEDS_NEW_GENERATOR"}:
                if structured is not None:
                    raise FactoryError("Create a new request revision to change the specification")
                return record
            parent = self.revision(versions, record["previous"]) if record["previous"] else {}
            previous = parent.get("specification")
            raw = record["raw"]
            legacy = structured is None and raw.lstrip().startswith("{")
            if legacy:
                structured_input = parse_json(StringIO(raw))
            else:
                structured_input = structured
            spec = (ADAPTERS["open_top_box"].text(raw, previous)
                    if structured_input is None else {**(previous or {}), **structured_input})
            if previous and structured_input is not None and "metadata" in structured_input:
                spec["metadata"] = {**previous.get("metadata", {}), **spec["metadata"]}
            unresolved = spec.pop("_unresolved", None)
            if structured_input is None and parent.get("unresolved"):
                unresolved = "\n".join(filter(None, (parent["unresolved"], unresolved)))
            for key, expected in (("design_id", design_id), ("version", version)):
                if structured_input is not None and key in structured_input and structured_input[key] != expected:
                    raise FactoryError(f"Structured input {key} conflicts with the request")
            product_type = spec.get("product_type")
            if product_type not in (None, *ADAPTERS):
                record.update(state="REJECTED", reason="UNSUPPORTED_PRODUCT_TYPE")
                return record
            if product_type == PEN_HOLDER:
                if "parameters" not in spec and not spec.get("metadata", {}).get("geometry"):
                    record.update(state="NEEDS_INPUT", missing=["parameters"])
                    return record
                spec = normalize_pen_submission(spec)
                record["design_parameter_status"] = "DRAFT"
                record.pop("generator_plan", None)
            spec.update(design_id=design_id, version=version)
            spec.setdefault("schema_version", 1)
            spec.setdefault("units", "mm")
            spec.setdefault("variations", [])
            spec.setdefault("source_files", [])
            missing = [key for key in ("product_type", *DIMENSIONS) if spec.get(key) is None]
            metadata = spec.get("metadata", {})
            if not isinstance(metadata, dict):
                raise FactoryError("Design metadata must be a JSON object")
            unspecified = [key for key in ("material", "function") if not isinstance(metadata.get(key), str)
                           or not metadata[key].strip() or metadata[key].strip().upper() in {"UNKNOWN", "TBD", "미정"}]
            # Existing modeled products can be linked without retroactively specifying material or function.
            linked = False
            if legacy and not previous and set(unspecified).isdisjoint(metadata):
                try:
                    linked = self.manifest({**record, "specification": spec}) is not None
                except (FactoryError, FileNotFoundError):
                    pass
            if not linked and product_type != PEN_HOLDER:
                missing.extend(unspecified)
            if unresolved:
                missing.append("unresolved_conditions")
            record.update(specification=spec, missing=missing, unresolved=unresolved,
                          legacy_unspecified=unspecified if linked else [],
                          parse_source="STRUCTURED_REVIEW" if structured is not None else
                          "DESIGN_SUBMISSION" if legacy else "LOCAL_KOREAN")
            if missing:
                record["state"] = "NEEDS_INPUT"
            elif previous and {**previous, "version": version} == spec:
                record.update(state="REJECTED", reason="DUPLICATE_SPECIFICATION")
            else:
                ADAPTERS[spec["product_type"]].validate(self.cad, spec)
                record["state"] = "VALIDATED"
            return record
        return self.update(design_id, parse)

    def generate(self, design_id, version):
        path = self.path(design_id)
        with revision_lock(path.with_suffix(f".{version}.cad.lock")):
            def start(versions):
                record = self.revision(versions, version)
                if record["state"] in {"GENERATED", "DESIGN_REVIEW", "DESIGN_APPROVED"}:
                    return record
                if record["state"] not in {"VALIDATED", "GENERATING"}:
                    raise FactoryError("Validated specification required")
                record["state"] = "GENERATING"
                return record
            record = self.update(design_id, start)
            if record["state"] != "GENERATING":
                self.manifest(record)
                return record
            spec = record["specification"]
            try:
                ADAPTERS[spec["product_type"]].generate(self.cad, spec, record["inbox_source"])
            except (OSError, ValueError, KeyError):
                def reset(versions):
                    self.revision(versions, version)["state"] = "VALIDATED"
                self.update(design_id, reset)
                raise

            def finish(versions):
                record = self.revision(versions, version)
                record.update(state="GENERATED", manifest_sha256=digest(self.manifest(record)))
                return record
            return self.update(design_id, finish)

    def manifest(self, record):
        design_id, version = record["design_id"], record["version"]
        folder = self.cad.folder(design_id, version)
        receipt = self.cad.receipt(design_id, version)
        if receipt["submission"] != record["specification"]:
            raise FactoryError("CAD submission differs from request")
        self.cad.check_sources(folder, receipt)
        return self.cad.manifest(folder, receipt)

    def scope(self, record):
        manifest = self.manifest(record)
        if digest(manifest) != record.get("manifest_sha256"):
            raise FactoryError("CAD manifest changed since generation")
        return {"design_id": record["design_id"], "version": record["version"],
                "manifest_sha256": record["manifest_sha256"], "specification_sha256": digest(record["specification"]),
                "raw_sha256": hashlib.sha256(record["raw"].encode()).hexdigest()}

    def approval(self, versions, version):
        record = self.revision(versions, version)
        if record is not versions[-1] or record["state"] != "DESIGN_APPROVED":
            return None
        approval = record["history"][-1]
        return approval if approval["scope"] == self.scope(record) else None

    def review(self, design_id, version, actor, reject=False):
        def review(versions):
            record = self.revision(versions, version)
            if record["state"] not in {"GENERATED", "DESIGN_REVIEW"}:
                raise FactoryError("Generated design required")
            scope = self.scope(record)
            record["state"] = "REJECTED" if reject else "DESIGN_REVIEW"
            event(record, record["state"], actor, scope=scope, purpose="DESIGN")
            return {**record, "review_sha256": digest(scope), "models": self.manifest(record)["models"]}
        return self.update(design_id, review)

    def approve(self, design_id, version, actor, reviewed, revoke=False):
        def approve(versions):
            record = self.revision(versions, version)
            if revoke:
                if record["state"] != "DESIGN_APPROVED":
                    raise FactoryError("No design approval to revoke")
                scope = record["history"][-1]["scope"]
            else:
                if record is not versions[-1] or record["state"] != "DESIGN_REVIEW":
                    raise FactoryError("Current design revision must be in review")
                scope = self.scope(record)
                if reviewed != digest(scope):
                    raise FactoryError("Provide the current design review SHA-256")
            record["state"] = "DESIGN_REVIEW" if revoke else "DESIGN_APPROVED"
            event(record, "REVOKED" if revoke else "DESIGN_APPROVED", actor, purpose="DESIGN", scope=scope)
            return record
        return self.update(design_id, approve)
