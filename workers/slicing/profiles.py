"""Resolve versioned, review-only Bambu presets from the existing vendor resources."""
from pathlib import Path
import os
import runpy
import tempfile
from typing import NamedTuple

from workers.cad.modeling import LEGACY
from workers.cad.storage import FactoryError, directory, read_json, revision_lock, sha256, write_json

KINDS = ("machine", "process", "filament")
class Preset(NamedTuple):
    printer: str
    process: str
    filament: str
    nozzle_mm: float = 0.4
    material: str = "PLA"
    version: int = 1


PRESETS = {
    "A1-PLA-04": Preset("A1", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1"),
    "P1S-PLA-04": Preset("P1S", "0.20mm Standard @BBL X1C", "Bambu PLA Basic @BBL P1S 0.4 nozzle"),
    "P2S-PLA-04": Preset("P2S", "0.20mm Standard @BBL P2S", "Bambu PLA Basic @BBL P2S"),
    "X2D-PLA-04": Preset("X2D", "0.20mm Standard @BBL X2D", "Bambu PLA Basic @BBL X2D 0.4 nozzle"),
}
VENDOR = LEGACY / "cache/stage4-1/extracted/squashfs-root/resources/profiles"


def values(value):
    return value if isinstance(value, list) else [value]


def numeric(value, expected):
    try:
        items = values(value)
        return bool(items) and all(float(item) == expected for item in items)
    except (TypeError, ValueError):
        return False


def validate_settings(profile, configs):
    machine, process, filament = (configs[kind] for kind in KINDS)
    name = profile["machine_profile"]
    if machine.get("printer_model") != f'Bambu Lab {profile["printer_model"]}' or machine.get("name") != name:
        raise FactoryError("Printer model or machine preset mismatch")
    if not numeric(machine.get("nozzle_diameter"), profile["nozzle_diameter"]):
        raise FactoryError("Nozzle diameter mismatch")
    if not all(machine.get(key) for key in ("machine_start_gcode", "machine_end_gcode")):
        raise FactoryError("Incomplete machine preset")
    if process.get("name") != profile["process_profile"] or not numeric(process.get("layer_height"), 0.20):
        raise FactoryError("Process preset or layer height mismatch")
    if (filament.get("name") != profile["filament_profile"]
        or values(filament.get("filament_type")) != [profile["filament_type"]]):
        raise FactoryError("Filament preset or material mismatch")
    for kind, config in configs.items():
        if config.get("type") != kind or "inherits" in config or "include" in config:
            raise FactoryError(f"Invalid or unresolved {kind} preset")
    for config in (process, filament):
        if name not in values(config.get("compatible_printers")):
            raise FactoryError("Process or filament preset is incompatible with the machine")


class ProfileManager:
    def __init__(self, root):
        self.root = directory(root)
        self.vendor = Path(os.environ.get("FACTORY_BAMBU_PROFILES_ROOT", VENDOR))
        self.indexes = None

    def select(self, profile_id=None, printer=None):
        if profile_id is not None:
            if profile_id not in PRESETS:
                raise FactoryError(f"Unsupported candidate profile: {profile_id}")
            if printer is not None and PRESETS[profile_id].printer != printer:
                raise FactoryError("Printer model does not match the selected profile")
            return [profile_id]
        matches = [key for key, item in PRESETS.items() if printer is None or item.printer == printer]
        if not matches or (printer is not None and len(matches) != 1):
            raise FactoryError(f"No unambiguous candidate profile for printer: {printer}")
        return matches

    def definition(self, profile_id):
        self.select(profile_id)
        preset = PRESETS[profile_id]
        return {
            "profile_id": profile_id, "profile_version": preset.version, "printer_model": preset.printer,
            "machine_profile": f"Bambu Lab {preset.printer} {preset.nozzle_mm:g} nozzle",
            "nozzle_diameter": preset.nozzle_mm, "nozzle_material": "UNKNOWN",
            "filament_type": preset.material, "filament_color": "UNKNOWN",
            "filament_profile": preset.filament, "process_profile": preset.process,
            "verified": False, "approved": False, "actual_nozzle_diameter": "UNKNOWN",
            "actual_filament_type": "UNKNOWN",
        }

    def resolve(self, criteria):
        if self.indexes is None:
            resolver = runpy.run_path(str(LEGACY / "scripts/prepare-a1-profiles.py"))
            self.flatten = resolver["flatten"]
            self.errors = resolver["ProfileError"]
            try:
                self.indexes = {kind: resolver["index_kind"](self.vendor, kind) for kind in KINDS}
            except self.errors as exc:
                raise FactoryError(str(exc)) from exc
        configs, provenance = {}, {}
        for kind in KINDS:
            try:
                configs[kind], evidence = self.flatten(self.indexes[kind], criteria[f"{kind}_profile"])
            except self.errors as exc:
                raise FactoryError(str(exc)) from exc
            provenance[kind] = evidence
        validate_settings(criteria, configs)
        return configs, provenance

    def load(self, profile_id):
        criteria = self.definition(profile_id)
        parent = directory(self.root / profile_id)
        folder = parent / str(criteria["profile_version"])
        with revision_lock(parent / ".lock"):
            if not folder.exists() and not folder.is_symlink():
                configs, evidence = self.resolve(criteria)
                with tempfile.TemporaryDirectory(dir=parent) as temp:
                    draft = Path(temp) / "profile"
                    draft.mkdir(mode=0o700)
                    for kind, config in configs.items():
                        write_json(draft / f"{kind}.json", config)
                    entry = {
                        **criteria, "vendor_provenance": evidence, "config_sha256": {
                            kind: sha256(draft / f"{kind}.json") for kind in KINDS
                        },
                    }
                    write_json(draft / "profile.json", entry)
                    draft.rename(folder)
            if folder.is_symlink():
                raise FactoryError(f"Unsafe profile directory: {folder}")
            entry = read_json(folder / "profile.json")
            if any(entry.get(key) != value for key, value in criteria.items()) or (
                entry["verified"] is not False or entry["approved"] is not False
            ):
                raise FactoryError(f"Candidate declaration or approval mismatch: {profile_id}")
            configs = {kind: read_json(folder / f"{kind}.json") for kind in KINDS}
            validate_settings(entry, configs)
            if any(sha256(folder / f"{kind}.json") != entry["config_sha256"][kind] for kind in KINDS):
                raise FactoryError(f"Profile hash mismatch: {profile_id}")
        return entry, folder
