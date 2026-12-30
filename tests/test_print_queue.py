"""Offline fleet, transactional queue and mock-only approval regressions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_design import legacy_snapshot
from test_render import make_registered_fixture
from test_slicing import FakeStudio
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, read_json, write_json
from workers.slicing.worker import SlicingWorker
from gateway.artifacts import Artifacts
from gateway.interface import MockArtifacts, MockGateway, mock_demo, mock_request, mock_setup, offline_status
from gateway.queue import GATES, PrintQueue
from gateway.registry import MODELS, Registry, UNKNOWN
from gateway.store import Store


class QueueTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / "var/verification"
        parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root, mock=True)
        self.registry = mock_setup(self.store)
        self.current = 1000
        self.queue = PrintQueue(self.store, MockArtifacts(), lambda: self.current)
        self.gateway = MockGateway(self.queue)

    def job(self, quantity=1, **changes):
        request = {**mock_request(quantity), **changes}
        key = f"request-{quantity}-{len(self.queue.get())}"
        return self.queue.create(request, key, "tester")["job_id"]

    def approve(self, job, gate, printer="MOCK-A1", **kw):
        role = GATES[gate]
        text = "Bed inspected and clear" if gate == "BED_READY_CONFIRMED" else "Synthetic review verified"
        return self.queue.approve(job, printer, gate, f"test-{role}", role, text, **kw)

    def approve_all(self, job, printer="MOCK-A1", **kw):
        for gate in GATES:
            self.approve(job, gate, printer, **kw)

    def reasons(self, job, printer="MOCK-A1"):
        return next(row["reasons"] for row in self.queue.evaluate(job)["candidates"] if row["printer_id"] == printer)

    def material(self, **changes):
        existing = self.registry.materials("MOCK-A1")[0]
        fields = {k: v for k, v in existing.items() if k not in {"observation_id", "printer_id", "last_updated_at"}}
        return self.registry.put_material("MOCK-A1", {**fields, **changes}, "tester")

    def update(self, **changes):
        self.registry.update("MOCK-A1", changes, "tester")
        self.registry.update("MOCK-A1", {}, "tester", verify=True)

    def test_eleven_unknown_examples_and_duplicate_device_refs(self):
        registry = Registry(Store(self.root))
        examples = registry.seed()
        self.assertEqual(len(examples), 11)
        self.assertEqual(Counter(p["printer_model"] for p in examples), MODELS)
        self.assertEqual(registry.seed(), examples)
        self.assertTrue(all(p[k] == UNKNOWN for p in examples for k in (
            "device_serial_ref", "ip_address", "firmware_version", "nozzle_diameter_mm", "ams_slots", "last_seen_at",
        )))
        with self.assertRaisesRegex(FactoryError, "already registered"):
            registry.register({"printer_id": "A1-01", "printer_model": "A1"}, "tester")
        registry.update("A1-01", {"device_serial_ref": "ref:fixture-A"}, "tester")
        with self.assertRaisesRegex(FactoryError, "already registered"):
            registry.update("A1-02", {"device_serial_ref": "ref:fixture-A"}, "tester")

    def test_material_product_cannot_reuse_another_preset_of_the_same_family(self):
        job = self.job(requested_filament_product="PLA Pure")
        self.assertIn("FILAMENT_PRODUCT_PRESET_MISMATCH", self.reasons(job))
        self.assertIsNone(self.queue.evaluate(job)["recommended"])

    def test_hardware_and_spool_blockers(self):
        job = self.job()
        self.assertEqual(self.queue.evaluate(job)["recommended"], "MOCK-A1")
        for change, expected in (
            ({"nozzle_diameter_mm": 0.6}, "NOZZLE_DIAMETER_MISMATCH_OR_UNKNOWN"),
            ({"nozzle_material": "BRASS"}, "NOZZLE_MATERIAL_MISMATCH_OR_UNKNOWN"),
            ({"build_volume_mm": [100, 250, 250]}, "BUILD_VOLUME_EXCEEDED"),
            ({"printer_status": "BUSY"}, "PRINTER_NOT_IDLE"),
            ({"connection_status": "OFFLINE"}, "CONNECTION_UNCONFIRMED"),
        ):
            with self.subTest(expected=expected):
                key = next(iter(change))
                old = self.registry.show("MOCK-A1")[key]
                self.update(**change)
                self.assertIn(expected, self.reasons(job))
                self.update(**{key: old})
        for change, expected in (
            ({"filament_type": "PETG"}, "FILAMENT_PROFILE_MISMATCH_OR_UNKNOWN"),
            ({"filament_profile_id": "OTHER"}, "FILAMENT_PROFILE_MISMATCH_OR_UNKNOWN"),
            ({"filament_color": "BLACK"}, "COLOR_MISMATCH_OR_UNKNOWN"),
            ({"estimated_remaining_g": UNKNOWN, "remaining_is_verified": False}, "REMAINING_MATERIAL_UNCONFIRMED"),
            ({"estimated_remaining_g": 1}, "INSUFFICIENT_MATERIAL"),
        ):
            with self.subTest(expected=expected):
                before = self.registry.materials("MOCK-A1")[0]
                self.material(**change)
                self.assertIn(expected, self.reasons(job))
                self.material(**{key: before[key] for key in change})

    def test_ams_and_external_spool_and_model_mapping(self):
        job = self.job()
        self.material(estimated_remaining_g=0)
        with self.assertRaisesRegex(FactoryError, "not been recorded"):
            self.material(ams_id="AMS-1", slot_id="01")
        self.update(ams_attached=True, ams_slots=[{"ams_id": "AMS-1", "slot_id": "01"}])
        self.material(ams_id="AMS-1", slot_id="01", estimated_remaining_g=50)
        row = self.queue.evaluate(job)["candidates"][0]
        self.assertEqual(row["material"]["ams_id"], "AMS-1")
        self.registry.register({"printer_id": "MOCK-P1S", "printer_model": "P1S"}, "tester")
        self.assertIn("PRINTER_MODEL_MISMATCH", self.reasons(job, "MOCK-P1S"))
        self.update(ams_attached=False, ams_slots=[])
        self.assertIn("SPOOL_LOCATION_UNCONFIRMED", self.reasons(job))

    def test_ranking_observation_and_no_reservation_on_match(self):
        job = self.job()
        mock_setup(self.store, "MOCK-SECOND")
        self.registry.update("MOCK-A1", {"reserved_work_seconds": 40}, "tester", verify=True)
        self.assertEqual(self.queue.evaluate(job, persist=False)["recommended"], "MOCK-SECOND")
        self.registry.update("MOCK-A1", {"reserved_work_seconds": 0, "utilization_ratio": 0.1}, "tester", verify=True)
        self.assertEqual(self.queue.evaluate(job)["recommended"], "MOCK-A1")
        self.assertIsNone(self.queue.get(job)["reservation"])

    def test_idempotency_concurrency_and_cancel(self):
        with ThreadPoolExecutor(2) as pool:
            def create(_):
                return self.queue.create(mock_request(), "same-key", "tester")
            jobs = list(pool.map(create, range(2)))
        job = jobs[0]["job_id"]
        self.assertEqual(jobs[1]["job_id"], job)
        with self.assertRaisesRegex(FactoryError, "conflicts"):
            self.queue.create(mock_request(2), "same-key", "tester")
        with self.assertRaisesRegex(FactoryError, "Duplicate"):
            self.queue.create(mock_request(), "different-key", "tester")
        self.assertEqual(self.queue.cancel(job, "tester")["job_status"], "CANCELLED")
        again = self.queue.create(mock_request(), "new-after-cancel", "tester")
        self.assertNotEqual(again["job_id"], job)
        self.assertEqual([e["action"] for e in self.queue.history(job)], ["JOB_CREATED", "JOB_CANCELLED"])

    def test_approval_role_revocation_expiry_and_changed_inventory(self):
        job = self.job()
        with self.assertRaisesRegex(FactoryError, "permitted role"):
            self.queue.approve(job, "MOCK-A1", "BED_READY_CONFIRMED", "test-qa", "qa", "wrong role")
        with self.assertRaisesRegex(FactoryError, "blocked OPERATOR_APPROVED"):
            self.approve(job, "OPERATOR_APPROVED")
        self.approve_all(job, ttl=10)
        self.assertTrue(self.approve(job, "BED_READY_CONFIRMED")["duplicate"])
        self.assertEqual(self.gateway.reserve(job, "MOCK-A1")["job_status"], "RESERVED_MOCK")
        self.approve(job, "BED_READY_CONFIRMED", revoke=True)
        self.assertIsNone(self.queue.get(job)["reservation"])
        self.assertEqual(self.queue.evaluate(job)["candidates"][0]["approvals"]["BED_READY_CONFIRMED"]["state"], "REVOKED")
        self.approve(job, "BED_READY_CONFIRMED", ttl=10)
        self.gateway.reserve(job, "MOCK-A1")
        self.current += 11
        self.assertIsNone(self.queue.get(job)["reservation"])
        self.assertEqual(self.queue.evaluate(job)["candidates"][0]["approvals"]["BED_READY_CONFIRMED"]["state"], "EXPIRED")
        self.approve_all(job)
        self.gateway.reserve(job, "MOCK-A1")
        self.material(filament_color="BLUE")
        self.material(filament_color="WHITE")
        evaluated = self.queue.evaluate(job)
        self.assertEqual(evaluated["candidates"][0]["approvals"]["MATERIAL_CONFIRMED"]["state"], "STALE")
        self.assertIsNone(self.queue.get(job)["reservation"])
        self.assertEqual(self.gateway.status()["external_transmissions"], 0)

    def test_concurrent_reservation_and_restart(self):
        jobs = [self.job(q) for q in (1, 2)]
        for job in jobs:
            self.approve_all(job)
        with ThreadPoolExecutor(2) as pool:
            def reserve(job):
                try:
                    return self.gateway.reserve(job, "MOCK-A1")["job_id"]
                except FactoryError:
                    return None
            results = list(pool.map(reserve, jobs))
        winner, = [result for result in results if result]
        other, = [job for job in jobs if job != winner]
        self.assertIn("PRINTER_RESERVED", self.reasons(other))
        reopened = PrintQueue(Store(self.root, mock=True), MockArtifacts(), lambda: self.current)
        self.assertEqual(reopened.get(winner)["job_status"], "RESERVED_MOCK")
        self.assertEqual(sum(e["action"] == "MOCK_RESERVED" for e in reopened.history(winner)), 1)
        self.assertEqual(offline_status()["external_transmissions"], 0)

    def test_uncommitted_crash_rolls_back_and_audit_is_append_only(self):
        job = self.job()
        code = """import os, sqlite3, sys
conn=sqlite3.connect(sys.argv[1])
conn.execute('BEGIN IMMEDIATE')
conn.execute("UPDATE jobs SET status='CANCELLED'")
conn.execute("INSERT INTO audit(at,entity,action,actor,body) VALUES('now','x','x','x','{}')")
os._exit(23)
"""
        result = subprocess.run([sys.executable, "-B", "-c", code, str(self.store.path)], check=False)
        self.assertEqual(result.returncode, 23)
        reopened = PrintQueue(Store(self.root, mock=True), MockArtifacts())
        self.assertEqual(reopened.get(job)["job_status"], "PENDING_REVIEW")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            with self.store.transaction(write=True) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertFalse(db.execute("SELECT 1 FROM audit WHERE entity='x'").fetchone())
                db.execute("DELETE FROM audit")

    def test_mock_flow_never_constructs_a_socket(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected transport")) as sockets:
            result = mock_demo()
            sockets.assert_not_called()
        self.assertEqual(result["job"]["job_status"], "RESERVED_MOCK")
        self.assertEqual(result["external_transmissions"], 0)
        self.assertFalse(result["job"]["dispatch_allowed"])

    def test_verified_candidates_bind_design_hash_and_block_real_reservation(self):
        before = legacy_snapshot()
        self.addCleanup(lambda: self.assertEqual(legacy_snapshot(), before))
        slicer = SlicingWorker(self.root, FakeStudio())
        revision, manifest = make_registered_fixture(slicer.designs)
        product = "MAC-DESK-BOX"
        sku = f"{product}-V1-BASE"
        slicer.walk(product, 1, action="submit")
        slicer.compare(product, 1)
        store = Store(self.root)
        Registry(store).seed()
        queue = PrintQueue(store, Artifacts(self.root))
        request = {**mock_request(), "design_id": product, "sku": sku}
        job = queue.create(request, "candidate-job", "tester")
        self.assertEqual(len(job["sliced_3mf_sha256"]), 4)
        self.assertIsNotNone(job["production_comparison"])
        assessment = queue.evaluate(job["job_id"])
        for row in assessment["candidates"]:
            self.assertIn("PROFILE_UNAPPROVED", row["reasons"])
            model = row["printer_id"].split("-")[0]
            self.assertEqual(row["profile"]["profile_id"], f"{model}-PLA-04")
        self.assertIsNone(assessment["recommended"])
        with self.assertRaisesRegex(FactoryError, "blocked PROFILE_APPROVED"):
            queue.approve(job["job_id"], "A1-01", "PROFILE_APPROVED", "qa-1", "profile_reviewer", "test")
        with self.assertRaisesRegex(FactoryError, "isolated mock"):
            queue.reserve_mock(job["job_id"], "A1-01")
        path = next(p for p in slicer.runtime.rglob("completed/candidate.gcode.3mf") if sku in p.parts)
        data = path.read_bytes()
        path.write_bytes(data + b"tampered")
        self.assertIn("SHA-256", queue.evaluate(job["job_id"])["artifact_error"])
        path.write_bytes(data)
        original = read_json(manifest)
        original["run"]["completed_at"] = "2026-11-18T00:00:02Z"
        write_json(manifest, original)
        self.assertIn("match", queue.evaluate(job["job_id"])["artifact_error"])
