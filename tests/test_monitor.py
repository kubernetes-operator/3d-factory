"""Tracking, strict read-only transport and queue regressions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
from threading import Event
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from gateway.artifacts import Artifacts
from gateway.interface import mock_request
from gateway.monitor.transport import CAPABILITIES, LiveTransport, MockTransport, TransportError
from gateway.monitor.worker import Monitor
from gateway.queue import PrintQueue
from gateway.registry import MODELS, Registry, UNKNOWN
from gateway.store import Store, history
from test_render import make_registered_fixture
from test_slicing import FakeStudio
from workers.cad.design import ROOT
from workers.cad.storage import write_json
from workers.slicing.worker import SlicingWorker


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT / "var/verification")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root, mock=True)
        self.registry = Registry(self.store)
        self.registry.seed()
        self.clock = 1000.0
        self.transport = MockTransport()
        self.delays = []
        self.monitor = Monitor(self.store, self.transport, lambda: self.clock, self.delays.append, ttl=15)

    def events(self, key="A1-01"):
        with self.store.transaction() as db:
            return history(db, key)

    def test_eleven_registered_aliases_and_model_capabilities(self):
        devices = self.monitor.devices()
        self.assertEqual(Counter(d["printer_model"] for d in devices), MODELS)
        results = self.transport.discover(devices + devices)
        self.assertEqual(len(results), 11)
        self.assertEqual(set(CAPABILITIES), set(MODELS))
        self.assertEqual(CAPABILITIES["X2D"]["toolheads"], "DUAL")
        for device in devices:
            data = self.monitor.collect(device["printer_id"])
            self.assertEqual(data["state"], "FRESH")
            self.assertEqual(data["data_source"], "MOCK")
            self.assertEqual(data["capabilities"]["toolheads"], CAPABILITIES[device["printer_model"]]["toolheads"])
            self.assertIs(data["ams_attached"], False)
            self.assertEqual(data["ams_slots"], [])
            for field in ("nozzle_diameter", "nozzle_material", "filament_type", "filament_remaining_g", "bed_ready"):
                self.assertEqual(data[field], UNKNOWN)

    def test_missing_ip_and_nonpilot_never_connect(self):
        transport = LiveTransport(self.root)
        store = Store(self.root)
        registry = Registry(store)
        registry.seed()
        with patch("http.client.HTTPSConnection") as client:
            self.assertEqual(transport.preflight(registry.show("A1-01"))["reason"], "MISSING_REGISTERED_DEVICE_ADDRESS")
            monitor = Monitor(store, transport)
            result = monitor.collect("A1-01")
            self.assertEqual(result["state"], "BLOCKED")
            self.assertEqual(result["data_source"], UNKNOWN)
            self.assertEqual(transport.preflight(registry.show("P1S-01"))["state"], "UNSUPPORTED")
            client.assert_not_called()

    def test_reconnection_timeout_offline_and_stale(self):
        first = self.monitor.collect("A1-01")
        self.clock += 15
        stale = self.monitor.current("A1-01")
        self.assertEqual(stale["state"], "STALE")
        self.assertEqual(stale["printer_status"], UNKNOWN)
        self.monitor.current("A1-01")
        self.assertEqual(sum(e["body"].get("to") == "STALE" for e in self.events()), 1)
        with patch.object(self.transport, "connect", side_effect=TransportError("NETWORK_TIMEOUT", "OFFLINE", True)) as conn:
            failed = self.monitor.collect("A1-01")
            self.assertEqual(conn.call_count, 3)
            self.assertEqual(self.delays, [1, 2])
            self.assertEqual(failed["connection_status"], "OFFLINE")
            self.assertEqual(failed["last_success_at"], first["last_success_at"])
            self.assertEqual(self.monitor.collect("A1-01")["collection"], "BACKOFF")
            self.assertEqual(conn.call_count, 3)
        self.clock += 9
        self.assertEqual(self.monitor.collect("A1-01")["state"], "FRESH")
        self.assertEqual(self.monitor.disconnect("A1-01")["state"], UNKNOWN)

    def test_manual_conflict_and_device_identity_change(self):
        self.registry.update("A1-01", {"ams_attached": True, "firmware_version": "09.00.00"}, "local")
        reading = self.monitor.collect("A1-01")
        self.assertEqual(reading["conflicts"], ["ams_attached", "firmware_version"])
        self.assertEqual(reading["field_sources"]["firmware_version"], "MOCK")
        self.assertEqual(self.registry.show("A1-01")["firmware_version"], "09.00.00")
        self.registry.update("A1-01", {"display_name": "updated"}, "local")
        self.assertEqual(self.monitor.current("A1-01")["state"], "STALE")
        with patch.object(self.transport, "get_identity", return_value={"printer_model": "X2D"}):
            self.assertEqual(self.monitor.collect("A1-01")["reason"], "IDENTITY_MISMATCH")

    def test_duplicate_collection_lock(self):
        started, unblock = Event(), Event()
        original = self.transport.connect
        def delayed(device):
            started.set()
            if not unblock.wait(5):
                raise AssertionError("test worker blocked")
            return original(device)
        with patch.object(self.transport, "connect", side_effect=delayed) as call, ThreadPoolExecutor() as pool:
            later = pool.submit(self.monitor.collect, "A1-01")
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.monitor.collect("A1-01")["collection"], "IN_PROGRESS")
            finally:
                unblock.set()
            self.assertEqual(later.result()["state"], "FRESH")
            call.assert_called_once()

    def live_fixture(self):
        store = Store(self.root)
        registry = Registry(store)
        registry.seed()
        registry.update("A1-01", {"ip_address": "192.0.2.10", "device_serial_ref": "ref:mock-a1"}, "local")
        transport = LiveTransport(self.root)
        transport.secrets.mkdir(parents=True)
        secret = transport.secrets / "relay-token"
        secret.write_text("ASSEMBLY_SECRET")
        secret.chmod(0o600)
        write_json(transport.config, {"A1-01": {
            "approved": True, "kind": "HTTPS_TELEMETRY_RELAY_V1", "device_address": "192.0.2.10",
            "device_serial_ref": "ref:mock-a1", "url": "https://mock.invalid/status/a1",
            "secret_ref": "relay-token",
        }})
        return store, registry, transport

    def test_https_get_only_tls_and_no_secret_exposure(self):
        store, registry, transport = self.live_fixture()
        monitor = Monitor(store, transport, lambda: self.clock, self.delays.append)
        response = Mock(status=200)
        response.read.return_value = json.dumps({
            "schema_version": 1,
            "identity": {"printer_id": "A1-01", "printer_model": "A1", "device_serial_ref": "ref:mock-a1",
                         "firmware_version": "01.07.00.00", "serial": "ASSEMBLY_SECRET"},
            "status": {"connection_status": "ONLINE", "printer_status": "PRINTING", "current_job": "ASSEMBLY_SECRET",
                       "observed_at": datetime.fromtimestamp(self.clock, timezone.utc).isoformat()},
            "materials": {"filament_type": "PLA", "filament_remaining_g": 100}, "capabilities": {"status": True},
        }).encode()
        with patch("http.client.HTTPSConnection") as make_client:
            client = make_client.return_value
            client.getresponse.return_value = response
            result = monitor.collect("A1-01")
            self.assertEqual(result["state"], "FRESH")
            self.assertEqual(result["current_job"], "ACTIVE_REDACTED")
            self.assertEqual(result["filament_remaining_g"], UNKNOWN)
            client.request.assert_called_once()
            self.assertEqual(client.request.call_args.args, ("GET", "/status/a1"))
            tls = make_client.call_args.kwargs["context"]
            self.assertTrue(tls.check_hostname)
            self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
            self.assertNotIn("ASSEMBLY_SECRET", json.dumps(result))
            response.status = 401
            result = monitor.collect("A1-01")
            self.assertEqual(result["reason"], "AUTHENTICATION_FAILED")
            self.assertEqual(result["printer_status"], UNKNOWN)
            response.status = 302
            result = monitor.collect("A1-01")
            self.assertEqual(result["state"], "UNSUPPORTED")
            self.assertEqual(client.request.call_count, 3)
            client.request.side_effect = OSError("ASSEMBLY_SECRET")
            self.assertEqual(monitor.collect("A1-01")["state"], "OFFLINE")
        with store.transaction() as db:
            self.assertNotIn("ASSEMBLY_SECRET", json.dumps(history(db, "A1-01")))
        (transport.secrets / "relay-token").chmod(0o644)
        self.assertEqual(transport.preflight(registry.show("A1-01"))["reason"], "SECRET_UNAVAILABLE_OR_INSECURE")

    def test_relay_stale_timestamp_blocks_cached_telemetry(self):
        store, _, transport = self.live_fixture()
        monitor = Monitor(store, transport, lambda: self.clock, self.delays.append)
        invalid = {
            "identity": {"printer_id": "A1-01", "printer_model": "A1", "device_serial_ref": "ref:mock-a1"},
            "status": {"connection_status": "ONLINE", "printer_status": "IDLE", "observed_at": "1970-01-01T00:00:01+00:00"},
        }
        with patch.object(transport, "connect", return_value=invalid):
            self.assertEqual(monitor.collect("A1-01")["reason"], "OBSERVATION_TIME_INVALID")

    def test_queue_observation_never_lifts_approval_and_stale_blocks(self):
        slicer = SlicingWorker(self.root, FakeStudio())
        make_registered_fixture(slicer.designs)
        product = "MAC-DESK-BOX"
        slicer.walk(product, 1, action="submit")
        store = Store(self.root)
        registry = Registry(store)
        registry.seed()
        registry.update("A1-01", {"connection_status": "ONLINE", "printer_status": "IDLE"}, "local")
        queue = PrintQueue(store, Artifacts(self.root), lambda: self.clock)
        job = queue.create({**mock_request(), "design_id": product, "sku": f"{product}-V1-BASE"},
                           "monitor-test", "local")["job_id"]
        self.assertIn("MONITOR_UNKNOWN", queue.evaluate(job)["candidates"][0]["reasons"])
        monitor = Monitor(store, LiveTransport(self.root), lambda: self.clock, ttl=15)
        monitor.save(registry.show("A1-01"), "OFFLINE")
        self.assertIn("MONITOR_OFFLINE", queue.evaluate(job)["candidates"][0]["reasons"])
        monitor.save(registry.show("A1-01"), "ERROR")
        self.assertIn("MONITOR_ERROR", queue.evaluate(job)["candidates"][0]["reasons"])
        from gateway.monitor.worker import FIELDS
        payload = {**dict.fromkeys(FIELDS, UNKNOWN), "connection_status": "ONLINE", "printer_status": "IDLE"}
        monitor.save(registry.show("A1-01"), "FRESH", data=payload, observed=self.clock)
        reading = queue.evaluate(job)
        self.assertIsNone(reading["recommended"])
        self.assertIn("PROFILE_UNAPPROVED", reading["candidates"][0]["reasons"])
        self.clock += 15
        reading = queue.evaluate(job)
        self.assertIn("MONITOR_STALE", reading["candidates"][0]["reasons"])
        self.assertNotIn("STALE", registry.show("A1-01")["connection_status"])
