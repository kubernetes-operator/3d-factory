"""Disabled boundary for a future vendor-authorized ReadOnlyTransport."""
from .transport import SnapshotTransport, TransportError


class FleetHubTransport(SnapshotTransport):
    source = "FLEET_HUB_READ_ONLY"

    def preflight(self, device):
        return {"state": "UNSUPPORTED", "reason": "FLEET_HUB_TRANSPORT_DISABLED"}

    def connect(self, device):
        raise TransportError("FLEET_HUB_TRANSPORT_DISABLED", "UNSUPPORTED")
