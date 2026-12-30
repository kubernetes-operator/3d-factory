"""Manage owner-local review accounts and run the review server."""
import base64
from getpass import getpass
from ipaddress import ip_network
import re
import sys
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from workers.cad.design import ROOT
from workers.cad.storage import FactoryError

from .auth import Accounts, ROLES
from .http import ReviewApp
from .workspace import build


class ReviewServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    multithread = True


class ReviewHandler(WSGIRequestHandler):
    def setup(self):
        self.request.settimeout(30)
        super().setup()

    def log_message(self, *_args):
        pass


def configure_review(groups):
    commands = groups.add_parser("review").add_subparsers(dest="action", required=True)
    user = commands.add_parser("user")
    user.add_argument("username")
    user.add_argument("--role", choices=sorted(ROLES), action="append", required=True)
    build_command = commands.add_parser("build", help="Generate CAD from a reviewed web brief")
    build_command.add_argument("brief_id")
    commands.add_parser("rename-admin").add_argument("source")
    check = commands.add_parser("check")
    check.add_argument("username")
    check.add_argument("--verify", action="store_true", help="Check a password entered in the terminal")
    serve = commands.add_parser("serve")
    serve.add_argument("--host", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1")
    serve.add_argument("--allow-from", action="append", default=[], metavar="CIDR")
    serve.add_argument("--allowed-host", action="append", default=[], metavar="HOST")
    serve.add_argument("--port", type=int, default=8765)


def read_password(prompt):
    if not sys.stdin.isatty():
        raise FactoryError("Use an interactive terminal to enter the review password")
    return getpass(prompt)


def execute_review(args):
    if args.action == "build":
        return build(ROOT, args.brief_id)
    accounts = Accounts(ROOT)
    if args.action == "rename-admin":
        accounts.rename_admin(args.source)
        return {"state": "ACCOUNT_RENAMED", "user": "admin"}
    if args.action == "check":
        entries = accounts.load()
        entry = entries.get(args.username)
        if entry is None:
            return {"state": "ACCOUNT_MISSING", "store": str(accounts.path)}
        state = "ACCOUNT_PRESENT"
        if args.verify:
            password = read_password("Review password: ")
            encoded = base64.b64encode(f"{args.username}:{password}".encode()).decode()
            state = "AUTHENTICATED" if accounts.authenticate(f"Basic {encoded}") else "INVALID_PASSWORD"
        return {"state": state, "store": str(accounts.path), "roles": sorted(entry["roles"])}
    if args.action == "user":
        password = read_password("Review password: ")
        if password != read_password("Confirm password: "):
            raise FactoryError("Password confirmation differs")
        accounts.put(args.username, password, args.role)
        return {"state": "ACCOUNT_SAVED", "user": args.username, "roles": sorted(set(args.role))}
    if not 1024 <= args.port <= 65535 or not accounts.load():
        raise FactoryError("Configure a review account and choose a port between 1024 and 65535")
    if bool(args.allow_from) != bool(args.allowed_host) or (args.allow_from and args.host != "0.0.0.0"):
        raise FactoryError("LAN access requires a wildcard bind and both client CIDRs and allowed hosts")
    if any(not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?", host)
           for host in args.allowed_host):
        raise FactoryError("Allowed hosts must be IPv4 addresses or DNS names without a port")
    try:
        networks = [ip_network(value) for value in args.allow_from]
    except ValueError as exc:
        raise FactoryError("Invalid review client CIDR") from exc
    if any(network.version != 4 or not network.prefixlen for network in networks):
        raise FactoryError("Choose a restricted IPv4 client range")
    app = ReviewApp(ROOT, args.port, accounts=accounts, hosts=args.allowed_host, networks=networks)
    with make_server(args.host, args.port, app, ReviewServer, ReviewHandler) as server:
        print(f"Review server listening on {args.host}:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return {"state": "STOPPED"}
