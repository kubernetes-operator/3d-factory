"""Local monitoring commands. Only an explicit live request can reach a provisioned relay."""
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, directory
from gateway.registry import Registry
from gateway.store import Store

from .transport import LiveTransport, MockTransport
from .worker import FIELDS, Monitor


def configure_monitor(commands):
    for action in ("discover", "preflight", "connect", "status", "monitor", "capabilities", "materials", "disconnect"):
        parser = commands.add_parser(action)
        selector = parser.add_mutually_exclusive_group()
        selector.add_argument("printer_id", nargs="?")
        selector.add_argument("--all", action="store_true")
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument("--mock", action="store_true")
        modes.add_argument("--live", action="store_true")


def execute_monitor(args):
    selected = args.printer_id or (None if args.all or args.action == "discover" else "A1-01")
    if args.mock:
        root = directory(directory(directory(ROOT / "var") / "gateway") / "mock-monitor")
        store = Store(root, mock=True)
        Registry(store).seed()
        transport = MockTransport()
    else:
        store, transport = Store(), LiveTransport(ROOT)
    monitor = Monitor(store, transport)
    action = args.action
    if action in {"discover", "preflight"}:
        rows = monitor.discover(selected)
    else:
        if action in {"connect", "monitor"} and not (args.live or args.mock):
            raise FactoryError("Choose --mock or explicitly authorize --live")
        rows = []
        for device in monitor.devices(selected):
            key = device["printer_id"]
            if action == "disconnect":
                snapshot = monitor.disconnect(key)
            elif args.mock or args.live:
                snapshot = monitor.collect(key)
            else:
                snapshot = monitor.current(key)
            if action == "capabilities":
                keep = {"capabilities"}
            elif action == "materials":
                keep = {field for field in FIELDS if field.startswith(("ams_", "filament_"))}
            else:
                keep = set(snapshot)
            common = {"printer_id", "printer_model", "state", "data_source", "reason", "observed_at",
                      "last_success_at", "conflicts", "field_sources", "collection"}
            rows.append({name: value for name, value in snapshot.items() if name in common | keep})
    return {"mode": "MOCK" if args.mock else "LIVE_READ_ONLY" if args.live else "LOCAL",
            "dispatch_enabled": False, "output_commands": 0, "devices": rows}
