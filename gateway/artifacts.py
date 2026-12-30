"""Read and verify upstream manifests and candidate artifacts."""
import hashlib

from workers.cad.storage import FactoryError, json_bytes, open_file, parse_json
from workers.slicing.worker import SlicingWorker


class Artifacts:
    def __init__(self, root):
        self.root = root
        self.worker = SlicingWorker(root)

    def read(self, request):
        design, version, sku = (request[k] for k in ("design_id", "design_version", "sku"))
        slices = self.worker.walk(design, version, sku, action="verify")
        folder = self.worker.designs.folder(design, version)
        manifest = self.worker.designs.manifest(folder, self.worker.designs.receipt(design, version))
        model = next(item for item in manifest["models"] if item["sku"] == sku)
        manifest_hash = hashlib.sha256(json_bytes(manifest)).hexdigest()
        profiles = {}
        for row in slices["slices"]:
            profile, _ = self.worker.profiles.load(row["profile_id"])
            if row["artifact_manifest_sha256"] != manifest_hash:
                raise FactoryError("Design changed while verifying candidates")
            profiles[row["printer_model"]] = {
                **{k: profile[k] for k in ("profile_id", "profile_version", "verified", "approved", "nozzle_diameter",
                    "nozzle_material", "filament_type", "filament_profile", "process_profile", "config_sha256")},
                **{k: row[k] for k in ("sliced_3mf_sha256", "estimated_print_seconds",
                                       "estimated_filament_g", "render_reference")},
                "internal_settings_verified": row["archive_validation"]["project_settings"] == "MATCH",
            }
        comparison = self.root / "var/production" / design / str(version)
        report = None
        if (comparison / "printer-comparison.json").is_file():
            with open_file(self.root, ["var", "production", design, str(version), "printer-comparison.json"]) as stream:
                data = parse_json(stream)
            expected = {p["profile_id"]: p["sliced_3mf_sha256"] for p in profiles.values()}
            observed = {r["profile_id"]: r["sliced_3mf_sha256"] for r in data["records"] if r["sku"] == sku}
            if expected != observed:
                raise FactoryError("Production comparison hashes do not match verified slices")
            report = {
                "path": (comparison / "printer-comparison.json").relative_to(self.root).as_posix(),
                "sha256": hashlib.sha256(json_bytes(data)).hexdigest(),
            }
        return {
            "artifact_manifest": {
                "path": (folder / "manifest.json").relative_to(self.root).as_posix(), "sha256": manifest_hash,
            },
            "design_approved": slices["design_approval_status"] == "DESIGN_APPROVED",
            "stl_sha256": model["artifacts"]["STL"]["sha256"],
            "dimensions_mm": model["validation"]["stl_dimensions_mm"],
            "profiles": profiles, "production_comparison": report,
        }
