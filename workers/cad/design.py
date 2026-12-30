"""Local design intake, registration, variation planning and model publication."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

from jsonschema import Draft202012Validator

from .modeling import ARTIFACT_SUFFIXES, DIMENSIONS, Modeling
from .pen_spec import PRODUCT as PEN_HOLDER, normalize_pen_submission, validate_parameters
from .storage import (
    FactoryError, copy_source, directory, json_bytes, open_file, parse_json,
    path_parts, read_json, revision_lock, write_json,
)

ROOT = Path(__file__).resolve().parents[2]
SOURCE_TYPES = {".step", ".stp", ".stl", ".blend", ".fcstd"}
GEOMETRY_TYPES = {".step", ".stp", ".stl"}
ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")


def verify_schema(value, contract):
    schema = read_json(ROOT / "contracts" / f"{contract}.v1.schema.json")
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    error = next(validator.iter_errors(value), None)
    if error is not None:
        raise FactoryError(f"{contract} {error.json_path}: {error.message}")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def plan_models(submission, scratch, modeling):
    base = {key: submission[key] for key in DIMENSIONS}
    planned = [{"variation_id": "BASE", **base}]
    seen = {"BASE"}
    specifications = {tuple(base.values())}
    for variation in submission["variations"]:
        label = variation["variation_id"]
        spec = {key: variation.get(key, value) for key, value in base.items()}
        if label in seen:
            raise FactoryError(f"Duplicate variation ID: {label}")
        if tuple(spec.values()) in specifications:
            raise FactoryError(f"{label}: variation duplicates another model's dimensions")
        specifications.add(tuple(spec.values()))
        seen.add(label)
        planned.append({"variation_id": label, **spec})
    prefix = f'{submission["design_id"]}-V{submission["version"]}'
    products = [
        {"sku": f'{prefix}-{item["variation_id"]}', **{key: item[key] for key in DIMENSIONS}}
        for item in planned
    ]
    parameters = submission.get("parameters")
    if submission["product_type"] == PEN_HOLDER:
        for product in products:
            validate_parameters(product, parameters)
        normalized = products
    else:
        normalized = modeling.catalog(products, scratch)
    return [
        {
            "sku": product["sku"],
            "variation_id": item["variation_id"],
            "model_version": submission["version"],
            "specification_mm": {key: product[key] for key in DIMENSIONS},
            **({"parameters": parameters} if parameters is not None else {}),
        }
        for product, item in zip(normalized, planned, strict=True)
    ]


class DesignFactory:
    def __init__(self, root=ROOT, modeling=None):
        root = root.resolve(strict=True)
        if not root.is_relative_to(ROOT):
            raise FactoryError("Runtime directory must be inside the factory workspace")
        var = directory(root / "var")
        self.runtime = directory(var / "design")
        self.inbox = directory(self.runtime / "inbox")
        self.registry = directory(self.runtime / "registry")
        self.scratch = directory(self.runtime / "scratch")
        self.locks = directory(self.runtime / "locks")
        self.modeling = modeling if modeling is not None else Modeling()

    def prepare(self, relative, stage):
        parts = path_parts(relative)
        if Path(parts[-1]).suffix.lower() != ".json":
            raise FactoryError("Design submission must use the .json extension")
        with open_file(self.inbox, parts) as stream:
            submission = normalize_pen_submission(parse_json(stream))
        verify_schema(submission, "design-submission")
        submission["version"] = int(submission["version"])
        for variant in [submission, *submission["variations"]]:
            for key in DIMENSIONS:
                if key in variant:
                    variant[key] = float(variant[key])
        models = plan_models(submission, stage, self.modeling)

        sources, geometry_files, geometry_records = [], [], []
        for name in submission["source_files"]:
            asset = path_parts(name)
            suffix = Path(asset[-1]).suffix.lower()
            if suffix not in SOURCE_TYPES:
                raise FactoryError(f"Unsupported source extension: {name}")
            target = stage.joinpath("sources", *asset)
            entry = {"path": name, **copy_source(self.inbox, [*parts[:-1], *asset], target)}
            entry.update({"parametric_regeneration": "UNSUPPORTED_FROM_SOURCE", "inspection": "PRESERVED"})
            sources.append(entry)
            if suffix in GEOMETRY_TYPES:
                geometry_files.append(target)
                geometry_records.append(entry)
        if geometry_files:
            geometry = self.modeling.inspect(stage, geometry_files)["geometry"]
            for asset, measured in zip(geometry_records, geometry, strict=True):
                assumed = Path(asset["path"]).suffix.lower() == ".stl"
                asset.update({
                    "inspection": "GEOMETRY_CHECKED",
                    "geometry_units": "mm_assumed" if assumed else "mm",
                    "geometry": measured,
                })
        identity = {"submission": submission, "source_files": [
            {key: asset[key] for key in ("path", "sha256", "bytes")} for asset in sources
        ]}
        return {
            "submission": submission,
            "submission_sha256": hashlib.sha256(json_bytes(identity)).hexdigest(),
            "source_files": sources,
            "models": models,
        }

    def intake(self, relative, register, expected_submission=None):
        with tempfile.TemporaryDirectory(dir=self.scratch) as temp:
            stage = Path(temp)
            receipt = self.prepare(relative, stage)
            submission = receipt["submission"]
            if expected_submission is not None and submission != expected_submission:
                raise FactoryError("Intake submission differs from the requested specification")
            design_id, version = submission["design_id"], submission["version"]
            if not register:
                return {"state": "VALIDATED", **receipt}
            with revision_lock(self.lock_path(design_id, version)):
                folder = directory(self.registry / design_id) / str(version)
                if folder.exists() or folder.is_symlink():
                    existing = self.receipt(design_id, version)
                    if existing["submission_sha256"] != receipt["submission_sha256"]:
                        raise FactoryError(f"Conflict: {design_id} v{version} already has different content")
                    self.check_sources(folder, existing)
                    return {"state": "DUPLICATE", **existing}
                package = stage / "package"
                package.mkdir(mode=0o700)
                if (stage / "sources").exists():
                    (stage / "sources").rename(package / "sources")
                receipt["registered_at"] = now()
                write_json(package / "receipt.json", receipt)
                package.rename(folder)
            return {"state": "REGISTERED", **receipt}

    def lock_path(self, design_id, version):
        if not ID.fullmatch(design_id) or len(design_id) > 24 or not 1 <= version <= 999999999:
            raise FactoryError("Invalid design ID or version")
        return self.locks / f"{design_id}-{version}.lock"

    def folder(self, design_id, version):
        self.lock_path(design_id, version)
        parent = self.registry / design_id
        folder = parent / str(version)
        if parent.is_symlink() or folder.is_symlink() or not (folder / "receipt.json").is_file():
            raise FactoryError(f"Design revision unavailable: {design_id} v{version}")
        return folder

    def receipt(self, design_id, version):
        folder = self.folder(design_id, version)
        with open_file(folder, ["receipt.json"]) as stream:
            return parse_json(stream)

    def file_record(self, folder, relative):
        with open_file(folder, path_parts(relative)) as stream:
            return {
                "path": relative,
                "bytes": os.fstat(stream.fileno()).st_size,
                "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
            }

    def check_file(self, folder, record):
        actual = self.file_record(folder, record["path"])
        if actual["bytes"] != record["bytes"] or actual["sha256"] != record["sha256"]:
            raise FactoryError(f"SHA-256 or size mismatch: {record['path']}")

    def check_sources(self, folder, receipt):
        for source in receipt["source_files"]:
            self.check_file(folder, {**source, "path": f'sources/{source["path"]}'})

    def manifest(self, folder, receipt):
        with open_file(folder, ["manifest.json"]) as stream:
            manifest = parse_json(stream)
        verify_schema(manifest, "artifact-manifest")
        submission = receipt["submission"]
        if (manifest["design_id"], manifest["version"], manifest["product_type"], manifest["submission_sha256"]) != (
            submission["design_id"], submission["version"], submission["product_type"], receipt["submission_sha256"],
        ) or len(manifest["models"]) != len(receipt["models"]):
            raise FactoryError("Manifest does not match the registered revision")
        for expected, model in zip(receipt["models"], manifest["models"], strict=True):
            if any(model[key] != value for key, value in expected.items()):
                raise FactoryError("Manifest model does not match the registered variation")
            for kind, item in model["artifacts"].items():
                suffix = ARTIFACT_SUFFIXES[kind]
                sku = model["sku"]
                if item["path"] != f'runs/{manifest["run"]["id"]}/{sku}/{sku}{suffix}':
                    raise FactoryError("Manifest artifact path does not match the run and SKU")
                self.check_file(folder, item)
        return manifest

    def generate(self, design_id, version):
        with revision_lock(self.lock_path(design_id, version)):
            folder = self.folder(design_id, version)
            receipt = self.receipt(design_id, version)
            self.check_sources(folder, receipt)
            if (folder / "manifest.json").exists() or (folder / "manifest.json").is_symlink():
                return {"state": "REUSED", "manifest": self.manifest(folder, receipt)}
            run_id = uuid.uuid4().hex
            run = directory(folder / "runs") / run_id
            run.mkdir(mode=0o700)
            started_at = now()
            write_json(run / "execution.json", {"state": "RUNNING", "started_at": started_at})
            write_json(folder / "latest-run.json", {"id": run_id})
            try:
                manifest = self.build_manifest(run, folder, receipt, started_at)
                verify_schema(manifest, "artifact-manifest")
                write_json(run / "execution.json", {
                    "state": "VERIFIED", "started_at": started_at, "finished_at": now(),
                })
                write_json(folder / "manifest.json", manifest)
            except (OSError, ValueError, KeyError) as exc:
                write_json(run / "execution.json", {
                    "state": "FAILED", "started_at": started_at, "finished_at": now(), "error": str(exc),
                })
                raise
            return {"state": "GENERATED", "manifest": manifest}

    def build_manifest(self, run, folder, receipt, started_at):
        models = []
        generators = None
        submission = receipt["submission"]
        pen_holder = submission["product_type"] == PEN_HOLDER
        for model in receipt["models"]:
            if pen_holder:
                files, validation, provenance = self.modeling.generate_pen(
                    run, model["sku"], model["specification_mm"], model["parameters"])
            else:
                files, validation, provenance = self.modeling.generate(run, model["sku"], model["specification_mm"])
            if generators is not None and provenance != generators:
                raise FactoryError("Generator provenance changed during the run")
            generators = provenance
            artifacts = {
                kind: self.file_record(folder, path.relative_to(folder).as_posix())
                for kind, path in files.items()
            }
            models.append({**model, "validation": validation, "artifacts": artifacts})
        return {
            "schema_version": 1,
            **{key: submission[key] for key in ("design_id", "version", "product_type", "units")},
            "submission_sha256": receipt["submission_sha256"],
            "approval_status": "PENDING_DESIGN_REVIEW",
            **({"design_parameter_status": "DRAFT"} if pen_holder else {}),
            "run": {
                "id": run.name, "started_at": started_at, "completed_at": now(), "generators": generators,
            },
            "models": models,
        }

    def status(self, design_id, version):
        folder = self.folder(design_id, version)
        receipt = self.receipt(design_id, version)
        self.check_sources(folder, receipt)
        if (folder / "manifest.json").exists() or (folder / "manifest.json").is_symlink():
            return {"state": "MODELED", "manifest": self.manifest(folder, receipt)}
        latest = folder / "latest-run.json"
        if latest.is_file():
            run_id = read_json(latest)["id"]
            execution = read_json(folder / "runs" / run_id / "execution.json")
            if execution["state"] in {"RUNNING", "VERIFIED"}:
                # A free revision lock means the process died before publishing.
                lock = self.lock_path(design_id, version)
                with lock.open("rb") as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        execution["state"] = "RUNNING"
                    else:
                        if (folder / "manifest.json").is_file():
                            return {"state": "MODELED", "manifest": self.manifest(folder, receipt)}
                        execution = read_json(folder / "runs" / run_id / "execution.json")
                        if execution["state"] in {"RUNNING", "VERIFIED"}:
                            execution["state"] = "INTERRUPTED"
            return {**execution, "run_id": run_id}
        return {"state": "REGISTERED", **receipt}


def main():
    cli = argparse.ArgumentParser(prog="design")
    commands = cli.add_subparsers(dest="command", required=True)
    for command in ("import", "validate"):
        parser = commands.add_parser(command)
        parser.add_argument("submission", help="JSON path relative to var/design/inbox")
    for command in ("generate", "variations", "status"):
        parser = commands.add_parser(command)
        parser.add_argument("design_id")
        parser.add_argument("version", type=int)
    args = cli.parse_args()
    try:
        factory = DesignFactory()
        if args.command in {"import", "validate"}:
            result = factory.intake(args.submission, register=args.command == "import")
        elif args.command == "variations":
            result = {"models": factory.receipt(args.design_id, args.version)["models"]}
        else:
            result = getattr(factory, args.command)(args.design_id, args.version)
    except (ValueError, OSError, KeyError) as exc:
        print(f"design: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(json_bytes(result))
    return 0
