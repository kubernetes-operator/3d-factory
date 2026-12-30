"""Local review credentials. Authenticated principals supply approval identities."""
import base64
import binascii
import hashlib
import hmac
import os
import re

from workers.cad.storage import FactoryError, directory, open_file, parse_json, revision_lock, write_json

ROLES = {"viewer", "designer", "print", "publisher", "trial", "qa", "production", "fleet", "admin"}
USERNAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}")


def password_digest(password, salt):
    return hashlib.scrypt(password, salt=salt, n=2**14, r=8, p=1).hex()


class Accounts:
    def __init__(self, root):
        self.folder = directory(directory(root / "var") / "review")
        self.path = self.folder / "accounts.json"

    def load(self):
        try:
            with open_file(self.folder, [self.path.name]) as stream:
                info = os.fstat(stream.fileno())
                if info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 128 * 1024:
                    raise FactoryError("Review accounts file must be owner-only")
                return parse_json(stream)
        except FileNotFoundError:
            return {}

    def put(self, username, password, roles, *, create=False):
        if not USERNAME.fullmatch(username) or not roles or set(roles) - ROLES:
            raise FactoryError("Invalid review account or roles")
        if not 8 <= len(password) <= 256 or "\n" in password:
            raise FactoryError("Use a password between 8 and 256 characters without newlines")
        salt = os.urandom(16)
        with revision_lock(self.folder / "accounts.lock"):
            entries = self.load()
            if create and username in entries:
                raise FactoryError("Account already exists")
            entries[username] = {"roles": sorted(set(roles)), "salt": salt.hex(),
                                 "hash": password_digest(password.encode(), salt)}
            write_json(self.path, entries)

    def rename_admin(self, source):
        with revision_lock(self.folder / "accounts.lock"):
            entries = self.load()
            if source not in entries or ("admin" in entries and source != "admin"):
                raise FactoryError("Source account missing or admin already exists")
            entry = entries.pop(source)
            entry["roles"] = sorted(set(entry["roles"]) | {"admin", "fleet"})
            entries["admin"] = entry
            write_json(self.path, entries)

    def authenticate(self, header):
        if not header.startswith("Basic ") or len(header) > 2048:
            return None
        try:
            username, password = base64.b64decode(header[6:], validate=True).decode().split(":", 1)
        except (ValueError, UnicodeError, binascii.Error):
            return None
        if not USERNAME.fullmatch(username) or len(password) > 256:
            return None
        entry = self.load().get(username)
        salt = bytes.fromhex(entry["salt"]) if entry else bytes(16)
        candidate = password_digest(password.encode(), salt)
        if entry and hmac.compare_digest(entry["hash"], candidate):
            return username, frozenset(entry["roles"])
        return None
