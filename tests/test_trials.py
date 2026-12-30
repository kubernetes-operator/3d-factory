"""Goal 10 trial state, evidence binding and independent approval."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

import test_releases
from gateway.artifacts import Artifacts
from gateway.queue import GATES, PrintQueue
from gateway.registry import Registry
from gateway.releases.design import event
from gateway.review.auth import Accounts
from gateway.review.http import ReviewApp
from gateway.review.service import ReviewService
from gateway.store import Store
from gateway.trials.manager import TrialManager
from gateway.trials.quality import NUMERIC, VISUAL
from test_slicing import BASE, PRODUCT, PROFILE
from workers.cad.storage import FactoryError, directory, write_json


def photo_bytes():
    stream = BytesIO()
    Image.new("RGB", (7, 9), (72, 145, 103)).save(stream, format="PNG")
    return stream.getvalue()


class TrialTests(unittest.TestCase):
    def setUp(self):
        fixture = test_releases.ReleaseTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.root = fixture.root
        fixture.register(sliced=True, all_profiles=True)
        self.store = Store(self.root)
        self.registry = Registry(self.store)
        self.registry.register({"printer_id": "A1-04", "printer_model": "A1", "nozzle_diameter_mm": .4}, "operator")
        self.spool = self.registry.put_material("A1-04", {"ams_id": "EXTERNAL", "slot_id": "SPOOL",
            "filament_type": "PLA", "filament_color": "GREEN"}, "operator")
        artifacts = Artifacts(self.root)
        artifacts.worker = fixture.worker
        self.queue = PrintQueue(self.store, artifacts)
        self.job = self.queue.create({"design_id": PRODUCT, "design_version": 1, "sku": BASE,
            "requested_quantity": 1, "requested_filament": "PLA", "requested_color": "GREEN",
            "requested_nozzle": .4, "quality_profile": "STANDARD_020", "target_printer": "A1-04"}, "trial-test", "operator")
        draft = fixture.release()
        self.release = fixture.approve(draft)
        self.manager = TrialManager(self.root, fixture.requests, fixture.manager.assets, fixture.manager, self.queue)
        self.request = {"trial_id": "test-01", "design_id": PRODUCT, "version": 1, "sku": BASE,
                        "printer_id": "A1-04", "profile_id": PROFILE}
        self.trial = self.manager.create(self.request, "planner")
        selected = self.trial["source"]
        cad_manifest = fixture.requests.manifest(fixture.requests.load(PRODUCT)["versions"][0])
        scope = ReviewService.gui_scope(cad_manifest, BASE, {"profile_id": PROFILE,
            "sliced_3mf_sha256": selected["gcode_sha256"], "config_sha256": selected["config_sha256"]})
        gui = {"history": []}
        event(gui, "MAC_STUDIO_GUI_REVIEW", "reviewer", scope=scope, result="PASSED", studio_version="fixture", note="")
        work = directory(self.root / "var/review")
        write_json(work / "studio-gui.json", gui)
        self.ack = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0)
        self.ready_payload = {"job_id": self.job["job_id"], "print_release_id": self.release["release_id"],
                              "nozzle_mm": .4, "filament_type": "PLA", "filament_color": "GREEN",
                              "evidence": "Observed hardware and spool", "confirmed": True}

    def action(self, name, data, actor="operator"):
        return self.manager.apply(self.request["trial_id"], name, data, actor)

    def when(self, minutes):
        return (self.ack + timedelta(minutes=minutes)).isoformat()

    def passed_queue(self):
        # Simulate a future independently authorized queue, leaving the production
        # candidate flags, reservations, and stored approval records untouched.
        return patch.object(self.queue, "evaluate", return_value={"candidates": [{"printer_id": "A1-04",
            "scope": "fixture-scope", "compatible": True, "material": self.spool,
            "approvals": {gate: {"state": "APPROVED", "expires_at_epoch": 9999999999} for gate in GATES}}]})

    def start(self):
        ready = self.action("prepare", self.ready_payload)
        with self.passed_queue(), patch("gateway.trials.manager.now", return_value=self.when(0)):
            self.action("approve", {"review_sha256": ready["review_sha256"]})
            with self.assertRaisesRegex(FactoryError, "must match"):
                self.action("start", {"started_at": self.when(1), "evidence": "Wrong 3MF", "used_3mf_sha256": "0"*64})
            self.action("start", {"started_at": self.when(1), "evidence": "Observed manual start",
                                  "used_3mf_sha256": self.trial["source"]["gcode_sha256"]})

    def finish(self, result="SUCCESS"):
        self.start()
        self.action("finish", {"ended_at": self.when(10), "result": result, "filament_g": 12.6,
                               "failure": "Warping" if result == "FAILURE" else None,
                               "evidence": "Observed result"})

    def rules(self):
        return {"tolerance_mm": {key: .1 for key in NUMERIC}, "criteria": {key: "Fixture inspection standard" for key in VISUAL},
                "required_photos": ["overall"]}

    def photo(self):
        return self.action("photo", {"role": "overall", "contents": photo_bytes(),
                                     "captured_at": self.when(11), "confirmed": True})

    def inspect(self, success=True):
        values = {"x": 120 if success else 121, "y": 80, "z": 45, "wall": 2.4, "flatness": .04}
        items = {key: {"value_mm": value, "result": "FAIL" if not success and key=="x" else "PASS"}
                 for key, value in values.items()}
        items.update({key: {"result": "PASS", "measurement": "Observed criterion"} for key in VISUAL})
        return self.action("inspect", {"inspected_at": self.when(12), "items": items}, "inspector")

    def test_duplicate_identity_invalid_profile_and_unapproved_queue(self):
        self.assertEqual(self.manager.create(self.request, "planner")["state"], "DRAFT")
        with self.assertRaisesRegex(FactoryError, "already in use"):
            self.manager.create({**self.request, "profile_id": "P1S-PLA-04"}, "planner")
        with self.assertRaisesRegex(FactoryError, "Printer model"):
            self.manager.create({**self.request, "trial_id": "other", "profile_id": "P1S-PLA-04"}, "planner")
        with self.assertRaisesRegex(FactoryError, "Design revision unavailable"):
            self.manager.create({**self.request, "trial_id": "unknown-version", "version": 2}, "planner")
        ready = self.action("prepare", self.ready_payload)
        with self.assertRaisesRegex(FactoryError, "Queue approval gates"):
            self.action("approve", {"review_sha256": ready["review_sha256"]})
        self.assertEqual(self.manager.record("test-01")["state"], "READY_FOR_REVIEW")

    def test_invalid_photo_no_evidence_no_qa_and_failure_correction(self):
        self.finish()
        self.action("qa-policy", self.rules())
        with self.assertRaisesRegex(FactoryError, "requires more physical"):
            self.inspect()
        with self.assertRaisesRegex(FactoryError, "Invalid PNG or JPEG"):
            self.action("photo", {"role": "overall", "contents": b"\x89PNG\r\n\x1a\ncorrupt",
                                  "captured_at": self.when(11), "confirmed": True})
        rendered = {"sha256": hashlib.sha256(photo_bytes()).hexdigest()}
        with patch.object(self.manager.assets, "preview", return_value=(None, rendered)):
            with self.assertRaisesRegex(FactoryError, "Known render"):
                self.photo()
        self.photo()
        failed = self.inspect(False)
        self.assertEqual(failed["state"], "QA_FAILED")
        correction = self.action("correction", {"kind": "DESIGN_CHANGE_REQUEST", "cause": "Dimensional Error",
                                                 "description": "Review width tolerance"})
        self.assertEqual(correction["corrections"][0]["target_sha256"], self.trial["source"]["cad_manifest_sha256"])
        self.assertIsNone(correction["qualification"])

    def test_reported_failure_keeps_output_and_links_profile_request(self):
        self.finish("FAILURE")
        result = self.action("correction", {"kind": "PROFILE_CHANGE_REQUEST", "cause": "Warping",
                                            "description": "Review adhesion profile"})
        self.assertEqual(result["state"], "PRINT_FAILED")
        self.assertEqual(result["output"]["duration_seconds"], 540)
        self.assertEqual(result["corrections"][0]["state"], "OPEN")
        with self.assertRaisesRegex(FactoryError, "unavailable"):
            self.action("qa-policy", self.rules())

    def test_separate_qualification_immutable_evidence_and_makerworld_gate(self):
        def protected():
            with self.store.transaction() as db:
                return {t: [tuple(row) for row in db.execute(f"SELECT * FROM {t}")]
                        for t in ("jobs", "approvals", "reservations", "audit")}
        baseline = protected()
        self.finish()
        self.photo()
        self.action("qa-policy", self.rules())
        checked = self.inspect()
        self.assertEqual(checked["state"], "QA_PASSED")
        self.assertEqual(checked["qualification_status"], "NOT_QUALIFIED")
        qualified = self.action("qualify", {"qa_sha256": checked["qa_sha256"], "evidence": "Separate signoff"}, "production")
        self.assertEqual(qualified["qualification_status"], "PRODUCTION_QUALIFIED")
        draft = self.fixture.release("makerworld", {"trial_id": "test-01"})
        self.assertEqual(draft["manifest"]["trial_evidence"]["purpose"], "PRIVATE_QA_REFERENCE")
        self.assertFalse(draft["approval_active"])
        self.assertIsNone(draft["manifest"]["physical_print"])
        self.assertIn("PHYSICAL_PRINT_VERIFICATION_AND_PHOTO", draft["blockers"])
        self.assertEqual(protected(), baseline)
        path = self.manager.folder / "photos/test-01" / qualified["photos"]["overall"]["path"]
        path.write_bytes(b"mutated")
        self.assertEqual(self.manager.view(self.manager.record("test-01"))["qualification_status"], "STALE")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.fixture.op(draft, "validate")

    def test_changed_cad_invalidates_manual_approval(self):
        ready = self.action("prepare", self.ready_payload)
        with self.passed_queue():
            self.action("approve", {"review_sha256": ready["review_sha256"]})
        file = self.fixture.folder / self.fixture.requests.manifest(
            self.fixture.requests.load(PRODUCT)["versions"][0])["models"][0]["artifacts"]["STL"]["path"]
        file.write_bytes(b"changed")
        self.assertEqual(self.manager.view(self.manager.record("test-01"))["manual_approval_status"], "STALE")
        with self.passed_queue(), self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.action("start", {"started_at": self.when(1), "evidence": "Should not be recorded"})

    def test_web_viewer_cannot_write_trial_or_qualification(self):
        accounts = Accounts(self.root)
        password = "fixture-review-password"
        accounts.put("viewer", password, ["viewer"])
        service = ReviewService(self.root, self.fixture.requests, self.fixture.manager.assets, self.fixture.manager)
        app = ReviewApp(self.root, 8765, service, accounts)
        auth = "Basic " + base64.b64encode(f"viewer:{password}".encode()).decode()
        for endpoint in ("finish", "inspect", "approve", "qualify"):
            body = b'{"trial_id":"test-01","data":{}}'
            env = {"REMOTE_ADDR":"127.0.0.1","HTTP_HOST":"127.0.0.1:8765","REQUEST_METHOD":"POST","PATH_INFO":"/api/trial/"+endpoint,
                "HTTP_ORIGIN":"http://127.0.0.1:8765","HTTP_X_FACTORY_REVIEW":"1","CONTENT_TYPE":"application/json",
                "CONTENT_LENGTH":str(len(body)),"HTTP_AUTHORIZATION":auth,"wsgi.input":BytesIO(body)}
            status = []
            b"".join(app(env, lambda code, headers: status.append(code)))
            self.assertEqual(status, ["403 Forbidden"])
        self.assertEqual(self.manager.record("test-01")["state"], "DRAFT")
