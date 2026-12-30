"""Local trial workflow commands."""
from pathlib import Path

from workers.cad.storage import FactoryError, read_json

from .manager import STATE_BEFORE, TrialManager
from .quality import MAX_PHOTO


def configure_trials(groups):
    commands = groups.add_parser("trial").add_subparsers(dest="action", required=True)
    create = commands.add_parser("create")
    create.add_argument("file", type=Path)
    create.add_argument("--actor", required=True)
    commands.add_parser("list")
    show = commands.add_parser("show")
    show.add_argument("trial_id")
    for action in STATE_BEFORE:
        child = commands.add_parser(action)
        child.add_argument("trial_id")
        child.add_argument("file", type=Path, help="Explicit attestation or report JSON")
        child.add_argument("--actor", required=True)
        if action == "photo":
            child.add_argument("--image", type=Path, required=True)


def execute_trial(args):
    manager = TrialManager()
    if args.action == "list":
        return {"trials": manager.list()}
    if args.action == "show":
        return manager.view(manager.record(args.trial_id))
    data = read_json(args.file)
    if not isinstance(data, dict):
        raise FactoryError("Expected a JSON object")
    if args.action == "create":
        return manager.create(data, args.actor)
    if args.action == "photo":
        with args.image.open("rb") as stream:
            data["contents"] = stream.read(MAX_PHOTO + 1)
    return manager.apply(args.trial_id, args.action, data, args.actor)
