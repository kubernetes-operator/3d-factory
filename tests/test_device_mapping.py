"""Offline Studio mapping, registry privacy, and disabled Fleet Hub."""
import csv
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gateway.device_mapping import DeviceMapping, EXAMPLE, FLEET, normalize, read_mapping
from gateway.monitor.fleet_hub import FleetHubTransport
from gateway.monitor.transport import LiveTransport, TransportError
from gateway.monitor.worker import FIELDS, Monitor
from gateway.registry import Registry, UNKNOWN
from gateway.store import Store, history
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, write_json


class MappingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT / "var/verification")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(self.root)
        self.registry = Registry(self.store)
        self.registry.seed()
        self.mapping = DeviceMapping(self.store, self.root)
        self.rows = [{"printer_id": key, "model": model} for key, model in FLEET.items()]

    def data(self, **changes):
        return normalize([{**row, **(changes if row["printer_id"] == "A1-01" else {})} for row in self.rows])

    def apply(self, rows, **kw):
        return self.mapping.run(rows, token=self.mapping.run(rows)["preview_token"], **kw)

    def test_csv_template_and_private_json_full_fleet(self):
        example = self.root / EXAMPLE
        example.parent.mkdir()
        with example.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=(
                "printer_id", "model", "device_serial", "display_name",
                "ip_address", "firmware", "identity_verified",
            ), restval="UNKNOWN")
            writer.writeheader()
            writer.writerows({**row, "identity_verified": "false"} for row in self.rows)
        self.assertEqual(len(read_mapping(self.root, EXAMPLE)), 11)
        for index, row in enumerate(self.rows):
            row["device_serial"] = f"SYNTHETIC-{index}"
        local = self.root / "var/gateway/studio.json"
        local.parent.mkdir()
        write_json(local, self.rows)
        result = self.apply(read_mapping(self.root, local))
        self.assertEqual(result["updated_count"], 11)
        self.assertEqual(len({item["device_serial_ref"] for item in self.registry.list()}), 11)
        self.assertTrue(all(item["state"] == "REGISTERED" for item in self.mapping.status()))

    def test_duplicate_serial_model_and_fleet_mismatch(self):
        bad = [dict(row) for row in self.rows]
        bad[0]["device_serial"], bad[1]["device_serial"] = "FAKE001", "fake001"
        with self.assertRaisesRegex(FactoryError, "Duplicate device serial"):
            normalize(bad)
        bad[1]["device_serial"] = "OTHER"
        bad[1]["model"] = "P1S"
        with self.assertRaisesRegex(FactoryError, "model mismatch"):
            normalize(bad)
        with self.assertRaisesRegex(FactoryError, "11"):
            normalize(bad[:-1])
        self.registry.register({"printer_id": "P1S-extra", "printer_model": "P1S"}, "local")
        self.assertEqual(len(self.mapping.status()), 11)

    def test_preview_replacements_stale_tokens_and_unknown_preservation(self):
        base = self.data(device_serial="TEST001", identity_verified=True)
        preview = self.mapping.run(base)
        self.assertIsNone(self.mapping.key())
        self.assertEqual(self.registry.show("A1-01")["device_serial_ref"], UNKNOWN)
        self.mapping.run(base, token=preview["preview_token"])
        old = self.registry.show("A1-01")["device_serial_ref"]
        self.assertEqual(self.apply(self.data())["updated_count"], 0)
        self.assertEqual(self.registry.show("A1-01")["device_serial_ref"], old)
        other = self.data(device_serial="TEST002", identity_verified=True)
        preview = self.mapping.run(other)
        self.assertIn("device_serial", preview["changes"][0]["replaces_existing"])
        with self.assertRaisesRegex(FactoryError, "require --replace"):
            self.mapping.run(other, token=preview["preview_token"])
        self.registry.update("A1-01", {"location": "changed"}, "local")
        with self.assertRaisesRegex(FactoryError, "stale"):
            self.mapping.run(other, token=preview["preview_token"], replace=True)
        self.apply(other, replace=True)
        self.assertNotEqual(self.registry.show("A1-01")["device_serial_ref"], old)

    def test_private_values_stay_out_of_registry_and_audit(self):
        rows = self.data(device_serial="PRIVATE-SERIAL", display_name="PRIVATE-NAME",
                         ip_address="192.0.2.195", firmware="99.87.65", identity_verified=True)
        self.apply(rows)
        self.assertEqual(self.registry.show("A1-01")["ip_address"], UNKNOWN)
        with self.store.transaction() as db:
            dump = "\n".join(db.iterdump())
            self.assertEqual(history(db, "A1-01")[-1]["action"], "STUDIO_DEVICE_MAPPING_APPLIED")
        for secret in ("PRIVATE-SERIAL", "PRIVATE-NAME", "192.0.2.195", "99.87.65"):
            self.assertNotIn(secret, dump)
            self.assertNotIn(secret, str(self.mapping.status()))
        wrong = self.root / "outside.json"
        write_json(wrong, rows)
        with self.assertRaisesRegex(FactoryError, "inside var/gateway"):
            read_mapping(self.root, wrong)
        local = self.root / "var/gateway/insecure.json"
        write_json(local, rows)
        local.chmod(0o644)
        with self.assertRaisesRegex(FactoryError, "owner-only"):
            read_mapping(self.root, local)
        for filename in ("var/gateway/studio.json", "var/gateway/device-mapping.key"):
            subprocess.run(["git", "check-ignore", "--quiet", filename], cwd=ROOT, check=True)

    def test_duplicate_existing_serial_cannot_be_transferred(self):
        self.apply(self.data(device_serial="TEST001"))
        rows = [dict(row) for row in self.rows]
        rows[1]["device_serial"] = "TEST001"
        with self.assertRaisesRegex(FactoryError, "belongs to another alias"):
            self.mapping.run(normalize(rows))

    def test_status_transitions_and_no_approval_change(self):
        self.assertEqual(self.mapping.status("A1-01")[0]["state"], "REGISTERED")
        self.apply(self.data(device_serial="TEST001", identity_verified=True))
        self.assertEqual(self.mapping.status("A1-01")[0]["state"], "IDENTITY_VERIFIED")
        self.apply(self.data(ip_address="192.0.2.50"))
        self.assertEqual(self.mapping.status("A1-01")[0]["state"], "CONNECTION_PENDING")
        monitor = Monitor(self.store, LiveTransport(self.root))
        device = self.registry.show("A1-01")
        monitor.save(device, "FRESH",
                     data={**dict.fromkeys(FIELDS, UNKNOWN), "connection_status": "ONLINE", "printer_status": "IDLE"},
                     observed=monitor.clock())
        self.assertEqual(self.mapping.status("A1-01")[0]["state"], "MONITORING_ACTIVE")
        monitor.save(device, "OFFLINE")
        self.assertEqual(self.mapping.status("A1-01")[0]["state"], "BLOCKED")
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM approvals").fetchone()[0], 0)

    def test_fleet_hub_disabled(self):
        transport = FleetHubTransport()
        with patch("socket.socket") as socket:
            self.assertEqual(transport.preflight({})["state"], "UNSUPPORTED")
            with self.assertRaisesRegex(TransportError, "DISABLED"):
                transport.connect({})
            socket.assert_not_called()
