"""Account-scoped SQLite outbox for completed intrusion recordings."""
import argparse
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SERVER = "http://127.0.0.1:8000"
LOG = logging.getLogger("edge.outbox")


def normalize_server(value):
    parts = urlsplit(value.strip().rstrip("/"))
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
            or parts.password or parts.query or parts.fragment):
        raise ValueError("Use an HTTP(S) service URL without credentials, query or fragment.")
    if parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use HTTPS for a remote service.")
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def add_connection_options(parser):
    parser.add_argument("--server", default=os.getenv("PHOTOBLOG_SERVER", DEFAULT_SERVER))
    parser.add_argument("--username", default=os.getenv("PHOTOBLOG_USERNAME"),
                        help="Queue owner / service username (PHOTOBLOG_USERNAME)")
    parser.add_argument("--state-dir", type=Path, default=ROOT / "state")


class Outbox:
    def __init__(self, root, server, username):
        self.server = normalize_server(server)
        if not username or not username.strip():
            raise ValueError("Set PHOTOBLOG_USERNAME or --username, including for offline capture.")
        self.username = username
        scope = hashlib.sha256(json.dumps([self.server, username]).encode()).hexdigest()
        self.root = Path(root) / scope
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "outbox.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                    due REAL NOT NULL DEFAULT 0, lease TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS counters (prefix TEXT PRIMARY KEY, value INTEGER NOT NULL);
            """)
        self.recover()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def stage_dir(self, event_id):
        return self.root / str(uuid.UUID(event_id))

    def next_title(self, prefix):
        with self.db() as db:
            db.execute("INSERT INTO counters VALUES (?,1) ON CONFLICT(prefix) DO UPDATE SET value=value+1", (prefix,))
            count = db.execute("SELECT value FROM counters WHERE prefix=?", (prefix,)).fetchone()[0]
        return f"{prefix}-{count:02d}"

    def publish(self, fields):
        folder = self.stage_dir(fields["event_id"])
        for name in ("thumbnail.jpg", "clip.mp4"):
            if not (folder / name).stat().st_size:
                raise ValueError(f"Empty recording file: {name}")
        # A crash after the rename but before the INSERT is repaired by recover().
        temp = folder / "event.tmp"
        with temp.open("x", encoding="utf-8") as f:
            json.dump(fields, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(folder / "event.json")
        self._index(fields)
        LOG.info("QUEUED account=%s title=%s event=%s", self.username, fields["title"], fields["event_id"])

    def _index(self, fields):
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO events(event_id,title) VALUES (?,?)", (fields["event_id"], fields["title"]))

    def recover(self):
        # Only manifests of finalized recordings are eligible for transmission.
        for path in self.root.glob("*/event.json"):
            try:
                fields = json.loads(path.read_text(encoding="utf-8"))
                if path.parent == self.stage_dir(fields["event_id"]):
                    self._index(fields)
            except FileNotFoundError:
                continue  # concurrent cleanup
        # A process can stop just after the server acknowledgement is saved.
        # Scan existing folders, so a long history of receipts stays inexpensive.
        for folder in self.root.iterdir():
            if folder.is_dir():
                with self.db() as db:
                    done = db.execute("SELECT 1 FROM events WHERE event_id=? AND state IN ('sent','expired')",
                                      (folder.name,)).fetchone()
                if done:
                    self.cleanup(folder.name)

    def claim(self, *, due_before=None):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""
                SELECT * FROM events WHERE state IN ('pending','inflight') AND due<=?
                ORDER BY rowid LIMIT 1
            """, (now if due_before is None else due_before,)).fetchone()
            if row is None:
                return None
            claim = dict(row, lease=str(uuid.uuid4()), attempts=row["attempts"] + 1)
            db.execute("UPDATE events SET state='inflight',attempts=?,lease=?,due=? WHERE event_id=?",
                       (claim["attempts"], claim["lease"], now + 120, claim["event_id"]))
            return claim

    def finish(self, item, state, error=""):
        delay = min(300, 2 ** min(item["attempts"], 8)) if state == "pending" else 0
        with self.db() as db:
            changed = db.execute("""
                UPDATE events SET state=?,error=?,due=?,lease='' WHERE event_id=? AND lease=?
            """, (state, error, time.time() + delay, item["event_id"], item["lease"])).rowcount
        if changed and state in {"sent", "expired"}:
            self.cleanup(item["event_id"])

    def cleanup(self, event_id):
        folder = self.stage_dir(event_id)
        try:
            for name in ("event.json", "thumbnail.jpg", "clip.mp4"):
                (folder / name).unlink(missing_ok=True)
            folder.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            LOG.warning("Local cleanup deferred event=%s reason=%s", event_id, type(exc).__name__)

    def retry(self):
        with self.db() as db:
            db.execute("UPDATE events SET state='pending',due=0,error='' WHERE state IN ('failed','pending')")

    def status(self):
        with self.db() as db:
            return [dict(row) for row in db.execute(
                "SELECT event_id,title,state,attempts,error FROM events ORDER BY rowid DESC LIMIT 100")]


class Uploader:
    def __init__(self, outbox, password, session=None):
        if not password:
            raise ValueError("Set PHOTOBLOG_PASSWORD for authenticated uploads, or capture with --queue-only.")
        self.outbox = outbox
        self.password = password
        self.session = session or requests.Session()
        self.token = None

    def _send(self, item):
        from event_form import EventForm

        if self.token is None:
            response = self.session.post(self.outbox.server + "/api-token-auth/",
                data={"username": self.outbox.username, "password": self.password},
                timeout=(5, 20), allow_redirects=False)
            if response.status_code != 200:
                return response, False
            self.token = response.json()["token"]

        folder = self.outbox.stage_dir(item["event_id"])
        fields = json.loads((folder / "event.json").read_text(encoding="utf-8"))
        with (folder / "thumbnail.jpg").open("rb") as jpeg, (folder / "clip.mp4").open("rb") as clip:
            form = EventForm(fields, jpeg, clip)
            response = self.session.post(self.outbox.server + "/api/events/", data=form,
                headers={"Authorization": "Token " + self.token, "Idempotency-Key": item["event_id"],
                         "Content-Type": form.content_type}, timeout=(5, 60), allow_redirects=False)
        if response.status_code == 401:
            self.token = None
        return response, True

    def flush_once(self, *, due_before=None):
        item = self.outbox.claim(due_before=due_before)
        if item is None:
            return None
        try:
            response, submitted = self._send(item)
            status = response.status_code
            error = f"HTTP {status}"
            if submitted and status in {200, 201}:
                if response.json()["event_id"] != item["event_id"]:
                    raise ValueError("Unmatched event acknowledgement")
                state = "sent"
            elif submitted and status == 410:
                state = "expired"
            elif status >= 500 or status in {408, 425, 429} or (submitted and status == 401):
                state = "pending"
            else:
                state = "failed"
        except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
            state, error = "pending", type(exc).__name__
        except OSError as exc:
            state, error = "failed", type(exc).__name__
        self.outbox.finish(item, state, "" if state == "sent" else error)
        LOG.info("%s account=%s title=%s event=%s result=%s", state.upper(), self.outbox.username,
                 item["title"], item["event_id"], error)
        return state

    def drain(self):
        # Try each currently due event once. Leave the remaining backlog on
        # disk when the connection fails instead of keeping capture shutdown busy.
        cutoff = time.time()
        while self.flush_once(due_before=cutoff) in {"sent", "expired", "failed"}:
            pass


class UploadWorker:
    def __init__(self, uploader):
        self.uploader = uploader
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="event-upload", daemon=True)

    def _run(self):
        while not self.stop.is_set():
            if not self.uploader.flush_once():
                self.stop.wait(0.5)

    def close(self):
        self.stop.set()
        self.thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "drain", "retry"))
    add_connection_options(parser)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    box = Outbox(args.state_dir, args.server, args.username)
    if args.command != "status":
        sender = Uploader(box, os.getenv("PHOTOBLOG_PASSWORD"))
        if args.command == "retry":
            box.retry()
        sender.drain()
    print(json.dumps(box.status(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
