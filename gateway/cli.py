"""Local printer, queue and gateway commands."""
import argparse
from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile

from workers.cad.design import ROOT
from workers.cad.storage import json_bytes, read_json
from .artifacts import Artifacts
from .device_mapping import configure_mapping, execute_mapping
from .interface import mock_demo, offline_status
from .monitor.cli import configure_monitor, execute_monitor
from .monitor.lan import LanPilot, configure_lan
from .monitor.transport import LiveTransport
from .monitor.worker import Monitor
from .queue import GATES, PrintQueue
from .registry import Registry
from .store import Store
from .site import configure_site, execute_site
from .review.cli import configure_review, execute_review
from .releases.cli import configure_releases, execute_releases
from .trials.cli import configure_trials, execute_trial


def factory_parser():
    parser = argparse.ArgumentParser(prog="factory")
    groups = parser.add_subparsers(dest="group", required=True)
    sub = groups.add_parser("printer").add_subparsers(dest="action", required=True)
    for action in ("list", "seed", "register", "show", "update", "verify", "materials", "match"):
        child = sub.add_parser(action)
        if action in ("show", "update", "verify", "materials"):
            child.add_argument("printer_id")
        if action in ("register", "update"):
            child.add_argument("file", type=Path)
        if action in ("register", "update", "verify", "materials"):
            child.add_argument("--actor", default="local-operator")
        if action == "materials":
            child.add_argument("--record", type=Path)
        if action == "match":
            child.add_argument("job_id")
    configure_lan(sub)
    sub = groups.add_parser("queue").add_subparsers(dest="action", required=True)
    for action in ("create", "list", "show", "evaluate", "cancel", "approve", "history"):
        child = sub.add_parser(action)
        if action not in ("create", "list"):
            child.add_argument("job_id")
        if action in ("create", "cancel"):
            child.add_argument("--actor", default="local-operator")
        if action == "create":
            child.add_argument("file", type=Path)
            child.add_argument("--idempotency-key", required=True)
        if action == "approve":
            child.add_argument("gate", choices=GATES)
            child.add_argument("--printer", required=True)
            child.add_argument("--actor", required=True)
            child.add_argument("--role", required=True, choices=sorted(set(GATES.values())))
            child.add_argument("--evidence", required=True)
            child.add_argument("--ttl", type=int, default=900)
            child.add_argument("--revoke", action="store_true")
    sub = groups.add_parser("gateway").add_subparsers(dest="action", required=True)
    sub.add_parser("mock")
    configure_monitor(sub)
    configure_site(groups)
    configure_mapping(groups)
    configure_releases(groups)
    configure_review(groups)
    configure_trials(groups)
    return parser


def execute(args):
    if args.group == "trial":
        return execute_trial(args)
    if args.group == "review":
        return execute_review(args)
    if args.group in {"design", "release"}:
        return execute_releases(args)
    action = args.action
    if args.group == "mapping":
        return execute_mapping(args)
    if args.group == "site":
        return execute_site(args)
    if args.group == "gateway":
        if action == "mock":
            return mock_demo()
        if action in {"status", "preflight"} and not (args.printer_id or args.all or args.live or args.mock):
            return {**offline_status(), "database": str(Store().path.relative_to(ROOT)),
                    "read_only_device_collection": "REQUIRES_APPROVED_ENDPOINT", "state": "READY_OFFLINE"}
        return execute_monitor(args)
    store = Store()
    if args.group == "printer" and action == "lan":
        probe = args.lan_action == "tls" or getattr(args, "probe", False) or getattr(args, "live", False)
        return LanPilot(ROOT, store).run(args.lan_action, args.printer_id, args.ip, probe, args.confirm_cloud)
    if args.group == "printer" and action != "match":
        registry = Registry(store)
        if action == "list":
            return registry.list()
        if action == "seed":
            return registry.seed()
        if action == "register":
            return registry.register(read_json(args.file), args.actor)
        if action == "show":
            return {**registry.show(args.printer_id),
                    "monitoring": Monitor(store, LiveTransport(ROOT)).current(args.printer_id)}
        if action in {"update", "verify"}:
            return registry.update(args.printer_id, read_json(args.file) if action == "update" else {},
                                   args.actor, verify=action == "verify")
        if args.record:
            return registry.put_material(args.printer_id, read_json(args.record), args.actor)
        return registry.materials(args.printer_id)
    queue = PrintQueue(store, Artifacts(ROOT))
    if args.group == "printer":
        return queue.evaluate(args.job_id, persist=False)
    if action == "create":
        return queue.create(read_json(args.file), args.idempotency_key, args.actor)
    if action == "list":
        return queue.get()
    if action == "show":
        return queue.get(args.job_id)
    if action == "evaluate":
        return queue.evaluate(args.job_id)
    if action == "cancel":
        return queue.cancel(args.job_id, args.actor)
    if action == "approve":
        return queue.approve(args.job_id, args.printer, args.gate, args.actor, args.role, args.evidence, args.ttl, args.revoke)
    return queue.history(args.job_id)


def main():
    args = factory_parser().parse_args()
    try:
        result = execute(args)
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, BadZipFile) as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(json_bytes(result))
    return 0
