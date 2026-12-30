"""Transactional local registry, print queue and append-only audit."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
import sqlite3

from workers.cad.design import ROOT, now
from workers.cad.storage import FactoryError, directory, json_bytes

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS printers (
    id TEXT PRIMARY KEY, serial_ref TEXT UNIQUE, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS materials (
    printer_id TEXT REFERENCES printers(id), ams_id TEXT, slot_id TEXT, body TEXT NOT NULL,
    PRIMARY KEY (printer_id, ams_id, slot_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, idem TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL,
    request TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS unique_active_job ON jobs(request_hash) WHERE status != 'CANCELLED';
CREATE TABLE IF NOT EXISTS approvals (
    job_id TEXT REFERENCES jobs(id), printer_id TEXT REFERENCES printers(id),
    gate TEXT, state TEXT NOT NULL, scope TEXT NOT NULL,
    actor TEXT NOT NULL, role TEXT NOT NULL, evidence TEXT NOT NULL,
    expires INTEGER NOT NULL,
    PRIMARY KEY (job_id, printer_id, gate)
);
CREATE TABLE IF NOT EXISTS reservations (
    printer_id TEXT PRIMARY KEY REFERENCES printers(id), job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
    scope TEXT NOT NULL, profile_id TEXT NOT NULL, artifact_sha256 TEXT NOT NULL,
    ams_id TEXT NOT NULL, slot_id TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_device_mapping (
    printer_id TEXT PRIMARY KEY REFERENCES printers(id),
    serial_ref TEXT NOT NULL, serial_tag TEXT UNIQUE, field_tags TEXT NOT NULL,
    identity_verified INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_observations (
    printer_id TEXT PRIMARY KEY REFERENCES printers(id), revision TEXT NOT NULL,
    source TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, observed REAL, last_success REAL,
    ttl INTEGER NOT NULL, retry_after REAL, signature TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lan_observations (
    printer_id TEXT PRIMARY KEY REFERENCES printers(id), revision TEXT NOT NULL,
    source TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, observed REAL, last_success REAL,
    ttl INTEGER NOT NULL, retry_after REAL, signature TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, at TEXT NOT NULL, entity TEXT NOT NULL,
    action TEXT NOT NULL, actor TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS entity_events ON audit(entity, seq);
CREATE TRIGGER IF NOT EXISTS no_alter_audit BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT,'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS no_remove_audit BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT,'audit is append-only'); END;
"""


def encoded(data):
    return json_bytes(data).decode()


def fingerprint(data):
    return hashlib.sha256(json_bytes(data)).hexdigest()


def audit(db, entity, action, actor, data):
    db.execute(
        "INSERT INTO audit(at,entity,action,actor,body) VALUES(?,?,?,?,?)",
        (now(), entity, action, actor, encoded(data)),
    )


def history(db, entity):
    return [
        {**dict(row), "body": json.loads(row["body"])}
        for row in db.execute("SELECT * FROM audit WHERE entity=? ORDER BY seq", (entity,))
    ]


class Store:
    def __init__(self, root=ROOT, mock=False):
        root = root.resolve(strict=True)
        if not root.is_relative_to(ROOT) or (mock and root == ROOT):
            raise FactoryError("Mock storage requires a separate factory workspace subdirectory")
        var = directory(root / "var")
        home = directory(var / "queue")
        self.path = home / ("mock.sqlite3" if mock else "factory.sqlite3")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self.mock = mock
        with closing(self.connect()) as db, db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise FactoryError("SQLite WAL unavailable")
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO metadata VALUES('mode',?)", ("MOCK" if mock else "OFFLINE",))
            if db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone()[0] != ("MOCK" if mock else "OFFLINE"):
                raise FactoryError("Database mode mismatch")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def transaction(self, write=False):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
