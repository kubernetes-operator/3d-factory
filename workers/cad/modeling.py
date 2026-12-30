"""Read-only adapters to Stage 1–3 and independent geometry verification."""
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .storage import FactoryError, read_json, sha256, write_json

LEGACY = Path("/3d-cad-studio")
HERE = Path(__file__).resolve().parent
DIMENSIONS = ("width_mm", "depth_mm", "height_mm", "wall_mm", "bottom_mm")
ARTIFACT_SUFFIXES = {"STEP": ".step", "STL": ".stl", "BLEND": ".blend", "PNG": "-preview.png"}
DIMENSION_TOLERANCE_MM = 0.15


class Modeling:
    def __init__(self, legacy=LEGACY):
        self.legacy = legacy
        self.python = os.environ.get("FACTORY_CAD_PYTHON", str(legacy / ".venv/bin/python"))
        self.blender = os.environ.get("FACTORY_BLENDER_BIN", "blender")
        self.cad_script = legacy / "generate_box.py"
        self.blender_script = legacy / "scripts/blender-preview.py"

    def catalog(self, products, scratch):
        path = scratch / "catalog.json"
        write_json(path, {"schema_version": 1, "products": products})
        result = scratch / "normalized-catalog.json"
        self.run(scratch, scratch / "catalog.log", [
            sys.executable, "-B", str(HERE / "validate_catalog.py"),
            str(self.legacy / "batch-products.py"), str(path), str(result),
        ])
        report = read_json(result)
        if "error" in report:
            raise FactoryError(report["error"])
        return report["products"]

    def run(self, scope, log, command):
        home = scope / "home"
        home.mkdir(exist_ok=True)
        tmp = scope / "tmp"
        tmp.mkdir(exist_ok=True)
        env = {
            "PATH": os.defpath + ":/usr/local/bin",
            "LANG": "C.UTF-8",
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "TMPDIR": str(tmp),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        executable = shutil.which(command[0], path=env["PATH"])
        if executable is None:
            raise FactoryError(f"Generator executable unavailable: {command[0]}")
        wrapper = [sys.executable, "-B", str(HERE / "write_scope.py"), str(scope)]
        with log.open("wb") as stream:
            try:
                subprocess.run(
                    [*wrapper, executable, *command[1:]], cwd=scope, env=env,
                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                    timeout=300, check=True,
                )
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                raise FactoryError(f"{Path(executable).name} failed; see {log}") from exc

    def inspect(self, scratch, paths, filename="geometry.json", box=False):
        result = scratch / filename
        options = ["--box"] if box else []
        self.run(scratch, result.with_suffix(".log"), [
            self.python, "-B", str(HERE / "inspect_geometry.py"), *options, str(result), *map(str, paths),
        ])
        report = read_json(result)
        if "error" in report:
            raise FactoryError(report["error"])
        return report

    def generate(self, run, sku, spec):
        folder = run / sku
        options = ("--width", "--depth", "--height", "--wall", "--bottom")
        arguments = [part for key, flag in zip(DIMENSIONS, options) for part in (flag, str(spec[key]))]
        self.run(run, run / f"{sku}-cad.log", [
            self.python, "-B", str(self.cad_script), "--output", str(run), "--name", sku, *arguments,
        ])
        files = {kind: folder / f"{sku}{suffix}" for kind, suffix in ARTIFACT_SUFFIXES.items()}
        geometry = self.inspect(run, [files["STEP"], files["STL"]], f"{sku}-geometry.json", box=True)
        step, stl = geometry["geometry"]
        validation = validate_geometry(spec, step, stl)
        render = self.preview(run, sku, folder, files)
        generators = {
            "cad": self.provenance(self.cad_script, f'build123d {geometry["build123d"]}, trimesh {geometry["trimesh"]}'),
            "blender": self.provenance(self.blender_script, render["blender_version"]),
        }
        return files, validation, generators

    def generate_pen(self, run, sku, spec, parameters):
        folder = run / sku
        folder.mkdir(mode=0o700)
        files = {kind: folder / f"{sku}{suffix}" for kind, suffix in ARTIFACT_SUFFIXES.items()}
        generator = HERE / "pen_holder.py"
        inputs, measurements = folder / "geometry-input.json", folder / "geometry-report.json"
        write_json(inputs, {"dimensions": spec, "parameters": parameters})
        self.run(run, run / f"{sku}-cad.log", [
            self.python, "-B", str(generator), str(inputs), str(files["STEP"]), str(files["STL"]),
        ])
        self.run(run, run / f"{sku}-geometry.log", [
            self.python, "-B", str(HERE / "inspect_pen.py"), str(inputs), str(measurements),
            str(files["STEP"]), str(files["STL"]),
        ])
        report = read_json(measurements)
        validation = validate_pen_geometry(spec, parameters, *report["geometry"])
        render = self.preview(run, sku, folder, files)
        return files, validation, {
            "cad": {"entrypoint": str(generator.relative_to(HERE.parents[1])),
                    "script_sha256": sha256(generator),
                    "version": f'build123d {report["build123d"]}, trimesh {report["trimesh"]}'},
            "blender": self.provenance(self.blender_script, render["blender_version"]),
        }

    def preview(self, run, sku, folder, files):
        self.run(run, run / f"{sku}-blender.log", [
            self.blender, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "2",
            "--python", str(self.blender_script), "--", "--stl", str(files["STL"]),
            "--output-dir", str(folder), "--name", sku,
        ])
        render = read_json(folder / "render-report.json")
        with files["PNG"].open("rb") as png:
            if png.read(8) != b"\x89PNG\r\n\x1a\n":
                raise FactoryError(f"{sku}: invalid PNG signature")
        with files["BLEND"].open("rb") as blend:
            header = blend.read(7)
            if header != b"BLENDER" and not header.startswith(b"\x28\xb5\x2f\xfd"):
                raise FactoryError(f"{sku}: invalid Blender file signature")
        if render["render_device"] != "CPU":
            raise FactoryError(f"{sku}: expected a CPU preview")
        return render

    def provenance(self, script, version):
        return {
            "entrypoint": str(script.relative_to(self.legacy)),
            "script_sha256": sha256(script),
            "version": version,
        }


def validate_geometry(spec, step, stl):
    width, depth, height, wall, bottom = (spec[key] for key in DIMENSIONS)
    expected = (width, depth, height)
    # An open-top box contains the outer volume minus the rectangular cavity.
    volume = width * depth * height - (width - 2 * wall) * (depth - 2 * wall) * (height - bottom)
    if step["solid_count"] != 1 or not stl["watertight"]:
        raise FactoryError("Expected one STEP solid and a watertight STL")
    for measured in (step, stl):
        if any(abs(value - target) >= DIMENSION_TOLERANCE_MM
               for value, target in zip(measured["dimensions_mm"], expected, strict=True)):
            raise FactoryError("STEP/STL dimensions differ from the design")
        if any(abs(value - wall) >= DIMENSION_TOLERANCE_MM for value in measured["wall_mm"]) or (
            abs(measured["bottom_mm"] - bottom) >= DIMENSION_TOLERANCE_MM
        ):
            raise FactoryError("STEP/STL wall or bottom thickness differs from the design")
        if measured["volume_mm3"] <= 0 or not math.isclose(measured["volume_mm3"], volume, rel_tol=0.002):
            raise FactoryError("STEP/STL volume differs from the open-top box specification")
    return {
        "status": "PASSED",
        "step_dimensions_mm": step["dimensions_mm"],
        "stl_dimensions_mm": stl["dimensions_mm"],
        "step_solid_count": step["solid_count"],
        "stl_watertight": stl["watertight"],
        "step_wall_mm": step["wall_mm"],
        "stl_wall_mm": stl["wall_mm"],
        "step_bottom_mm": step["bottom_mm"],
        "stl_bottom_mm": stl["bottom_mm"],
        "step_volume_mm3": step["volume_mm3"],
        "stl_volume_mm3": stl["volume_mm3"],
    }


def validate_pen_geometry(spec, parameters, step, stl):
    w, d, h, wall, bottom = (spec[key] for key in DIMENSIONS)
    count, divider = parameters["divider_count"], parameters["divider_thickness_mm"]
    bay = (w - 2 * wall - count * divider) / (count + 1)
    geometry_fields = ("bay_floor_mm", "bay_widths_mm", "divider_thicknesses_mm", "outer_corner_radii_mm",
                       "outer_rim_fillet_mm", "inner_rim_fillet_mm", "bottom_edge_fillet_mm",
                       "divider_top_fillets_mm", "planar_base_area_mm2")
    for medium in (step, stl):
        for field, expected in (
            ("dimensions_mm", [w, d, h]), ("wall_mm", [wall] * 4), ("bay_floor_mm", [bottom] * (count + 1)),
            ("bay_widths_mm", [bay] * (count + 1)), ("divider_thicknesses_mm", [divider] * count),
        ):
            if any(abs(value - nominal) > 0.05 for value, nominal in zip(medium[field], expected, strict=True)):
                raise FactoryError(f"Pen holder {field} differs from the draft")
    if step["solid_count"] != 1 or not stl["watertight"] or not math.isclose(
        step["volume_mm3"], stl["volume_mm3"], rel_tol=0.002
    ):
        raise FactoryError("Pen holder requires a single solid and matching watertight mesh")
    validation = {"status": "PASSED", "step_solid_count": 1, "stl_watertight": True}
    for label, medium in (("step", step), ("stl", stl)):
        for field in ("dimensions_mm", "volume_mm3", "wall_mm", "bottom_mm"):
            validation[f"{label}_{field}"] = medium[field]
    validation["pen_holder"] = {name: {key: medium[key] for key in geometry_fields}
                                for name, medium in (("step", step), ("stl", stl))}
    return validation
