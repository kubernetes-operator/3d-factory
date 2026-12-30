"""Factory commands for design requests and local release handoff."""
from pathlib import Path
import sys

from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, open_file, path_parts, read_json
from .design import Requests
from .manager import PURPOSES, ReleaseManager


def configure_releases(groups):
    design = groups.add_parser("design").add_subparsers(dest="action", required=True)
    for action in ("request", "parse", "generate", "review", "approve", "status", "history"):
        command = design.add_parser(action)
        command.add_argument("design_id")
        if action == "request":
            source = command.add_mutually_exclusive_group(required=True)
            source.add_argument("--text")
            source.add_argument("--file", type=Path)
            source.add_argument("--submission", help="DesignSubmission path relative to var/design/inbox")
            source.add_argument("--stdin", action="store_true")
            command.add_argument("--previous", type=int)
            command.add_argument("--version", type=int, help="Starting revision for an existing submission")
        elif action != "history":
            command.add_argument("version", type=int)
        if action == "parse":
            command.add_argument("--structured", type=Path, help="Operator-reviewed Codex/LLM JSON")
        if action in {"review", "approve"}:
            command.add_argument("--actor", required=True)
        if action == "review":
            command.add_argument("--reject", action="store_true")
        if action == "approve":
            command.add_argument("--review-sha256")
            command.add_argument("--revoke", action="store_true")

    release = groups.add_parser("release").add_subparsers(dest="action", required=True)
    for action in ("create", "validate", "preview", "approve", "package", "handoff",
                   "status", "history", "record-publication"):
        command = release.add_parser(action)
        command.add_argument("kind", choices=PURPOSES)
        if action == "create":
            command.add_argument("design_id")
            command.add_argument("version", type=int)
            command.add_argument("sku")
            command.add_argument("--settings", type=Path)
        else:
            command.add_argument("release_id")
        if action in {"create", "approve", "record-publication"}:
            command.add_argument("--actor", required=True)
        if action == "approve":
            command.add_argument("--review-sha256")
            command.add_argument("--revoke", action="store_true")
        if action == "record-publication":
            command.add_argument("url")


def execute_releases(args):
    action = args.action
    if args.group == "release":
        manager = ReleaseManager(ROOT)
        if action == "create":
            return manager.create(args.kind, args.design_id, args.version, args.sku,
                                  read_json(args.settings) if args.settings else {}, args.actor)
        return manager.operate(args.kind, args.release_id, "revoke" if getattr(args, "revoke", False) else action,
                               getattr(args, "actor", None), getattr(args, "review_sha256", None),
                               getattr(args, "url", None))

    requests = Requests(ROOT)
    key = args.design_id
    if action == "request":
        if args.submission:
            with open_file(requests.cad.inbox, path_parts(args.submission)) as source:
                raw = source.read().decode("utf-8")
        elif args.file:
            raw = args.file.read_bytes().decode("utf-8")
        elif args.stdin:
            raw = sys.stdin.buffer.read().decode("utf-8")
        else:
            raw = args.text
        return requests.request(key, raw, args.previous, args.submission, args.version)
    if action == "history":
        return requests.load(key)
    if action == "status":
        return requests.revision(requests.load(key)["versions"], args.version)
    if action == "parse":
        structured = read_json(args.structured) if args.structured else None
        if args.structured and not isinstance(structured, dict):
            raise FactoryError("Expected a structured JSON object")
        return requests.parse(key, args.version, structured)
    if action == "generate":
        return requests.generate(key, args.version)
    if action == "review":
        return requests.review(key, args.version, args.actor, args.reject)
    return requests.approve(key, args.version, args.actor, args.review_sha256, args.revoke)
