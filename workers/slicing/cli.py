"""CLI for review-only slicing and production estimates."""
import argparse
import sys
from zipfile import BadZipFile

from workers.cad.storage import json_bytes
from workers.render.cli import bounded

from .worker import SlicingWorker


def main():
    parser = argparse.ArgumentParser(prog="slicing")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preflight")
    profiles = commands.add_parser("profiles")
    profiles.add_argument("--printer")
    profiles.add_argument("--profile")
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument("product_id")
    cleanup.add_argument("design_version", type=int)
    cleanup.add_argument("sku")
    cleanup.add_argument("--profile", required=True)
    cleanup.add_argument("--apply", action="store_true")
    for command in ("submit", "status", "verify", "batch", "compare"):
        child = commands.add_parser(command)
        child.add_argument("product_id")
        child.add_argument("design_version", type=int)
        child.set_defaults(sku=None, printer=None, profile=None, timeout=300)
        if command != "batch":
            child.add_argument("sku", nargs=None if command == "submit" else "?")
        if command != "compare":
            child.add_argument("--profile")
            child.add_argument("--printer")
        if command in {"submit", "batch"}:
            child.add_argument("--timeout", type=bounded(1, 1800), default=300)
    args = parser.parse_args()
    try:
        worker = SlicingWorker()
        if args.command == "preflight":
            output = worker.preflight()
        elif args.command == "profiles":
            output = {"profiles": [
                worker.profiles.load(key)[0] for key in worker.profiles.select(args.profile, args.printer)
            ]}
        elif args.command == "compare":
            output = worker.compare(args.product_id, args.design_version, args.sku)
        elif args.command == "cleanup":
            output = worker.cleanup(args.product_id, args.design_version, args.sku, args.profile, args.apply)
        else:
            if args.command == "submit" and args.profile is None and args.printer is None:
                parser.error("submit requires --profile or --printer")
            action = "submit" if args.command in {"submit", "batch"} else args.command
            output = worker.walk(
                args.product_id, args.design_version, args.sku, args.profile, args.printer, action, args.timeout,
            )
    except (ValueError, OSError, KeyError, TypeError, BadZipFile) as exc:
        print(f"slicing: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(json_bytes(output))
    return 0
