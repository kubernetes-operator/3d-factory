"""Goal 08 workflow tests with isolated CAD, Studio and CUDA fixtures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from gateway.releases.assets import Assets, CORE, PACKAGE_RELS, PACKAGE_TYPES, archive_kind
from gateway.releases.design import Requests
from gateway.releases.manager import ReleaseManager
from test_render import EXPECTED_IMAGE, FakeCluster, make_registered_fixture
from test_slicing import BASE, PRODUCT, PROFILE, FakeStudio
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, json_bytes, read_json, sha256, write_json
from workers.render.worker import RenderWorker
from workers.slicing.worker import SlicingWorker


KOREAN = "뚜껑 없는 직사각형 상자, 가로 120mm, 세로 80mm, 높이 45mm, 벽 2.4mm, 바닥 2.4mm, 재질 PLA, 용도: 소품 정리"


TYPES = f'<Types xmlns="{PACKAGE_TYPES.split("}")[0][1:]}"/>'
RELS = f'<Relationships xmlns="{PACKAGE_RELS.split("}")[0][1:]}"/>'
MODEL = (f'<model xmlns="{CORE[1:-1]}"><resources><object id="1"><mesh/></object></resources>'
         '<build><item objectid="1"/></build></model>')


def archive(path, gcode=False):
    with ZipFile(path, "w") as bundle:
        bundle.writestr("[Content_Types].xml", TYPES)
        bundle.writestr("_rels/.rels", RELS)
        bundle.writestr("3D/3dmodel.model", MODEL)
        bundle.writestr("Metadata/project_settings.config", json_bytes({
            "printer_model": "Bambu Lab A1", "nozzle_diameter": ["0.4"], "filament_type": ["PLA"],
        }))
        if gcode:
            bundle.writestr("Metadata/plate_1.gcode", "G1 X0")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT / "var/verification")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.requests = Requests(self.root)
        self.worker = SlicingWorker(self.root, FakeStudio())
        self.manager = ReleaseManager(self.root, self.requests, Assets(self.root, self.worker))

    def register(self, approved=True, sliced=False, gpu=False, all_profiles=False):
        self.folder, self.manifest = make_registered_fixture(self.requests.cad)
        raw = (self.requests.cad.inbox / "design.json").read_text()
        self.requests.request(PRODUCT, raw, source="design.json")
        self.assertEqual(self.requests.parse(PRODUCT, 1)["state"], "VALIDATED")
        self.assertEqual(self.requests.generate(PRODUCT, 1)["state"], "GENERATED")
        self.assertEqual(self.requests.generate(PRODUCT, 1)["state"], "GENERATED")
        self.review = self.requests.review(PRODUCT, 1, "designer")
        self.assertEqual(len(self.review["models"]), 3)
        if approved:
            self.requests.approve(PRODUCT, 1, "designer", self.review["review_sha256"])
        if gpu:
            renderer = RenderWorker(self.root, kube_factory=FakeCluster().factory,
                                    image_resolver=lambda: EXPECTED_IMAGE)
            renderer.walk(PRODUCT, 1, BASE, "submit")
        if sliced:
            # Supply the same archive structure as the real Studio container.
            from test_slicing import make_archive
            from zipfile import ZIP_STORED

            def studio_archive(path, profile, fail):
                original = path.with_name("fixture.3mf")
                make_archive(original, profile, fail)
                with ZipFile(original) as source, ZipFile(path, "w", ZIP_STORED) as target:
                    for name in source.namelist():
                        target.writestr(name, source.read(name) if name != "3D/3dmodel.model" else
                                        f'<model xmlns="{CORE[1:-1]}"/>')
                    target.writestr("[Content_Types].xml", TYPES)
                    target.writestr("_rels/.rels", RELS)

            with patch("test_slicing.make_archive", studio_archive):
                self.worker.walk(PRODUCT, 1, BASE, None if all_profiles else PROFILE, action="submit")

    def release(self, kind="print", settings=None):
        if settings is None:
            settings = {"profile_id": PROFILE} if kind == "print" else {}
        return self.manager.create(kind, PRODUCT, 1, BASE, settings, "operator")

    def op(self, release, action, reviewed=None, url=None):
        return self.manager.operate(release["manifest"]["kind"], release["release_id"], action,
                                    "operator", reviewed, url)

    def approve(self, release):
        return self.op(release, "approve", self.op(release, "preview")["review_sha256"])

    def publish_settings(self):
        inbox = self.requests.cad.inbox
        project, photo = inbox / "studio.3mf", inbox / "photo.jpg"
        archive(project)
        photo.write_bytes(b"\xff\xd8\xff" + b"synthetic photo evidence" + b"\xff\xd9")
        model = read_json(self.manifest)["models"][0]
        return {"title": "Desk box", "description_ko": "책상 정리 상자", "description_en": "Desk box",
                "category": "Storage", "tags": ["desk"], "assembly": "Single part", "printing": "Review plate",
                "license": "CC BY", "origin": "ORIGINAL", "attribution": "Fixture designer",
                "public_files": ["model.stl", "project.3mf", "physical-print.jpg"],
                "project": {"file": project.name, "sha256": sha256(project), "checked_by": "reviewer",
                            "studio_version": "02.09.01.70", "evidence": "Mock Studio check", "printer_model": "A1",
                            "filament_type": "PLA", "nozzle_diameter": 0.4,
                            "stl_sha256": model["artifacts"]["STL"]["sha256"]},
                "physical_print": {"photo": photo.name, "photo_sha256": sha256(photo),
                                   "project_sha256": sha256(project), "verified_by": "reviewer",
                                   "evidence": "Mock physical result"}}

    def test_korean_and_missing_or_unsupported(self):
        self.requests.request("KR-BOX", KOREAN)
        record = self.requests.parse("KR-BOX", 1)
        self.assertEqual(record["raw"], KOREAN)
        self.assertEqual(record["state"], "VALIDATED")
        self.assertEqual(record["specification"]["bottom_mm"], 2.4)
        self.requests.request("UNKNOWN-BOX", KOREAN.replace("높이 45mm", "높이 미정") + ", 손잡이 추가")
        record = self.requests.parse("UNKNOWN-BOX", 1)
        self.assertEqual(record["state"], "NEEDS_INPUT")
        self.assertIn("height_mm", record["missing"])
        self.assertIn("unresolved_conditions", record["missing"])
        self.requests.request("ROUND-BOX", "원통형 상자")
        self.assertEqual(self.requests.parse("ROUND-BOX", 1)["state"], "REJECTED")
        with self.assertRaises(FactoryError):
            self.requests.generate("ROUND-BOX", 1)

    def test_revision_and_structured_variations(self):
        self.requests.request("KR-BOX", KOREAN)
        self.requests.parse("KR-BOX", 1)
        raw = "기본은 더 넓게 만들고 강화형도 요청"
        self.requests.request("KR-BOX", raw, previous=1)
        result = self.requests.parse("KR-BOX", 2, {
            "width_mm": 140, "variations": [{"variation_id": "THICK", "wall_mm": 3.2}],
        })
        self.assertEqual(result["state"], "VALIDATED")
        self.assertEqual(result["specification"]["variations"][0]["variation_id"], "THICK")
        self.assertEqual(self.requests.load("KR-BOX")["versions"][0]["specification"]["width_mm"], 120)
        self.assertEqual(self.requests.request("KR-BOX", raw, previous=1)["version"], 2)
        with self.assertRaises(FactoryError):
            self.requests.request("KR-BOX", "edit", previous=1)
        self.requests.request("KR-BOX", "가로 140mm", previous=2)
        self.assertEqual(self.requests.parse("KR-BOX", 3)["reason"], "DUPLICATE_SPECIFICATION")

    def test_changed_inbox_is_never_registered_and_retry_recovers(self):
        original = read_json(ROOT / "examples/mac-open-top-box/design.json")
        original.update(design_id="INTAKE-BOX", metadata={"material": "PLA", "function": "소품 보관"})
        file = self.requests.cad.inbox / "intake.json"
        write_json(file, original)
        self.requests.request("INTAKE-BOX", file.read_text(), source=file.name)
        self.assertEqual(self.requests.parse("INTAKE-BOX", 1)["state"], "VALIDATED")
        write_json(file, {**original, "width_mm": 125})
        with self.assertRaisesRegex(FactoryError, "differs from the requested specification"):
            self.requests.generate("INTAKE-BOX", 1)
        self.assertFalse((self.requests.cad.registry / "INTAKE-BOX").exists())
        self.assertEqual(self.requests.load("INTAKE-BOX")["versions"][0]["state"], "VALIDATED")
        write_json(file, original)
        with patch.object(self.requests.cad, "generate", side_effect=FactoryError("injected CAD error")):
            with self.assertRaisesRegex(FactoryError, "injected CAD error"):
                self.requests.generate("INTAKE-BOX", 1)
        self.assertEqual(self.requests.cad.receipt("INTAKE-BOX", 1)["submission"], original)
        self.assertEqual(self.requests.load("INTAKE-BOX")["versions"][0]["state"], "VALIDATED")

    def test_slices_gpu_and_design_approval_gate(self):
        self.register(approved=False, sliced=True, gpu=True)
        printed = self.release()
        listing = self.release("makerworld")
        files = printed["manifest"]["files"]
        self.assertEqual(files["model.step"]["role"], "ORIGINAL_STEP")
        self.assertEqual(files["model.stl"]["role"], "VERIFIED_STL")
        self.assertEqual(files[f"{PROFILE}.gcode.3mf"]["role"], "SLICED_GCODE_3MF")
        self.assertEqual(listing["manifest"]["files"]["preview.png"]["role"], "GPU_RENDER")
        self.assertGreater(printed["manifest"]["slicing_profiles"][0]["estimated_print_seconds"], 0)
        self.assertEqual(printed["manifest"]["project_3mf"]["state"], "BLOCKED")
        for draft in (printed, listing):
            self.assertIn("DESIGN_APPROVAL", draft["blockers"])
            with self.assertRaises(FactoryError):
                self.op(draft, "package")

    def test_four_candidates_and_hash_bound_print_review_files(self):
        self.register(approved=False, sliced=True, all_profiles=True)
        printed = self.release()
        listing = self.release("makerworld", self.publish_settings() | {"physical_print": None,
                                                                       "public_files": None, "license": None})
        self.assertEqual(printed["release_id"], self.release()["release_id"])
        files = printed["manifest"]["files"]
        self.assertEqual(files["preview.png"]["role"], "CAD_RENDER")
        self.assertEqual(files["model.blend"]["role"], "BLENDER_SCENE")
        self.assertEqual(sum(item["role"] == "SLICED_GCODE_3MF" for item in files.values()), 4)
        package = self.manager.location("print", printed["release_id"])
        summary = package / "print-profile-summary.json"
        evidence = read_json(summary)
        self.assertEqual({row["printer_model"] for row in evidence["profiles"]}, {"A1", "P1S", "P2S", "X2D"})
        self.assertEqual(evidence["actual_installed_nozzle"], "UNKNOWN")
        self.assertEqual(evidence["actual_loaded_filament"], "UNKNOWN")
        self.assertEqual(files[summary.name]["sha256"], sha256(summary))
        self.assertIn("PHYSICAL_PRINT_VERIFICATION_AND_PHOTO", listing["blockers"])
        self.assertNotIn("model.step", listing["manifest"]["files"])
        self.assertEqual(listing["manifest"]["files"]["project.3mf"]["role"], "BAMBU_STUDIO_PROJECT_3MF")
        summary.write_text("tampered")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.op(printed, "validate")

    def test_publication_and_print_approval_are_independent(self):
        self.register(sliced=True)
        public = self.release("makerworld", self.publish_settings())
        self.assertEqual(public["readiness"], "READY")
        self.assertEqual(self.approve(public)["state"], "PUBLICATION_APPROVED")
        shown = self.op(public, "handoff")
        with ZipFile(self.root / shown["path"]) as bundle:
            self.assertEqual(set(bundle.namelist()),
                             {"manifest.json", "model.stl", "project.3mf", "physical-print.jpg"})
        self.assertEqual(self.op(public, "record-publication", url="https://makerworld.com/en/models/12-desk-box")
                         ["state"], "PUBLISHED")
        with self.assertRaises(FactoryError):
            self.op(public, "record-publication", url="https://makerworld.com.evil.test/en/models/12")
        print_release = self.release()
        with self.assertRaises(FactoryError):
            self.op(print_release, "package")
        self.assertEqual(self.approve(print_release)["state"], "PRINT_RELEASE_APPROVED")
        handoff = self.op(print_release, "package")
        self.assertEqual(handoff, self.op(print_release, "package"))
        self.assertEqual(handoff["sha256"], sha256(self.root / handoff["path"]))

    def test_license_photo_and_distinct_3mf_types(self):
        self.register(sliced=True)
        settings = self.publish_settings()
        settings["license"] = None
        draft = self.release("makerworld", settings)
        self.assertIn("license", draft["blockers"])
        with self.assertRaises(FactoryError):
            self.approve(draft)
        studio = self.requests.cad.inbox / "studio.3mf"
        self.assertEqual(archive_kind(studio), "BAMBU_STUDIO_PROJECT_3MF")
        archive(studio, gcode=True)
        self.assertEqual(archive_kind(studio), "SLICED_GCODE_3MF")
        with self.assertRaisesRegex(FactoryError, "cannot be supplied"):
            self.release("makerworld", settings)
        settings = self.publish_settings()
        model = read_json(self.manifest)["models"][0]
        target = self.requests.cad.inbox / "fake.png"
        target.write_bytes((self.folder / model["artifacts"]["PNG"]["path"]).read_bytes())
        settings["physical_print"].update(photo=target.name, photo_sha256=sha256(target))
        with self.assertRaisesRegex(FactoryError, "known render"):
            self.release("makerworld", settings)

    def test_revoke_audit_and_changed_bytes(self):
        self.register(sliced=True)
        draft = self.release()
        approved = self.approve(draft)
        self.op(approved, "revoke")
        self.assertEqual(self.op(draft, "history")["history"][-1]["action"], "REVOKED")
        with self.assertRaises(FactoryError):
            self.op(draft, "package")
        self.approve(draft)
        self.requests.approve(PRODUCT, 1, "designer", None, revoke=True)
        self.requests.approve(PRODUCT, 1, "designer", self.review["review_sha256"])
        with self.assertRaises(FactoryError):
            self.op(draft, "package")
        self.approve(draft)
        snapshot = self.manager.location("print", draft["release_id"]) / "model.stl"
        snapshot.write_bytes(b"replaced")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.op(draft, "package")
        self.assertEqual(self.op(draft, "history")["history"][-1]["actor"], "operator")

    def test_superseded_design_cannot_handoff(self):
        self.register(sliced=True)
        draft = self.release()
        self.approve(draft)
        self.requests.request(PRODUCT, "가로 130mm", previous=1)
        with self.assertRaises(FactoryError):
            self.op(draft, "package")

    def test_atomic_retry_and_concurrent_duplicate(self):
        self.register(sliced=True)
        original = self.manager.collect

        def interrupt(*args):
            original(*args)
            raise OSError("injected failure")

        with patch.object(self.manager, "collect", side_effect=interrupt), self.assertRaises(OSError):
            self.release()
        with ThreadPoolExecutor(max_workers=2) as workers:
            one, two = workers.map(lambda _: self.release(), range(2))
        self.assertEqual(one["release_id"], two["release_id"])
        self.assertEqual(len(self.op(one, "history")["history"]), 1)
        self.approve(one)
        with patch.object(self.manager, "check_archive", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.op(one, "package")
        self.assertTrue((self.root / self.op(one, "package")["path"]).is_file())


if __name__ == "__main__":
    unittest.main()
