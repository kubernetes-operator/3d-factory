"""Command line for the Kubernetes GPU Render Worker."""
import argparse
import sys

from workers.cad.storage import json_bytes

from .kubernetes import IMAGE, NODE, pod_spec
from .worker import RenderWorker


def bounded(low, high):
    def parse(value):
        try:
            result = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("expected an integer") from exc
        if not low <= result <= high:
            raise argparse.ArgumentTypeError(f"expected {low}..{high}")
        return result
    return parse


def main():
    parser = argparse.ArgumentParser(prog="render")
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("preflight")
    preflight.add_argument("--node", choices=[NODE], default=NODE)
    preflight.add_argument("--manifest-only", action="store_true", help="Print local Pod configuration")
    for command in ("submit", "status", "verify", "batch"):
        child = commands.add_parser(command)
        child.add_argument("design_id")
        child.add_argument("version", type=int)
        child.set_defaults(sku=None)
        if command != "batch":
            child.add_argument("sku", nargs=None if command == "submit" else "?")
        if command in {"submit", "batch"}:
            child.add_argument("--node", choices=[NODE], default=NODE)
            child.add_argument("--samples", type=bounded(1, 512), default=32)
            child.add_argument("--wait-seconds", type=bounded(1, 300), default=120)
            child.add_argument("--render-seconds", type=bounded(1, 1200), default=600)
    args = parser.parse_args()
    try:
        if args.command == "preflight" and args.manifest_only:
            value = pod_spec("0" * 32, IMAGE, 1020)
        else:
            worker = RenderWorker()
            if args.command == "preflight":
                value = worker.preflight()
            elif args.command in {"submit", "batch"}:
                value = worker.walk(
                    args.design_id, args.version, args.sku, "submit",
                    args.samples, args.wait_seconds, args.render_seconds,
                )
            else:
                value = worker.walk(args.design_id, args.version, args.sku, args.command)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"render: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(json_bytes(value))
    return 0
