"""Validate and diagnose the enrolled A1 pilot using exact, scope-checked endpoints."""
from contextlib import closing
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import subprocess

from gateway.monitor.transport import LiveTransport, TransportError, valid_host
from gateway.monitor.worker import Monitor
from gateway.registry import UNKNOWN, printer, printers
from gateway.store import Store
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, parse_json, read_json

PILOT = "A1-01"
METHOD = "HTTPS_TELEMETRY_RELAY_V1"
LOCAL_CONFIG = "var/gateway/site-monitor.json"
EXAMPLE = "config/site.monitor.example.json"
FIELDS = {
    "site_id", "gateway_host", "gateway_network", "printer_alias", "printer_model",
    "printer_host", "device_serial_ref", "connection_mode", "monitoring_method",
    "auth_secret_ref", "tls_ca_ref",
}
OPTIONAL = {"relay_network", "printer_probe_port"}
ATOM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


def network(value):
    result = ipaddress.ip_network(value)
    if result.prefixlen == 0:
        raise ValueError
    return result


def validate(data):
    if not isinstance(data, dict) or set(data) - (FIELDS | OPTIONAL):
        raise FactoryError("Unexpected site configuration fields")
    config = {key: data.get(key, UNKNOWN) for key in FIELDS | OPTIONAL}
    for key in sorted(FIELDS | OPTIONAL):
        value = config[key]
        if value == UNKNOWN:
            continue
        valid = False
        if key == "printer_probe_port":
            valid = type(value) is int and 1 <= value <= 65535
        elif not isinstance(value, str):
            pass
        elif key in {"printer_host", "gateway_host"}:
            valid = valid_host(value)
            if valid:
                try:
                    ipaddress.ip_address(value)
                except ValueError:
                    valid = all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                for label in value.split("."))
        elif key in {"gateway_network", "relay_network"}:
            try:
                valid = "/" in value and network(value) is not None
            except ValueError:
                pass
        elif key == "device_serial_ref":
            valid = value.startswith("ref:") and ATOM.fullmatch(value[4:]) is not None
        elif key == "printer_alias":
            valid = value == PILOT
        elif key == "printer_model":
            valid = value == "A1"
        elif key == "connection_mode":
            valid = value in {"CLOUD", "LAN_ONLY", "LAN_DEVELOPER", "FARM_MANAGER"}
        else:
            valid = ATOM.fullmatch(value) is not None
        if not valid:
            raise FactoryError(f"Invalid site field: {key}")
    return config


def load_config(root, path=None):
    source = root / (path if path is not None else LOCAL_CONFIG)
    if not source.resolve().is_relative_to(root):
        raise FactoryError("Site configuration must be within the factory workspace")
    if source == root / EXAMPLE:
        return validate(read_json(source)), "EXAMPLE"
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise FactoryError("Use an owner-only local site configuration file")
            return validate(parse_json(stream)), "LOCAL"
    except FileNotFoundError:
        if path is not None:
            raise FactoryError("Selected site configuration not found") from None
        return validate(read_json(root / EXAMPLE)), "EXAMPLE"
    except (OSError, UnicodeError, ValueError) as exc:
        if isinstance(exc, FactoryError):
            raise
        raise FactoryError("Cannot read site configuration") from None


def missing(config):
    return sorted(key for key in FIELDS if config[key] == UNKNOWN)


def registered_host(device):
    return device["monitor_host"] if valid_host(device.get("monitor_host")) else device["ip_address"]


def scoped_address(host, cidr):
    scope = network(cidr)
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(record[4][0]) for record in records}
        except (OSError, ValueError):
            raise TransportError("DNS_RESOLUTION_FAILED", "BLOCKED") from None
    if not addresses:
        raise TransportError("DNS_RESOLUTION_FAILED", "BLOCKED")
    if any(address not in scope or address.is_multicast or address.is_unspecified for address in addresses):
        raise TransportError("ADDRESS_OUTSIDE_APPROVED_NETWORK", "BLOCKED")
    return min(addresses)


def route_kind(address):
    try:
        response = subprocess.run(["ip", "-j", "route", "get", str(address)], capture_output=True,
                                  check=True, timeout=4)
        rows = json.loads(response.stdout)
        row = rows[0] if rows else {}
        if not row.get("dev") or row.get("type") in {"unreachable", "blackhole", "prohibit", "throw"}:
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        raise TransportError("ROUTE_LOOKUP_FAILED", "BLOCKED") from None
    return "VIA_GATEWAY" if row.get("gateway") else "DIRECT_ROUTE"


def dial(address, port, timeout=4):
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    stream = socket.socket(family, socket.SOCK_STREAM)
    try:
        stream.settimeout(timeout)
        stream.connect((str(address), port))
    except BaseException:
        stream.close()
        raise
    return stream


def pinned_client(address, approved_host, approved_port):
    def factory(host, port, *, timeout, context):
        if (host, port if port is not None else 443) != (approved_host, approved_port):
            raise TransportError("RELAY_ENDPOINT_CHANGED", "BLOCKED")
        client = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
        # HTTPConnection.connect calls this factory before HTTPSConnection wraps the
        # socket with the original hostname for certificate verification and SNI.
        client._create_connection = lambda _endpoint, timeout, _source: dial(address, approved_port, timeout)
        return client
    return factory


class Site:
    def __init__(self, store, transport):
        self.store, self.transport = store, transport

    def devices(self):
        with self.store.transaction() as db:
            return [{
                "printer_alias": d["printer_id"], "printer_model": d["printer_model"],
                "pilot": d["printer_id"] == PILOT,
                "address_registered": valid_host(registered_host(d)),
                "identity_registered": d["device_serial_ref"] != UNKNOWN,
            } for d in printers(db)]

    def diagnose(self, config, *, probe=False, observe=True):
        checks = {}
        report = {"printer_alias": PILOT, "output_commands": 0, "checks": checks,
                  "missing_fields": missing(config), "live_observation": "NOT_RUN"}

        def end(state, reason):
            return {**report, "state": state, "reason": reason}

        try:
            with self.store.transaction() as db:
                device = printer(db, PILOT)
        except FactoryError:
            return end("BLOCKED", "A1_01_NOT_REGISTERED")
        if device["printer_model"] != "A1" or config["printer_alias"] not in {PILOT, UNKNOWN}:
            return end("BLOCKED", "A1_01_REGISTRY_MISMATCH")
        address = registered_host(device)
        checks["registry"] = {
            "address_registered": valid_host(address),
            "identity_registered": device["device_serial_ref"] != UNKNOWN,
        }
        checks["relay_configuration_present"] = self.transport.config.is_file()
        if not checks["registry"]["address_registered"]:
            return end("BLOCKED", "MISSING_REGISTERED_DEVICE_ADDRESS")
        if not checks["registry"]["identity_registered"]:
            return end("BLOCKED", "MISSING_REGISTERED_IDENTITY_REFERENCE")
        if report["missing_fields"]:
            return end("BLOCKED", "SITE_INPUTS_INCOMPLETE")
        if (config["printer_host"], config["device_serial_ref"]) != (address, device["device_serial_ref"]):
            return end("BLOCKED", "SITE_REGISTRY_BINDING_MISMATCH")
        if config["connection_mode"] != "CLOUD":
            return end("UNSUPPORTED", "CLOUD_PRESERVATION_REQUIRED")
        if device["connection_mode"] != "CLOUD":
            return end("BLOCKED", "REGISTRY_CLOUD_MODE_UNCONFIRMED")
        if config["monitoring_method"] != METHOD:
            return end("UNSUPPORTED", "NO_CONFIRMED_READ_ONLY_ADAPTER")
        local = self.transport.preflight(device)
        checks["read_only_adapter"] = local["state"]
        if local["state"] != "READY_FOR_READ_ONLY_PROBE":
            return end(local["state"], local["reason"])
        try:
            settings, url = self.transport._settings(device)
            if (url.hostname.casefold() != config["gateway_host"].casefold()
                or (settings.get("secret_ref") or "NONE") != config["auth_secret_ref"]
                or (settings.get("ca_file") or "NONE") != config["tls_ca_ref"]):
                return end("BLOCKED", "SITE_RELAY_BINDING_MISMATCH")
            if not probe:
                return end("READY_FOR_APPROVED_PROBE", "NETWORK_NOT_TESTED")
            printer_ip = scoped_address(address, config["gateway_network"])
            relay_scope = config["relay_network"] if config["relay_network"] != UNKNOWN else config["gateway_network"]
            relay_ip = scoped_address(url.hostname, relay_scope)
            checks["address_resolution"] = "APPROVED"
            try:
                checks["printer_route"] = route_kind(printer_ip)
            except TransportError as exc:
                checks["printer_route"] = exc.reason
            try:
                checks["relay_route"] = route_kind(relay_ip)
            except TransportError as exc:
                checks["relay_route"] = exc.reason
                return end(exc.state, exc.reason)
            checks["printer_tcp"] = "NOT_APPROVED"
            if config["printer_probe_port"] != UNKNOWN:
                try:
                    with closing(dial(printer_ip, config["printer_probe_port"])):
                        checks["printer_tcp"] = "REACHABLE"
                except OSError:
                    checks["printer_tcp"] = "UNREACHABLE"
            port = url.port if url.port is not None else 443
            with closing(dial(relay_ip, port)) as stream:
                checks["relay_tcp"] = "REACHABLE"
                with self.transport._context(settings).wrap_socket(stream, server_hostname=url.hostname):
                    checks["relay_tls"] = "VERIFIED"
        except TransportError as exc:
            return end(exc.state, exc.reason)
        except ssl.SSLError:
            return end("BLOCKED", "RELAY_TLS_VERIFICATION_FAILED")
        except OSError:
            return end("BLOCKED", "RELAY_TCP_UNREACHABLE")
        if not observe:
            return end("CONNECTIVITY_VERIFIED", "STATUS_API_NOT_TESTED")
        live = LiveTransport(self.transport.root, timeout=self.transport.timeout,
                             connection_factory=pinned_client(relay_ip, url.hostname, port))
        snapshot = Monitor(self.store, live).collect(PILOT)
        if snapshot["state"] != "FRESH" or snapshot["printer_status"] == UNKNOWN:
            report["live_observation"] = "UNVERIFIED"
            return end("UNSUPPORTED" if snapshot["state"] == "UNSUPPORTED" else "BLOCKED",
                       snapshot.get("reason", "NO_FRESH_DEVICE_STATUS"))
        report["live_observation"] = "VERIFIED"
        report["observation"] = {**snapshot, "device_serial_ref": device["device_serial_ref"]}
        return end("VERIFIED_READ_ONLY", "A1_01_STATUS_RECEIVED")


def configure_site(groups):
    commands = groups.add_parser("site").add_subparsers(dest="action", required=True)
    config = commands.add_parser("config").add_subparsers(dest="config_action", required=True)
    config.add_parser("validate").add_argument("--config", type=Path)
    commands.add_parser("devices")
    for action in ("preflight", "connectivity", "diagnostics"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--config", type=Path)
        cmd.add_argument("--probe", action="store_true", help="Probe the registered, approved A1-01 endpoints")


def execute_site(args):
    if args.action == "devices":
        return {"devices": Site(Store(), LiveTransport(ROOT)).devices(), "output_commands": 0}
    config, source = load_config(ROOT, args.config)
    if args.action == "config":
        return {"configuration_source": source, "state": "INCOMPLETE" if missing(config) else "VALID",
                "missing_fields": missing(config), "printer_alias": PILOT}
    site = Site(Store(), LiveTransport(ROOT))
    report = site.diagnose(config, probe=args.probe, observe=args.action != "connectivity")
    return {**report, "configuration_source": source}
