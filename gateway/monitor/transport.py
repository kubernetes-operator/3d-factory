"""Transport contract. The live adapter reads an explicitly approved telemetry relay."""
from contextlib import closing
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import stat
from typing import Protocol
from urllib.parse import urlsplit

from gateway.registry import UNKNOWN
from workers.cad.storage import parse_json


class TransportError(ValueError):
    def __init__(self, reason, state="ERROR", retryable=False):
        super().__init__(reason)
        self.reason = reason
        self.state = state
        self.retryable = retryable


class ReadOnlyTransport(Protocol):
    source: str

    def discover(self, devices: list[dict]) -> list[dict]: ...
    def preflight(self, device: dict) -> dict: ...
    def connect(self, device: dict) -> dict: ...
    def get_identity(self, session: dict) -> dict: ...
    def get_status(self, session: dict) -> dict: ...
    def get_capabilities(self, session: dict) -> dict: ...
    def get_materials(self, session: dict) -> dict: ...
    def disconnect(self, session: dict) -> None: ...


CAPABILITIES = {
    "A1": {"toolheads": "SINGLE", "external_spool": True},
    "P1S": {"toolheads": "SINGLE", "external_spool": True},
    "P2S": {"toolheads": "SINGLE", "external_spool": True},
    "X2D": {"toolheads": "DUAL", "external_spool": True},
}


def valid_host(value):
    if not isinstance(value, str) or value == UNKNOWN:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", value) is not None
    return True


class SnapshotTransport:
    def discover(self, devices):
        found = {}
        for device in devices:
            key = device["printer_id"]
            if key not in found:
                found[key] = {
                    "printer_id": key, "printer_model": device["printer_model"], **self.preflight(device),
                }
        return list(found.values())

    def get_identity(self, session):
        return session["identity"]

    def get_status(self, session):
        return session["status"]

    def get_capabilities(self, session):
        return session.get("capabilities", {})

    def get_materials(self, session):
        return session.get("materials", {})

    def disconnect(self, session):
        session.clear()


class MockTransport(SnapshotTransport):
    source = "MOCK"

    def preflight(self, device):
        return {"state": "READY_MOCK"}

    def connect(self, device):
        return {
            "identity": {"printer_id": device["printer_id"], "printer_model": device["printer_model"],
                         "device_serial_ref": device["device_serial_ref"], "firmware_version": "01.00.00.00"},
            "status": {"connection_status": "ONLINE", "printer_status": "IDLE",
                       "nozzle_temperature": 24, "bed_temperature": 23, "ams_attached": False},
            "capabilities": {"status": True, "materials": False},
            "materials": {},
        }


class LiveTransport(SnapshotTransport):
    source = "LIVE_HTTPS_READ_ONLY"

    def __init__(self, workspace, timeout=4, connection_factory=None):
        self.root = workspace
        self.config = workspace / "var/gateway/monitor-endpoints.json"
        self.secrets = workspace / "var/gateway/secrets"
        self.timeout = timeout
        self.connection_factory = connection_factory

    def _settings(self, device):
        if device["printer_id"] != "A1-01" or device["printer_model"] != "A1":
            raise TransportError("PILOT_A1_01_ONLY", "UNSUPPORTED")
        if device["ip_address"] == UNKNOWN and not valid_host(device.get("monitor_host")):
            raise TransportError("MISSING_REGISTERED_DEVICE_ADDRESS", "BLOCKED")
        if not device["device_serial_ref"].startswith("ref:"):
            raise TransportError("MISSING_REGISTERED_IDENTITY_REFERENCE", "BLOCKED")
        try:
            fd = os.open(self.config, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise ValueError
                config = parse_json(stream)["A1-01"]
        except FileNotFoundError:
            raise TransportError("MISSING_APPROVED_READ_ONLY_ENDPOINT", "BLOCKED") from None
        except (ValueError, OSError, KeyError, TypeError):
            raise TransportError("INVALID_MONITOR_CONFIGURATION", "BLOCKED") from None
        if not isinstance(config, dict) or config.get("approved") is not True:
            raise TransportError("READ_ONLY_ENDPOINT_NOT_APPROVED", "BLOCKED")
        if config.get("kind") != "HTTPS_TELEMETRY_RELAY_V1":
            raise TransportError("UNSUPPORTED_READ_ONLY_TRANSPORT", "UNSUPPORTED")
        address = device.get("monitor_host", UNKNOWN)
        if not valid_host(address):
            address = device["ip_address"]
        if config.get("device_address") != address or config.get("device_serial_ref") != device["device_serial_ref"]:
            raise TransportError("RELAY_BINDING_MISMATCH", "BLOCKED")
        try:
            url = urlsplit(config["url"])
            if (url.scheme != "https" or not valid_host(url.hostname) or url.username or url.password
                or url.query or url.fragment or not url.path.startswith("/")
                or re.search(r"[\x00-\x20]", url.path)):
                raise ValueError
            _ = url.port
        except (ValueError, AttributeError, TypeError, KeyError):
            raise TransportError("INVALID_HTTPS_ENDPOINT", "BLOCKED") from None
        ca_name, secret_name = config.get("ca_file"), config.get("secret_ref")
        if ca_name is not None and not self._simple_name(ca_name):
            raise TransportError("INVALID_CA_REFERENCE", "BLOCKED")
        if secret_name is not None and not self._simple_name(secret_name):
            raise TransportError("INVALID_SECRET_REFERENCE", "BLOCKED")
        return config, url

    @staticmethod
    def _simple_name(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value) is not None

    def _secret(self, name):
        if name is None:
            return None
        try:
            folder = os.open(self.secrets, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            finally:
                os.close(folder)
            with os.fdopen(fd, "r", encoding="ascii") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise ValueError
                value = stream.read(4097).strip()
                if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", value):
                    raise ValueError
                return value
        except (OSError, ValueError):
            raise TransportError("SECRET_UNAVAILABLE_OR_INSECURE", "BLOCKED") from None

    def preflight(self, device):
        try:
            config, _ = self._settings(device)
            self._context(config)
            self._secret(config.get("secret_ref"))
        except TransportError as exc:
            return {"state": exc.state, "reason": exc.reason}
        return {"state": "READY_FOR_READ_ONLY_PROBE"}

    def _context(self, config):
        try:
            ca = config.get("ca_file")
            return ssl.create_default_context(cafile=str(self.secrets / ca) if ca else None)
        except (ssl.SSLError, OSError):
            raise TransportError("CA_TRUST_CONFIGURATION_INVALID", "BLOCKED") from None

    def connect(self, device):
        config, url = self._settings(device)
        context = self._context(config)
        headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
        secret = self._secret(config.get("secret_ref"))
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        try:
            connect = self.connection_factory or http.client.HTTPSConnection
            with closing(connect(url.hostname, url.port, timeout=self.timeout, context=context)) as client:
                client.request("GET", url.path, headers=headers)
                response = client.getresponse()
                if response.status in (401, 403):
                    raise TransportError("AUTHENTICATION_FAILED")
                if response.status in (429, 502, 503, 504):
                    raise TransportError("NETWORK_UNAVAILABLE", "OFFLINE", retryable=True)
                if response.status != 200:
                    raise TransportError("READ_ONLY_GET_UNAVAILABLE", "UNSUPPORTED")
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise TransportError("TELEMETRY_TOO_LARGE")
        except ssl.SSLCertVerificationError:
            raise TransportError("TLS_VERIFICATION_FAILED") from None
        except (TimeoutError, socket.timeout):
            raise TransportError("NETWORK_TIMEOUT", "OFFLINE", retryable=True) from None
        except (OSError, http.client.HTTPException):
            raise TransportError("NETWORK_UNAVAILABLE", "OFFLINE", retryable=True) from None
        try:
            snapshot = json.loads(payload)
            if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1
                or any(not isinstance(snapshot.get(key, {}), dict) for key in
                       ("identity", "status", "capabilities", "materials"))
                or not snapshot.get("identity") or not snapshot.get("status")):
                raise ValueError
        except (ValueError, TypeError):
            raise TransportError("INVALID_TELEMETRY") from None
        return snapshot
