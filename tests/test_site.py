"""Scoped site diagnostics with synthetic DNS, routing, TLS and API evidence."""
from datetime import datetime, timezone
import ipaddress
import json
from pathlib import Path
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from gateway.monitor.transport import LiveTransport, TransportError
from gateway.registry import Registry, UNKNOWN
from gateway.site import Site, load_config, pinned_client, route_kind, scoped_address, validate
from gateway.store import Store, history
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, write_json

SETTINGS = {
    "site_id": "TEST-SITE", "gateway_host": "relay.invalid", "gateway_network": "192.0.2.0/24",
    "printer_alias": "A1-01", "printer_model": "A1", "printer_host": "192.0.2.10",
    "device_serial_ref": "ref:test-a1", "connection_mode": "CLOUD",
    "monitoring_method": "HTTPS_TELEMETRY_RELAY_V1", "auth_secret_ref": "NONE", "tls_ca_ref": "NONE",
    "relay_network": "198.51.100.0/24",
}


class SiteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT / "var/verification")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Store(self.root)
        self.registry = Registry(self.db)
        self.registry.seed()
        self.transport = LiveTransport(self.root)
        self.site = Site(self.db, self.transport)
        self.config = validate(SETTINGS)

    def enroll(self):
        self.registry.update("A1-01", {
            "ip_address": "192.0.2.10", "device_serial_ref": "ref:test-a1", "connection_mode": "CLOUD",
        }, "operator")
        self.transport.config.parent.mkdir(parents=True)
        write_json(self.transport.config, {"A1-01": {
            "approved": True, "kind": SETTINGS["monitoring_method"], "device_address": "192.0.2.10",
            "device_serial_ref": "ref:test-a1", "url": "https://relay.invalid:8443/status/a1",
        }})

    def test_configuration_partial_inputs_and_plaintext_credential_rejected(self):
        self.assertEqual(validate({"site_id": "LOCAL"})["tls_ca_ref"], UNKNOWN)
        for fields in ({"token": "secret"}, {"printer_alias": "A1-02"}, {"gateway_network": "0.0.0.0/0"},
                       {"auth_secret_ref": "../key"}, {"printer_probe_port": True}, {"gateway_host": "a..b"}):
            with self.subTest(fields=fields), self.assertRaises(FactoryError):
                validate(fields)
        local = self.root / "site.json"
        write_json(local, SETTINGS)
        self.assertEqual(load_config(self.root, Path("site.json"))[1], "LOCAL")
        local.chmod(0o644)
        with self.assertRaisesRegex(FactoryError, "owner-only"):
            load_config(self.root, local)

    def test_only_registered_a1_no_root_or_implicit_dns(self):
        with patch("socket.getaddrinfo") as dns, patch("gateway.site.dial") as tcp:
            self.assertEqual(self.site.diagnose(self.config, probe=True)["reason"], "MISSING_REGISTERED_DEVICE_ADDRESS")
            self.assertEqual(len(self.site.devices()), 11)
            self.enroll()
            self.assertEqual(self.site.diagnose(self.config)["reason"], "NETWORK_NOT_TESTED")
            bad = {**self.config, "printer_host": "192.0.2.11"}
            self.assertEqual(self.site.diagnose(bad, probe=True)["reason"], "SITE_REGISTRY_BINDING_MISMATCH")
            bad = {**self.config, "monitoring_method": "COMMUNITY_MQTT"}
            self.assertEqual(self.site.diagnose(bad, probe=True)["state"], "UNSUPPORTED")
            dns.assert_not_called()
            tcp.assert_not_called()

    def test_dns_failure_or_out_of_scope_never_dials(self):
        self.enroll()
        with patch("socket.getaddrinfo", side_effect=socket.gaierror("redact me")) as dns, patch("gateway.site.dial") as tcp:
            result = self.site.diagnose(self.config, probe=True)
            self.assertEqual(result["reason"], "DNS_RESOLUTION_FAILED")
            self.assertNotIn("redact me", json.dumps(result))
            self.assertEqual(dns.call_args.args, ("relay.invalid", None))
            tcp.assert_not_called()
        records = [(socket.AF_INET, 1, 6, "", (ip, 0)) for ip in ("198.51.100.5", "203.0.113.8")]
        with patch("socket.getaddrinfo", return_value=records), patch("gateway.site.dial") as tcp:
            self.assertEqual(self.site.diagnose(self.config, probe=True)["reason"], "ADDRESS_OUTSIDE_APPROVED_NETWORK")
            tcp.assert_not_called()
        with self.assertRaisesRegex(TransportError, "ADDRESS_OUTSIDE_APPROVED_NETWORK"):
            scoped_address("192.0.2.10", "198.51.100.0/24")

    def test_route_uses_exact_approved_ip_and_failed_route_blocks_tcp(self):
        ip = ipaddress.ip_address("192.0.2.10")
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, b'[{"dev":"eth0"}]')) as cmd:
            self.assertEqual(route_kind(ip), "DIRECT_ROUTE")
            self.assertEqual(cmd.call_args.args[0], ["ip", "-j", "route", "get", "192.0.2.10"])
        self.enroll()
        with patch("gateway.site.scoped_address", return_value=ip), patch(
            "subprocess.run", side_effect=subprocess.CalledProcessError(2, ["ip"])
        ), patch("gateway.site.dial") as tcp:
            report = self.site.diagnose(self.config, probe=True)
            self.assertEqual(report["reason"], "ROUTE_LOOKUP_FAILED")
            tcp.assert_not_called()

    def test_tcp_tls_and_verified_connectivity_are_not_api_success(self):
        self.enroll()
        ip = ipaddress.ip_address("198.51.100.5")
        with patch("gateway.site.scoped_address", return_value=ip), patch(
            "gateway.site.route_kind", return_value="DIRECT_ROUTE"
        ), patch("gateway.site.dial", side_effect=ConnectionRefusedError("private")):
            self.assertEqual(self.site.diagnose(self.config, probe=True)["reason"], "RELAY_TCP_UNREACHABLE")
        context = Mock()
        with patch("gateway.site.scoped_address", return_value=ip), patch(
            "gateway.site.route_kind", return_value="DIRECT_ROUTE"
        ), patch("gateway.site.dial", return_value=Mock()) as tcp, patch.object(LiveTransport, "_context", return_value=context), patch(
            "gateway.site.Monitor"
        ) as monitor:
            context.wrap_socket.side_effect = ssl.SSLCertVerificationError("private hostname")
            result = self.site.diagnose(self.config, probe=True)
            self.assertEqual(result["reason"], "RELAY_TLS_VERIFICATION_FAILED")
            self.assertNotIn("private hostname", json.dumps(result))
            context.wrap_socket.side_effect = None
            context.wrap_socket.return_value = ssl_context_mock()
            result = self.site.diagnose(self.config, probe=True, observe=False)
            self.assertEqual(result["state"], "CONNECTIVITY_VERIFIED")
            self.assertEqual(result["live_observation"], "NOT_RUN")
            self.assertEqual(tcp.call_args.args, (ip, 8443))
            monitor.assert_not_called()

    def test_api_auth_missing_wrong_device_and_success_are_distinct(self):
        self.enroll()
        ip = ipaddress.ip_address("198.51.100.5")
        context = Mock()
        context.wrap_socket.return_value = ssl_context_mock()
        with patch("gateway.site.scoped_address", return_value=ip), patch(
            "gateway.site.route_kind", return_value="DIRECT_ROUTE"
        ), patch("gateway.site.dial", return_value=Mock()), patch.object(
            LiveTransport, "_context", return_value=context
        ), patch("http.client.HTTPSConnection") as connection:
            client = connection.return_value
            for status, reason in [(404, "READ_ONLY_GET_UNAVAILABLE"), (401, "AUTHENTICATION_FAILED")]:
                client.getresponse.return_value.status = status
                result = self.site.diagnose(self.config, probe=True)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["live_observation"], "UNVERIFIED")
            payload = {
                "schema_version": 1,
                "identity": {"printer_id": "A1-02", "printer_model": "A1", "device_serial_ref": "ref:test-a1"},
                "status": {"connection_status": "ONLINE", "printer_status": "IDLE",
                           "observed_at": datetime.now(timezone.utc).isoformat()},
            }
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(payload).encode()
            self.assertEqual(self.site.diagnose(self.config, probe=True)["reason"], "IDENTITY_MISMATCH")
            payload["identity"]["printer_id"] = "A1-01"
            response.read.return_value = json.dumps(payload).encode()
            result = self.site.diagnose(self.config, probe=True)
            self.assertEqual(result["state"], "VERIFIED_READ_ONLY")
            self.assertEqual(result["observation"]["data_source"], "LIVE_HTTPS_READ_ONLY")
            self.assertEqual(result["observation"]["nozzle_diameter"], UNKNOWN)
            self.assertEqual(result["output_commands"], 0)
            self.assertTrue(all(call.args == ("GET", "/status/a1") for call in client.request.call_args_list))
        with self.db.transaction() as db:
            self.assertTrue(any(e["body"].get("to") == "FRESH" for e in history(db, "A1-01")))

    def test_pinned_client_never_re_resolves_or_switches_host(self):
        ip = ipaddress.ip_address("198.51.100.5")
        client_factory = pinned_client(ip, "relay.invalid", 8443)
        ctx = ssl.create_default_context()
        with self.assertRaisesRegex(TransportError, "RELAY_ENDPOINT_CHANGED"):
            client_factory("other.invalid", 8443, timeout=4, context=ctx)
        with patch("gateway.site.dial") as tcp, patch("socket.getaddrinfo") as dns:
            client = client_factory("relay.invalid", 8443, timeout=4, context=ctx)
            client._create_connection(("relay.invalid", 8443), 4, None)
            tcp.assert_called_once_with(ip, 8443, 4)
            dns.assert_not_called()


def ssl_context_mock():
    import contextlib
    return contextlib.nullcontext()
