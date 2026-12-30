"""Scope-checked A1 LAN diagnostics and passive telemetry collection."""
from contextlib import closing
import errno
import hmac
from io import BytesIO
import ipaddress
import json
import os
import re
import ssl
import stat
import subprocess
import time

from gateway.device_mapping import DeviceMapping, identity_tag
from gateway.registry import UNKNOWN, printer
from gateway.site import dial, route_kind
from gateway.monitor.transport import LiveTransport, TransportError
from gateway.monitor.worker import LAN_SOURCE, Monitor, normalize
from workers.cad.storage import FactoryError, open_file, parse_json, revision_lock

PILOT = "A1-04"
PORT = 8883
PRIVATE_LANS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
CA_FILE = "a1-04-lan-ca.pem"
ACCESS_CODE_FILE = "a1-04-lan-access-code"
MAX_REPORT = 256 * 1024

HINTS = {
    "ROUTE_LOOKUP_FAILED": ["Check the Ubuntu route and target Wi-Fi VLAN."],
    "TCP_UNREACHABLE": ["Check DHCP assignment, VLAN routing and Wi-Fi AP/client isolation."],
    "TCP_TIMEOUT": ["Check VLAN routing, Wi-Fi AP/client isolation and firewall policy for TCP 8883."],
    "TCP_REFUSED": ["Check whether the printer's current firmware and Cloud mode expose LAN MQTT 8883."],
    "TLS_VERIFICATION_FAILED": ["Check the independently trusted CA and the certificate's identity for the registered IP."],
    "MQTT_AUTHENTICATION_FAILED": ["Check the local Access Code and the current firmware's Cloud-mode LAN permissions."],
    "MQTT_SUBSCRIPTION_REFUSED": ["Check report subscription availability in the current firmware and Cloud mode."],
    "TELEMETRY_NOT_VERIFIED": ["The current firmware or Cloud mode may not send unsolicited reports during the observation window."],
}

PRINT_STATES = {"IDLE": "IDLE", "RUNNING": "PRINTING", "PAUSE": "PAUSED", "FAILED": "ERROR"}


def private_address(value):
    try:
        address = ipaddress.IPv4Address(value)
        if any(address in network and address not in (network.network_address, network.broadcast_address)
               for network in PRIVATE_LANS):
            return address
    except (ValueError, TypeError):
        pass
    raise TransportError("INVALID_PRIVATE_IPV4", "BLOCKED")


def icmp(address):
    try:
        probe = subprocess.run(["ping", "-n", "-c", "1", "-W", "2", str(address)],
                               capture_output=True, timeout=3)
        return {0: "NETWORK_REACHABLE", 1: "NO_ICMP_REPLY"}.get(probe.returncode, "ICMP_UNAVAILABLE")
    except (OSError, subprocess.SubprocessError):
        return "ICMP_UNAVAILABLE"


def tls_context(root):
    try:
        with open_file(root, ["var", "gateway", "secrets", CA_FILE]) as source:
            info = os.fstat(source.fileno())
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o022 or info.st_size > 128 * 1024:
                raise ValueError
            ca_data = source.read(128 * 1024 + 1).decode("ascii")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_verify_locations(cadata=ca_data)
        return context
    except FileNotFoundError:
        raise TransportError("MISSING_LAN_TLS_TRUST", "BLOCKED") from None
    except (OSError, ValueError):
        raise TransportError("INVALID_LAN_TLS_TRUST", "BLOCKED") from None


def report_status(payload):
    try:
        body = parse_json(BytesIO(payload))
        values = body["print"]
        if not isinstance(values, dict):
            return None
    except (ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        return None
    remaining = values.get("mc_remaining_time")
    status = {
        "connection_status": "ONLINE",
        "printer_status": PRINT_STATES.get(values["gcode_state"], UNKNOWN)
                          if isinstance(values.get("gcode_state"), str) else UNKNOWN,
        "progress_percent": values.get("mc_percent"),
        "remaining_seconds": remaining * 60 if type(remaining) in (int, float) else None,
        "nozzle_temperature": values.get("nozzle_temper"),
        "bed_temperature": values.get("bed_temper"),
    }
    # A report with no recognized measured field must not imply online or idle.
    for key, low, high in (("progress_percent", 0, 100), ("remaining_seconds", 0, 31_536_000),
                           ("nozzle_temperature", -50, 500), ("bed_temperature", -50, 300)):
        value = status[key]
        if type(value) not in (int, float) or not low <= value <= high:
            status[key] = UNKNOWN
    return status if any(value != UNKNOWN for key, value in status.items() if key != "connection_status") else None


def subscribe_report(address, serial, access_code, context, timeout=12, mqtt=None):
    if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
        raise TransportError("INVALID_LAN_TLS_TRUST", "BLOCKED")
    if mqtt is None:
        try:
            from paho.mqtt import client as mqtt
        except ImportError:
            raise TransportError("MQTT_CLIENT_NOT_INSTALLED", "BLOCKED") from None

    topic = f"device/{serial}/report"
    outcome = {"subscribed": False, "subscription_id": None, "status": None, "failure": None}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, clean_session=True, protocol=mqtt.MQTTv311,
                         reconnect_on_failure=False, manual_ack=True)
    client.connect_timeout = 4
    client.tls_set_context(context)
    client.username_pw_set("bblp", access_code)

    def on_connect(client, _userdata, _flags, reason, _properties):
        if reason.is_failure:
            outcome["failure"] = ("MQTT_AUTHENTICATION_FAILED" if reason in ("Bad user name or password", "Not authorized")
                                  else "MQTT_CONNECTION_REFUSED")
            return
        result, message_id = client.subscribe(topic, qos=0)
        if result != mqtt.MQTT_ERR_SUCCESS:
            outcome["failure"] = "MQTT_SUBSCRIPTION_REFUSED"
        else:
            outcome["subscription_id"] = message_id

    def on_subscribe(_client, _userdata, message_id, reasons, _properties):
        if message_id != outcome["subscription_id"] or len(reasons) != 1 or reasons[0] != 0:
            outcome["failure"] = "MQTT_SUBSCRIPTION_REFUSED"
        else:
            outcome["subscribed"] = True

    def on_message(_client, _userdata, message):
        if (outcome["subscribed"] and message.topic == topic and not message.retain and message.qos == 0
                and outcome["status"] is None and len(message.payload) <= MAX_REPORT):
            outcome["status"] = report_status(message.payload)

    client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
    try:
        if client.connect(str(address), PORT, keepalive=15) != mqtt.MQTT_ERR_SUCCESS:
            raise TransportError("MQTT_CONNECTION_REFUSED", "BLOCKED")
        deadline = time.monotonic() + timeout
        while not outcome["failure"] and outcome["status"] is None:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if client.loop(timeout=min(1, left)) != mqtt.MQTT_ERR_SUCCESS:
                break
        if outcome["failure"] or outcome["status"] is None:
            raise TransportError(outcome["failure"] or "TELEMETRY_NOT_VERIFIED", "BLOCKED")
        return outcome["status"]
    except ssl.SSLError:
        raise TransportError("TLS_VERIFICATION_FAILED", "BLOCKED") from None
    except OSError:
        raise TransportError("MQTT_CONNECTION_FAILED", "BLOCKED") from None
    finally:
        client.disconnect()


class LanPilot:
    source = LAN_SOURCE

    def __init__(self, root, store, clock=time.time):
        if store.mock:
            raise FactoryError("LAN pilot requires the live registry")
        self.root, self.store, self.clock = root, store, clock
        self.monitor = Monitor(store, self, clock=clock)
        self.mapping = DeviceMapping(store, root)

    def run(self, action, printer_id, ip=None, probe=False, cloud_confirmed=False):
        checks = dict.fromkeys(("route", "icmp", "network", "tcp", "tls", "telemetry"), "NOT_RUN")
        report = {"printer_id": PILOT, "mode": self.source, "checks": checks, "output_commands": 0,
                  "mqtt_publish_count": 0, "port": PORT}

        def end(state, reason=None, **details):
            return {**report, "state": state, "reason": reason, "diagnostic_hints": HINTS.get(reason, []), **details}

        if printer_id != PILOT:
            return end("BLOCKED", "PILOT_A1_04_ONLY")
        with self.store.transaction() as db:
            try:
                device = printer(db, PILOT)
            except FactoryError:
                return end("BLOCKED", "A1_04_NOT_REGISTERED")
        if device["printer_model"] != "A1":
            return end("BLOCKED", "A1_04_REGISTRY_MISMATCH")
        if action == "status":
            checks["telemetry"] = "TELEMETRY_NOT_VERIFIED"
        try:
            supplied = private_address(ip) if ip is not None else None
            registered = device["ip_address"]
            report["address_registered"] = registered != UNKNOWN
            if registered == UNKNOWN:
                return end("BLOCKED", "MISSING_REGISTERED_DEVICE_ADDRESS", input_required=f"{PILOT}.ip_address")
            address = private_address(registered)
            if supplied is not None and supplied != address:
                return end("BLOCKED", "REGISTERED_IP_MISMATCH")
            if not re.fullmatch(r"ref:[A-Za-z0-9_.-]{1,64}", device["device_serial_ref"]):
                return end("BLOCKED", "MISSING_REGISTERED_IDENTITY_REFERENCE")
            self.bound_mapping(device, address)
            report["mapping_verified"] = True
            if action == "status" and not probe:
                observation = self.monitor.current(PILOT)
                if observation["state"] == "FRESH":
                    checks["telemetry"] = "TELEMETRY_RECEIVED"
                return end(checks["telemetry"], observation=observation)
            if supplied is None:
                return end("BLOCKED", "EXPLICIT_IP_REQUIRED")
            if device["connection_mode"] != "CLOUD" or not cloud_confirmed:
                return end("BLOCKED", "CLOUD_CONFIRMATION_REQUIRED")
            try:
                checks["route"] = route_kind(address)
            except TransportError as exc:
                checks["route"] = exc.reason
                return end(exc.state, exc.reason)
            if not probe:
                return end("READY_FOR_SINGLE_ADDRESS_PROBE")
            self.bound_mapping(device, address)
            return self.probe(action, device, address, checks, end)
        except TransportError as exc:
            return end(exc.state, exc.reason)

    def bound_mapping(self, device, address):
        with self.store.transaction() as db:
            if printer(db, PILOT)["revision"] != device["revision"]:
                raise TransportError("REGISTRY_CHANGED", "BLOCKED")
            row = db.execute("SELECT * FROM studio_device_mapping WHERE printer_id=?", (PILOT,)).fetchone()
        if not row or not row["identity_verified"] or row["serial_ref"] != device["device_serial_ref"]:
            raise TransportError("APPROVED_STUDIO_MAPPING_REQUIRED", "BLOCKED")
        try:
            key = self.mapping.key()
        except FactoryError:
            raise TransportError("LAN_MAPPING_KEY_UNAVAILABLE", "BLOCKED") from None
        tags = json.loads(row["field_tags"])
        if not key:
            raise TransportError("LAN_MAPPING_KEY_UNAVAILABLE", "BLOCKED")
        if not hmac.compare_digest(tags.get("ip_address", ""), identity_tag(key, "ip_address", str(address))):
            raise TransportError("LAN_MAPPING_IP_MISMATCH", "BLOCKED")
        return key, row["serial_tag"]

    def probe(self, action, device, address, checks, end):
        checks["icmp"] = icmp(address)
        checks["network"] = checks["icmp"]
        try:
            with closing(dial(address, PORT)) as connection:
                checks["tcp"] = "PORT_OPEN"
                checks["network"] = "NETWORK_REACHABLE"
                if action == "preflight":
                    return end("PORT_OPEN")
                try:
                    context = tls_context(self.root)
                    with context.wrap_socket(connection, server_hostname=str(address)):
                        checks["tls"] = "TLS_VERIFIED"
                except TransportError as exc:
                    checks["tls"] = exc.reason
                    return end("BLOCKED", exc.reason)
                except (ssl.SSLError, OSError):
                    checks["tls"] = "TLS_VERIFICATION_FAILED"
                    return end("BLOCKED", checks["tls"])
        except OSError as exc:
            checks["tcp"] = ("TCP_REFUSED" if exc.errno == errno.ECONNREFUSED else
                             "TCP_TIMEOUT" if isinstance(exc, TimeoutError) or exc.errno == errno.ETIMEDOUT else
                             "TCP_UNREACHABLE")
            return end("BLOCKED", checks["tcp"])
        if action == "tls":
            return end("TLS_VERIFIED")
        return self.collect(device, address, context, checks, end)

    def collect(self, device, address, context, checks, end):
        try:
            with revision_lock(self.monitor.locks / "A1-04-lan.lock"):
                mapping_key, serial_tag = self.bound_mapping(device, address)
                secret_reader = LiveTransport(self.root)
                try:
                    identity = secret_reader._secret(device["device_serial_ref"][4:] + ".serial")
                    if not re.fullmatch(r"[A-Za-z0-9]{8,32}", identity):
                        raise ValueError
                except ValueError:
                    raise TransportError("LAN_IDENTITY_UNAVAILABLE_OR_INVALID", "BLOCKED") from None
                if not hmac.compare_digest(serial_tag or "", identity_tag(mapping_key, "device_serial", identity.upper())):
                    raise TransportError("LAN_MAPPING_SERIAL_MISMATCH", "BLOCKED")
                try:
                    access_code = secret_reader._secret(ACCESS_CODE_FILE)
                except TransportError:
                    raise TransportError("LAN_ACCESS_CODE_UNAVAILABLE_OR_INSECURE", "BLOCKED") from None
                status = subscribe_report(address, identity, access_code, context)
                binding = {key: device[key] for key in ("printer_id", "printer_model", "device_serial_ref")}
                data, capabilities, observed = normalize(device, binding, status, {"status": True}, {},
                                                        self.source, self.clock(), self.monitor.ttl)
                observation = self.monitor.save(device, "FRESH", data=data, capabilities=capabilities, observed=observed)
        except TransportError as exc:
            if exc.reason == "TLS_VERIFICATION_FAILED":
                checks["tls"] = exc.reason
            checks["telemetry"] = "TELEMETRY_NOT_VERIFIED"
            return end("BLOCKED", exc.reason)
        if observation["state"] != "FRESH":
            checks["telemetry"] = "TELEMETRY_NOT_VERIFIED"
            return end("BLOCKED", "REGISTRY_CHANGED")
        checks["telemetry"] = "TELEMETRY_RECEIVED"
        return end(checks["telemetry"], observation=observation)


def configure_lan(printer_commands):
    commands = printer_commands.add_parser("lan").add_subparsers(dest="lan_action", required=True)
    for action in ("preflight", "tls", "status"):
        command = commands.add_parser(action)
        command.add_argument("printer_id", nargs="?", default=PILOT)
        command.add_argument("--ip", help="Explicit private IPv4 already recorded for A1-04")
        command.add_argument("--confirm-cloud", action="store_true", help="Confirm the printer remains Cloud-connected")
        if action == "preflight":
            command.add_argument("--probe", action="store_true", help="Send one ICMP probe and connect once to TCP 8883")
        if action == "status":
            command.add_argument("--live", action="store_true", help="Subscribe to the report topic over verified TLS")
