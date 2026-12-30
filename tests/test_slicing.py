"""Candidate slicing tests without Xvfb, printers, or a running slicer."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_STORED, ZipFile

from test_design import legacy_snapshot
import test_render
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, json_bytes, read_json, write_json
from workers.slicing.engine import OUTPUT, Studio
from workers.slicing.profiles import PRESETS, validate_settings
from workers.slicing.worker import STATUS, SlicingWorker

PRODUCT = "MAC-DESK-BOX"
BASE = "MAC-DESK-BOX-V1-BASE"
PROFILE = "A1-PLA-04"
GCODE = b"; sliced\n" + b"G1 X12 Y12 E0.1\n" * 20


def make_archive(path, profile, fail=None):
    settings = {
        "printer_model": f'Bambu Lab {profile["printer_model"]}',
        "printer_settings_id": profile["machine_profile"], "print_settings_id": profile["process_profile"],
        "nozzle_diameter": ["0.4"], "layer_height": "0.2", "version": "02.09.01.70",
        "filament_settings_id": [profile["filament_profile"]], "filament_type": [profile["filament_type"]],
    }
    if fail == "nozzle":
        settings["nozzle_diameter"] = ["0.6"]
    if fail == "filament":
        settings["filament_settings_id"] = ["Generic PLA"]
    with ZipFile(path, "w", compression=ZIP_STORED) as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        z.writestr("Metadata/model_settings.config", "<config/>" if fail != "xml" else "<config")
        z.writestr("Metadata/slice_info.config", "<config/>")
        z.writestr("Metadata/project_settings.config", json_bytes(settings))
        z.writestr("Metadata/plate_1.gcode", GCODE)
        z.writestr("Metadata/plate_1.gcode.md5", "0" * 32 if fail == "md5" else hashlib.md5(GCODE).hexdigest())


class FakeStudio(Studio):
    def __init__(self):
        super().__init__()
        self.calls = 0
        self.fail = None

    def slice(self, work, stl, output, log, timeout):
        self.calls += 1
        if self.fail == "execution":
            log.write_text("CLI failed")
            output.write_bytes(b"partial")
            raise FactoryError("Injected execution error")
        machine = read_json(work / "machine.json")
        process = read_json(work / "process.json")
        filament = read_json(work / "filament.json")
        profile = {
            "printer_model": machine["printer_model"].split()[-1], "machine_profile": machine["name"],
            "process_profile": process["name"], "filament_profile": filament["name"], "filament_type": "PLA",
        }
        make_archive(output, profile, self.fail)
        log.write_text(
            "cli mode, Current BambuStudio Version 02.09.01.70\n"
            + (f"Project exported to {output}\n" if self.fail != "metrics" else "Project exported to other.3mf\n")
            + "Slicer_Info_Report: plate_id=0 return_code=0, pring_time_s=123.45, filament_usage_g=8.5\n"
        )
        return "0" * 64


class SlicingTests(unittest.TestCase):
    def setUp(self):
        temp_root = ROOT / "var/verification"
        temp_root.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=temp_root)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.studio = FakeStudio()
        self.worker = SlicingWorker(self.root, self.studio)
        self.revision, self.manifest = test_render.make_registered_fixture(self.worker.designs)

    def call(self, action, sku=BASE, profile=PROFILE, printer=None):
        return self.worker.walk(PRODUCT, 1, sku, profile, printer, action)["slices"]

    def test_profile_mapping_and_invalid_settings(self):
        for key, preset in PRESETS.items():
            self.assertEqual(self.worker.profiles.select(printer=preset.printer), [key])
            criteria, folder = self.worker.profiles.load(key)
            self.assertEqual(criteria["actual_nozzle_diameter"], "UNKNOWN")
            self.assertEqual(criteria["actual_filament_type"], "UNKNOWN")
            self.assertFalse(criteria["verified"])
            self.assertFalse(criteria["approved"])
            self.assertTrue(criteria["vendor_provenance"]["machine"])
        with self.assertRaisesRegex(FactoryError, "does not match"):
            self.worker.profiles.select(PROFILE, "P1S")
        with self.assertRaisesRegex(FactoryError, "Unsupported"):
            self.worker.profiles.select("A1-PETG-06")
        criteria, folder = self.worker.profiles.load(PROFILE)
        configs = {kind: read_json(folder / f"{kind}.json") for kind in ("machine", "process", "filament")}
        for kind, key, value, error in (
            ("machine", "printer_model", "Bambu Lab X2D", "Printer model"),
            ("machine", "nozzle_diameter", ["0.6"], "Nozzle diameter"),
            ("filament", "filament_type", ["PETG"], "Filament preset"),
        ):
            with self.subTest(key=key):
                altered = deepcopy(configs)
                altered[kind][key] = value
                with self.assertRaisesRegex(FactoryError, error):
                    validate_settings(criteria, altered)
        write_json(folder / "profile.json", {**criteria, "approved": True})
        with self.assertRaisesRegex(FactoryError, "approval mismatch"):
            self.worker.profiles.load(PROFILE)

    def test_stl_hash_detected_before_cli(self):
        stl = self.revision / read_json(self.manifest)["models"][0]["artifacts"]["STL"]["path"]
        stl.write_bytes(b"altered STL")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.call("submit")
        self.assertEqual(self.studio.calls, 0)

    def test_cleanup_is_scoped_to_verified_appimage_extraction(self):
        _, _, _, source, key = next(self.worker.plan(PRODUCT, 1, BASE, PROFILE, None))
        profile = self.worker.profiles.definition(key)
        with self.assertRaisesRegex(FactoryError, "No slicing job"):
            self.worker.cleanup(PRODUCT, 1, BASE, PROFILE, apply=True)
        completed = self.call("submit")[0]
        job = self.worker.job_directory(source, profile, create=False)
        run = job / "runs" / completed["run_id"]
        tmp = run / "work" / "tmp"
        tmp.mkdir()
        name = "appimage_extracted_" + "a" * 32
        extraction = tmp / name
        extraction.mkdir()
        (extraction / "AppRun").write_text("synthetic")
        later = job / "runs" / ("f" * 32)
        active = later / "work" / "tmp" / name
        active.mkdir(parents=True)
        write_json(later / "state.json", {"state": "RUNNING", "run_id": later.name})
        (tmp / ("appimage_extracted_" + "b" * 32)).symlink_to(active, target_is_directory=True)
        (tmp / "verification.txt").write_text("keep")
        preview = self.worker.cleanup(PRODUCT, 1, BASE, PROFILE)
        self.assertEqual(preview["appimage_extractions"], 1)
        self.assertTrue(extraction.is_dir())
        self.worker.cleanup(PRODUCT, 1, BASE, PROFILE, apply=True)
        self.assertFalse(extraction.exists())
        self.assertTrue(active.is_dir())
        self.assertTrue((tmp / "verification.txt").is_file())
        self.assertEqual(self.call("verify")[0]["sliced_3mf_sha256"], completed["sliced_3mf_sha256"])
        self.assertEqual(self.worker.cleanup(PRODUCT, 1, BASE, PROFILE, apply=True)["appimage_extractions"], 0)

    def test_3mf_crc_xml_md5_and_settings(self):
        criteria = self.worker.profiles.definition(PROFILE)
        artifact = self.root / OUTPUT
        log = self.root / "slicing.log"
        log.touch()
        for failure, message in (("md5", "MD5 mismatch"), ("xml", "Bad XML"),
                                 ("nozzle", "nozzle"), ("filament", "filament")):
            make_archive(artifact, criteria, failure)
            with self.subTest(failure=failure), self.assertRaisesRegex(FactoryError, message):
                self.studio.inspect_result(artifact, log, criteria)
        make_archive(artifact, criteria)
        artifact.write_bytes(artifact.read_bytes().replace(GCODE, b"X" * len(GCODE)))
        with self.assertRaisesRegex(FactoryError, "CRC"):
            self.studio.inspect_result(artifact, log, criteria)

    def test_failure_retry_preserves_approvals_and_output(self):
        before = legacy_snapshot()
        manifest = self.manifest.read_bytes()
        self.studio.fail = "execution"
        with self.assertRaisesRegex(FactoryError, "Injected"):
            self.call("submit")
        failed = self.call("status")[0]
        self.assertEqual(failed["slicing_status"], "FAILED")
        self.assertFalse(list(self.worker.runtime.rglob("completed")))
        self.studio.fail = None
        completed = self.call("submit")[0]
        self.assertEqual(completed["slicing_status"], STATUS)
        self.assertNotEqual(failed["attempt"]["run_id"], completed["run_id"])
        self.assertFalse(completed["approved"])
        self.assertFalse(completed["verified"])
        self.assertEqual(completed["physical_print_verified"], "NO")
        self.assertEqual(self.call("submit")[0]["execution"], "REUSED")
        self.assertEqual(self.studio.calls, 2)
        self.assertEqual(manifest, self.manifest.read_bytes())
        self.assertEqual(before, legacy_snapshot())
        saved = next(self.worker.runtime.rglob(f"completed/{OUTPUT}"))
        saved.write_bytes(saved.read_bytes() + b"corrupt")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.call("verify")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.call("submit")

    def test_batch_comparison_and_goal03_link(self):
        cluster = test_render.FakeCluster()
        renderer = test_render.RenderWorker(
            self.root, kube_factory=cluster.factory, image_resolver=lambda: test_render.EXPECTED_IMAGE,
        )
        renderer.walk(PRODUCT, 1, BASE, "submit")
        results = self.call("submit", None, None)
        self.assertEqual(len(results), 12)
        self.assertEqual(len(self.call("verify", None, None)), 12)
        self.assertEqual(sum(row["render_reference"] is not None for row in results), 4)
        self.assertTrue(all(row["estimated_print_seconds"] == 123.45 for row in results))
        self.assertTrue(all(row["estimated_filament_g"] == 8.5 for row in results))
        compare = self.worker.compare(PRODUCT, 1)
        self.assertEqual(len(compare["records"]), 12)
        self.assertEqual(compare["status"], "CANDIDATES_NOT_APPROVED")
        self.assertTrue(Path(compare["csv"]).is_file())
        self.assertEqual(compare["design_approval_status"], "PENDING_DESIGN_REVIEW")
        render_path = self.root / results[0]["render_reference"]["result"]
        render_path.write_bytes(render_path.read_bytes() + b" ")
        with self.assertRaisesRegex(FactoryError, "Linked GPU result SHA-256"):
            self.call("verify")

    def test_concurrent_duplicate_and_missing_metrics(self):
        self.studio.fail = "metrics"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result()[0] for future in (pool.submit(self.call, "submit"), pool.submit(self.call, "submit"))]
        self.assertCountEqual([item["execution"] for item in results], ["GENERATED", "REUSED"])
        self.assertEqual(self.studio.calls, 1)
        self.assertTrue(all(item["estimated_print_seconds"] is None and item["estimated_filament_g"] is None for item in results))

    def test_offline_and_write_scope(self):
        work = self.root / "work"
        work.mkdir()
        sentinel = self.root / "sentinel"
        sentinel.write_text("original")
        code = '''
import errno, pathlib, socket, sys
for family in (socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(family)
    except OSError as error:
        assert error.errno == errno.EAFNOSUPPORT, error
    else:
        raise AssertionError("network allowed")
try:
    pathlib.Path(sys.argv[1]).write_text("write escaped")
except PermissionError:
    pass
else:
    raise AssertionError("write escaped")
pathlib.Path("allowed").write_text("ok")
'''
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "workers.slicing.offline", str(work), sys.executable,
             "-c", "import os; os.chdir(" + repr(str(work)) + "); exec(" + repr(code) + ")", str(sentinel)], cwd=ROOT, capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sentinel.read_text(), "original")
        self.assertEqual((work / "allowed").read_text(), "ok")
