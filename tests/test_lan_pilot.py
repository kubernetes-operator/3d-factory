"""A1 LAN scope, staged diagnostics, passive subscription and isolated observations."""
from contextlib import nullcontext
import errno
from pathlib import Path
import ssl
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gateway.device_mapping import DeviceMapping, FLEET, normalize
from gateway.monitor import lan
from gateway.monitor.transport import TransportError
from gateway.monitor.worker import LAN_SOURCE, observation
from gateway.registry import Registry
from gateway.store import Store
from workers.cad.design import ROOT
from workers.cad.storage import directory

A1_IP = "10.20.30.11"
SERIAL = "SYNTHETIC12345678"
TOPIC = f"device/{SERIAL}/report"


class FakeMQTT:
    CallbackAPIVersion = SimpleNamespace(VERSION2=2)
    MQTTv311 = 4
    MQTT_ERR_SUCCESS = 0

    def __init__(self, auth_error=False, reports=(), refused=False):
        self.auth_error = auth_error
        self.reports = iter(reports)
        self.refused = refused
        self.calls = []
        self.client = None

    def Client(self, *args, **kwargs):
        self.calls.append(("client", kwargs))
        self.client = FakeClient(self)
        return self.client


class FakeClient:
    # This double intentionally exposes no method for publishing.
    def __init__(self, broker):
        self.broker = broker
        self.step = 0

    def tls_set_context(self, context):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname

    def username_pw_set(self, username, password):
        assert username == "bblp" and password == "test-code"

    def connect(self, host, port, keepalive):
        self.broker.calls.append(("connect", host, port))
        return 0

    def subscribe(self, topic, qos):
        self.broker.calls.append(("subscribe", topic, qos))
        return 0, 27

    def loop(self, timeout):
        self.step += 1
        if self.step == 1:
            error = self.broker.auth_error
            class Reason:
                is_failure = error

                def __eq__(self, name):
                    return error and name == "Not authorized"

            self.on_connect(self, None, {}, Reason(), None)
        elif self.step == 2:
            self.on_subscribe(self, None, 27, [128 if self.broker.refused else 0], None)
        else:
            result = next(self.broker.reports, None)
            if result is None:
                return 7
            self.on_message(self, None, result)
        return 0

    def disconnect(self):
        self.broker.calls.append(("disconnect",))


def msg(payload, *, topic=TOPIC, retained=False):
    return SimpleNamespace(payload=payload, topic=topic, retain=retained, qos=0)


class LanPilotTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "var/verification"
        scratch.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(dir=scratch)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store(self.root)
        self.registry = Registry(self.store)
        self.now = 1000
        self.pilot = lan.LanPilot(self.root, self.store, clock=lambda: self.now)
        self.route = self.patch("route_kind", return_value="DIRECT_ROUTE")
        self.icmp = self.patch("icmp", return_value="NO_ICMP_REPLY")
        self.dial = self.patch("dial", return_value=Mock())
        self.tls = Mock()
        self.tls.wrap_socket.return_value = nullcontext()
        self.context = self.patch("tls_context", return_value=self.tls)
        self.receive = self.patch("subscribe_report", return_value={"connection_status": "ONLINE",
                                                                    "printer_status": "PRINTING",
                                                                    "progress_percent": 37})

    def patch(self, name, **kwargs):
        replacement = patch.object(lan, name, **kwargs)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def register(self, apply=True, **overrides):
        self.registry.register({"printer_id": "A1-04", "printer_model": "A1", "ip_address": A1_IP,
                                "connection_mode": "CLOUD", "device_serial_ref": "ref:pilot-a1",
                                "firmware_version": "01.00.00.00", **overrides}, "test")
        if apply:
            self.registry.seed()
            mapping = DeviceMapping(self.store, self.root)
            rows = normalize([{"printer_id": alias, "model": model, **(
                {"device_serial": SERIAL, "ip_address": A1_IP, "identity_verified": True} if alias == lan.PILOT else {}
            )} for alias, model in FLEET.items()])
            mapping.run(rows, token=mapping.run(rows)["preview_token"], replace=True, actor="test")

    def run_pilot(self, action="preflight", ip=A1_IP, probe=True, confirm=True):
        return self.pilot.run(action, "A1-04", ip, probe, confirm)

    def credentials(self):
        folder = directory(directory(self.root / "var" / "gateway") / "secrets")
        ref = self.registry.show(lan.PILOT)["device_serial_ref"][4:]
        for name, value in ((ref + ".serial", SERIAL), (lan.ACCESS_CODE_FILE, "test-code")):
            path = folder / name
            path.write_text(value)
            path.chmod(0o600)

    def test_scope_blocks_unregistered_wrong_and_unconfirmed_target(self):
        self.assertEqual(self.run_pilot()["reason"], "A1_04_NOT_REGISTERED")
        self.register()
        for value in ("10.20.30.12", "10.20.30.0/24", "example.com", "::1", "8.8.8.8"):
            with self.subTest(value=value):
                self.assertEqual(self.run_pilot(ip=value)["state"], "BLOCKED")
        self.assertEqual(self.pilot.run("preflight", "A1-01", A1_IP, True, True)["reason"], "PILOT_A1_04_ONLY")
        self.assertEqual(self.run_pilot(confirm=False)["reason"], "CLOUD_CONFIRMATION_REQUIRED")
        self.icmp.assert_not_called()
        self.dial.assert_not_called()

    def test_missing_registry_ip_blocks_route_and_probe(self):
        self.register(ip_address="UNKNOWN")
        output = self.run_pilot()
        self.assertEqual(output["reason"], "MISSING_REGISTERED_DEVICE_ADDRESS")
        self.assertEqual(output["checks"]["route"], "NOT_RUN")
        self.route.assert_not_called()
        self.icmp.assert_not_called()
        self.dial.assert_not_called()

    def test_registered_ip_requires_approved_matching_studio_mapping(self):
        self.register(apply=False)
        self.assertEqual(self.run_pilot()["reason"], "APPROVED_STUDIO_MAPPING_REQUIRED")
        self.route.assert_not_called()
        self.dial.assert_not_called()

    def test_mqtt_serial_must_match_approved_mapping(self):
        self.register()
        self.credentials()
        name = self.registry.show(lan.PILOT)["device_serial_ref"][4:] + ".serial"
        (self.root / "var/gateway/secrets" / name).write_text("WRONGSERIAL12345")
        self.assertEqual(self.run_pilot("status")["reason"], "LAN_MAPPING_SERIAL_MISMATCH")
        self.receive.assert_not_called()

    def test_tcp_independent_of_icmp_and_tls_checks(self):
        self.register()
        self.dial.side_effect = OSError(errno.ECONNREFUSED, "private socket error")
        output = self.run_pilot()
        self.assertEqual(output["checks"]["icmp"], "NO_ICMP_REPLY")
        self.assertEqual(output["checks"]["tcp"], "TCP_REFUSED")
        self.assertNotIn("private socket error", str(output))
        self.dial.side_effect = TimeoutError()
        self.assertEqual(self.run_pilot()["checks"]["tcp"], "TCP_TIMEOUT")
        self.dial.side_effect = None
        self.assertEqual(self.run_pilot()["state"], "PORT_OPEN")
        self.context.assert_not_called()

        self.tls.wrap_socket.side_effect = ssl.SSLCertVerificationError()
        output = self.run_pilot("status")
        self.assertEqual(output["checks"]["tcp"], "PORT_OPEN")
        self.assertEqual(output["checks"]["tls"], "TLS_VERIFICATION_FAILED")
        self.receive.assert_not_called()

    def test_no_subscription_without_local_identity_and_access_code(self):
        self.register()
        self.assertEqual(self.run_pilot("tls")["state"], "TLS_VERIFIED")
        outcome = self.run_pilot("status")
        self.assertEqual(outcome["checks"]["telemetry"], "TELEMETRY_NOT_VERIFIED")
        self.assertEqual(outcome["reason"], "LAN_IDENTITY_UNAVAILABLE_OR_INVALID")
        self.credentials()
        (self.root / "var" / "gateway" / "secrets" / lan.ACCESS_CODE_FILE).chmod(0o644)
        self.assertEqual(self.run_pilot("status")["reason"], "LAN_ACCESS_CODE_UNAVAILABLE_OR_INSECURE")
        self.receive.assert_not_called()

    def test_real_measurements_only_and_lan_ttl_separate_from_relay(self):
        self.register()
        self.credentials()
        result = self.run_pilot("status")
        self.assertEqual(result["state"], "TELEMETRY_RECEIVED")
        self.assertEqual(result["mqtt_publish_count"], 0)
        self.assertEqual(result["output_commands"], 0)
        snapshot = result["observation"]
        self.assertEqual(snapshot["data_source"], LAN_SOURCE)
        self.assertEqual(snapshot["printer_status"], "PRINTING")
        self.assertEqual(snapshot["firmware_version"], "UNKNOWN")
        self.assertEqual(snapshot["bed_ready"], "UNKNOWN")
        self.assertNotIn("test-code", str(result))
        self.assertNotIn(SERIAL, str(result))
        with self.store.transaction() as db:
            self.assertEqual(observation(db, self.registry.show("A1-04"), self.now)["state"], "UNKNOWN")
        self.now += 121
        output = self.run_pilot("status", probe=False)
        self.assertEqual(output["state"], "TELEMETRY_NOT_VERIFIED")
        self.assertEqual(output["observation"]["printer_status"], "UNKNOWN")
        self.assertEqual(output["observation"]["state"], "STALE")

    def test_unsolicited_timeout_does_not_infer_idle(self):
        self.register()
        self.credentials()
        self.receive.side_effect = TransportError("TELEMETRY_NOT_VERIFIED", "BLOCKED")
        output = self.run_pilot("status")
        self.assertEqual(output["checks"]["telemetry"], "TELEMETRY_NOT_VERIFIED")
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM lan_observations").fetchone()[0], 0)


class MQTTTests(unittest.TestCase):
    def subscribe(self, fake):
        return lan.subscribe_report(lan.private_address(A1_IP), SERIAL, "test-code",
                                    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), mqtt=fake)

    def test_authentication_failure_never_subscribes(self):
        broker = FakeMQTT(auth_error=True)
        with self.assertRaisesRegex(TransportError, "MQTT_AUTHENTICATION_FAILED"):
            self.subscribe(broker)
        self.assertFalse(any(call[0] == "subscribe" for call in broker.calls))
        self.assertEqual(broker.calls[-1], ("disconnect",))

    def test_unverified_context_is_rejected_before_creating_a_client(self):
        broker = FakeMQTT()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with self.assertRaisesRegex(TransportError, "INVALID_LAN_TLS_TRUST"):
            lan.subscribe_report(lan.private_address(A1_IP), SERIAL, "test-code", context, mqtt=broker)
        self.assertEqual(broker.calls, [])

    def test_exact_report_topic_and_no_retained_or_unmeasured_data(self):
        broker = FakeMQTT(reports=[
            msg(b'{"print":{"gcode_state":"IDLE"}}', topic="device/OTHER/report"),
            msg(b'{"print":{"gcode_state":"IDLE"}}', retained=True),
            msg(b'{"print":{"mc_percent":"bad"}}'),
            msg(b'{"print":{"bed_temper":31.2,"mc_remaining_time":2}}'),
        ])
        status = self.subscribe(broker)
        self.assertIn(("subscribe", TOPIC, 0), broker.calls)
        self.assertEqual(status["printer_status"], "UNKNOWN")
        self.assertEqual(status["bed_temperature"], 31.2)
        self.assertEqual(status["remaining_seconds"], 120)
        self.assertFalse(any(call[0] == "publish" for call in broker.calls))

    def test_suback_rejection(self):
        broker = FakeMQTT(refused=True)
        with self.assertRaisesRegex(TransportError, "MQTT_SUBSCRIPTION_REFUSED"):
            self.subscribe(broker)


if __name__ == "__main__":
    unittest.main()
