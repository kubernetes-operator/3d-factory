"""Design intake regressions and real CUDA-free CAD/Blender integration."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator

from workers.cad.design import DesignFactory, ROOT
from workers.cad.modeling import LEGACY
from workers.cad.storage import FactoryError, read_json, revision_lock, write_json

SAMPLE = ROOT / "examples/mac-open-top-box/design.json"
TEST_ROOT = ROOT / "var/verification"


def legacy_snapshot():
    """Record lstat for the entire tree and hashes for engines and existing output."""
    records = {}
    for current, directories, files in os.walk(LEGACY, followlinks=False):
        for path in [Path(current), *(Path(current) / name for name in directories + files)]:
            stat = path.lstat()
            records[path.relative_to(LEGACY)] = (
                stat.st_ino, stat.st_mode, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
            )
    hashes = {}
    paths = [LEGACY / "generate_box.py", LEGACY / "batch-products.py",
             LEGACY / "scripts/blender-preview.py", LEGACY / "scripts/stage8.py"]
    paths.extend(path for path in (LEGACY / "output").rglob("*") if path.is_file())
    for path in paths:
        hashes[path.relative_to(LEGACY)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return records, hashes


class DesignTests(unittest.TestCase):
    def setUp(self):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=TEST_ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.factory = DesignFactory(self.root)
        self.package = self.factory.inbox / "package"
        self.package.mkdir()
        self.submission = read_json(SAMPLE)
        self.put(self.submission)

    def put(self, value, name="design.json"):
        write_json(self.package / name, value)

    def register(self):
        return self.factory.intake("package/design.json", register=True)

    def test_schemas_and_validate_only(self):
        for path in (ROOT / "contracts").glob("*.schema.json"):
            Draft202012Validator.check_schema(read_json(path))
        result = self.factory.intake("package/design.json", register=False)
        self.assertEqual(result["state"], "VALIDATED")
        self.assertEqual(list(self.factory.registry.iterdir()), [])
        self.assertEqual([row["variation_id"] for row in result["models"]],
                         ["BASE", "WIDE", "REINFORCED"])

    def test_required_type_units_and_dimension_validation(self):
        invalid = [
            ({"units": "cm"}, "units"),
            ({"width_mm": True}, "width_mm"),
            ({"height_mm": 0}, "height_mm"),
            ({"depth_mm": 10001}, "depth_mm"),
            ({"wall_mm": 41}, "내부 공간"),
            ({"bottom_mm": 45}, "내부 공간"),
            ({"design_id": "BOX\n"}, "design_id"),
            ({"variations": [{"variation_id": "X", "width_mm": 4}]}, "내부 공간"),
            ({"variations": [{"variation_id": "X", "width_mm": 120}]}, "duplicates"),
            ({"variations": [{"variation_id": "X", "width_mm": 150},
                             {"variation_id": "X", "width_mm": 160}]}, "Duplicate variation"),
        ]
        missing = deepcopy(self.submission)
        del missing["bottom_mm"]
        self.put(missing)
        with self.assertRaisesRegex(FactoryError, "bottom_mm"):
            self.register()
        for update, error in invalid:
            with self.subTest(update=update):
                self.put({**self.submission, **update})
                with self.assertRaisesRegex(FactoryError, error):
                    self.register()
        self.assertEqual(list(self.factory.registry.iterdir()), [])

    def test_invalid_json(self):
        for payload, error in [('{"units":"mm","units":"cm"}', "Duplicate JSON key"),
                               ('{"width_mm":1e999}', "Non-finite")]:
            (self.package / "design.json").write_text(payload)
            with self.assertRaisesRegex(FactoryError, error):
                self.register()

    def test_rejects_path_escape_symlinks_and_suffixes(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "ref.blend").write_bytes(b"outside")
        (self.package / "linked").symlink_to(outside, target_is_directory=True)
        (self.package / "ref.blend").symlink_to(outside / "ref.blend")
        (self.factory.inbox / "redirect").symlink_to(self.package, target_is_directory=True)
        for relative in ["../outside/design.json", "/package/design.json", "redirect/design.json"]:
            with self.subTest(relative=relative), self.assertRaises((FactoryError, OSError)):
                self.factory.intake(relative, register=True)
        for name in ["../ref.blend", "/ref.blend", "linked/ref.blend", "ref.blend",
                     "ref.exe", "linked\\ref.blend", "./ref.blend"]:
            with self.subTest(name=name):
                self.put({**self.submission, "source_files": [name]})
                with self.assertRaises((FactoryError, OSError)):
                    self.register()
        self.assertEqual(list(self.factory.registry.iterdir()), [])

    def test_duplicate_conflict_and_versioned_preserved_sources(self):
        source = self.package / "scene.BLEND"
        source.write_bytes(b"native scene bytes")
        (self.package / "design.FCStd").write_bytes(b"native CAD bytes")
        self.put({**self.submission, "source_files": ["scene.BLEND", "design.FCStd"]})
        result = self.register()
        self.assertEqual(result["state"], "REGISTERED")
        for asset in result["source_files"]:
            path = self.package / asset["path"]
            self.assertEqual(asset["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(asset["inspection"], "PRESERVED")
            self.assertEqual(asset["parametric_regeneration"], "UNSUPPORTED_FROM_SOURCE")
            registered = self.factory.folder("MAC-DESK-BOX", 1) / "sources" / asset["path"]
            self.assertEqual(path.read_bytes(), registered.read_bytes())
        self.assertEqual(self.register()["state"], "DUPLICATE")
        source.write_bytes(b"updated native scene")
        with self.assertRaisesRegex(FactoryError, "Conflict"):
            self.register()
        self.put({**self.submission, "version": 2, "source_files": ["scene.BLEND"]})
        updated = self.register()
        self.assertEqual(updated["models"][0]["sku"], "MAC-DESK-BOX-V2-BASE")
        self.assertEqual(self.factory.status("MAC-DESK-BOX", 1)["state"], "REGISTERED")
        registered.write_bytes(b"tampered stored design")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.factory.status("MAC-DESK-BOX", 1)

    def test_simultaneous_registration_publishes_one_revision(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [future.result() for future in (executor.submit(self.register), executor.submit(self.register))]
        self.assertCountEqual([result["state"] for result in results], ["REGISTERED", "DUPLICATE"])
        self.assertEqual(results[0]["submission_sha256"], results[1]["submission_sha256"])

    def test_engines_cannot_write_outside_run(self):
        scope = self.root / "scope"
        scope.mkdir()
        sentinel = self.root / "sentinel"
        sentinel.write_text("original")
        command = """
import pathlib, sys
outside = pathlib.Path(sys.argv[1])
for target in (outside, outside.with_suffix(".new")):
    try:
        target.write_text("forbidden")
    except PermissionError:
        continue
    raise RuntimeError("write escaped scope")
pathlib.Path("allowed").write_text("inside")
"""
        self.factory.modeling.run(scope, scope / "scope.log", [sys.executable, "-c", command, str(sentinel)])
        self.assertEqual(sentinel.read_text(), "original")
        self.assertFalse(sentinel.with_suffix(".new").exists())
        self.assertTrue((scope / "allowed").is_file())

    def test_failed_run_retry_geometry_hashes_and_legacy_read_only(self):
        before = legacy_snapshot()
        self.addCleanup(lambda: self.assertEqual(legacy_snapshot(), before))
        self.register()
        candidate = self.factory.folder("MAC-DESK-BOX", 1)

        # Real base model succeeds; inject an executable that fails only on WIDE.
        executable = shutil.which(self.factory.modeling.blender)
        self.assertIsNotNone(executable)
        wrapper = self.root / "failing-blender"
        wrapper.write_text(
            '#!/bin/sh\ncase "$*" in *-WIDE*) exit 71 ;; esac\n'
            f'exec {executable} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        modeling = self.factory.modeling
        modeling.blender = str(wrapper)
        with self.assertRaisesRegex(FactoryError, "failed"):
            self.factory.generate("MAC-DESK-BOX", 1)
        failure = self.factory.status("MAC-DESK-BOX", 1)
        self.assertEqual(failure["state"], "FAILED")
        self.assertFalse((candidate / "manifest.json").exists())
        failure_run = candidate / "runs" / failure["run_id"]
        self.assertTrue((failure_run / "MAC-DESK-BOX-V1-BASE" / "MAC-DESK-BOX-V1-BASE.blend").is_file())
        self.assertTrue((failure_run / "MAC-DESK-BOX-V1-WIDE" / "MAC-DESK-BOX-V1-WIDE.stl").is_file())

        # Simulate a lost process with an uncommitted run record.
        write_json(failure_run / "execution.json", {"state": "RUNNING"})
        self.assertEqual(self.factory.status("MAC-DESK-BOX", 1)["state"], "INTERRUPTED")
        with revision_lock(self.factory.lock_path("MAC-DESK-BOX", 1)):
            self.assertEqual(self.factory.status("MAC-DESK-BOX", 1)["state"], "RUNNING")

        modeling.blender = executable
        result = self.factory.generate("MAC-DESK-BOX", 1)
        self.assertEqual(result["state"], "GENERATED")
        manifest = result["manifest"]
        self.assertNotEqual(manifest["run"]["id"], failure["run_id"])
        self.assertEqual(manifest["approval_status"], "PENDING_DESIGN_REVIEW")
        expected = [
            ("BASE", [120, 80, 45], 2.4, 2.4),
            ("WIDE", [150, 95, 48], 2.4, 2.4),
            ("REINFORCED", [120, 80, 45], 3.2, 4),
        ]
        for (label, dimensions, wall, bottom), model in zip(expected, manifest["models"], strict=True):
            self.assertEqual(model["variation_id"], label)
            report = model["validation"]
            self.assertTrue(report["stl_watertight"])
            self.assertEqual(report["step_solid_count"], 1)
            for kind in ("step", "stl"):
                for value, target in zip(report[f"{kind}_dimensions_mm"], dimensions, strict=True):
                    self.assertAlmostEqual(value, target, places=3)
                for value in report[f"{kind}_wall_mm"]:
                    self.assertAlmostEqual(value, wall, places=3)
                self.assertAlmostEqual(report[f"{kind}_bottom_mm"], bottom, places=3)
            self.assertEqual(set(model["artifacts"]), {"STEP", "STL", "BLEND", "PNG"})
            for artifact in model["artifacts"].values():
                data = (candidate / artifact["path"]).read_bytes()
                self.assertEqual(len(data), artifact["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), artifact["sha256"])
        self.assertEqual(self.factory.status("MAC-DESK-BOX", 1)["state"], "MODELED")
        self.assertEqual(self.factory.generate("MAC-DESK-BOX", 1)["state"], "REUSED")
        base = manifest["models"][0]["artifacts"]
        for kind in ("STEP", "STL"):
            shutil.copyfile(candidate / base[kind]["path"], self.package / f"reference.{kind.lower()}")
        self.put({**self.submission, "version": 2, "source_files": ["reference.step", "reference.stl"]})
        sources = self.register()["source_files"]
        self.assertEqual([asset["inspection"] for asset in sources], ["GEOMETRY_CHECKED"] * 2)
        self.assertEqual(sources[0]["geometry"]["solid_count"], 1)
        self.assertTrue(sources[1]["geometry"]["watertight"])
        self.assertEqual([asset["geometry_units"] for asset in sources], ["mm", "mm_assumed"])
        self.assertEqual(self.factory.status("MAC-DESK-BOX", 2)["state"], "REGISTERED")
        self.assertTrue(all(asset["parametric_regeneration"] == "UNSUPPORTED_FROM_SOURCE" for asset in sources))
        (candidate / base["PNG"]["path"]).write_bytes(b"tampered preview")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.factory.generate("MAC-DESK-BOX", 1)

    def test_invalid_reference_geometry_rejected(self):
        self.put({**self.submission, "source_files": ["bad.stl"]})
        (self.package / "bad.stl").write_bytes(b"invalid STL")
        with self.assertRaises(FactoryError):
            self.register()
        self.assertEqual(list(self.factory.registry.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
