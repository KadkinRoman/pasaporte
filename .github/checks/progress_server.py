"""Pasaporte's revisioned progress store. Run behind a TLS reverse proxy."""

import argparse
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import time


PATH = "/pasaporte-api/progress"
ORIGIN = "https://kadkinroman.github.io"
MAX_BODY = 1024 * 1024
DB_SIZE_LIMIT = 256 * 1024 * 1024
NEW_PROFILES_PER_HOUR = 24


def profile_id(header):
    match = re.fullmatch(r"Bearer ([0-9a-f]{64})", header, re.IGNORECASE | re.ASCII)
    if match:
        return hashlib.sha256(bytes.fromhex(match[1])).digest()
    return None


def connect(path):
    conn = sqlite3.connect(path, timeout=3, isolation_level=None)
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.execute(f"PRAGMA max_page_count={DB_SIZE_LIMIT // page_size}")
    return conn


def prepare(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS progress (
            profile BLOB PRIMARY KEY, revision INTEGER NOT NULL, state TEXT NOT NULL
        ) WITHOUT ROWID""")
        conn.execute("""CREATE TABLE IF NOT EXISTS registrations (
            id INTEGER PRIMARY KEY CHECK(id=1), hour INTEGER NOT NULL, count INTEGER NOT NULL
        )""")


def snapshot(conn, profile):
    row = conn.execute("SELECT revision, state FROM progress WHERE profile=?", (profile,)).fetchone()
    if row is None:
        return {"revision": 0, "state": None}
    return {"revision": row[0], "state": json.loads(row[1])}


def save(conn, profile, revision, state):
    encoded = json.dumps(state, separators=(",", ":"), allow_nan=False, ensure_ascii=True)
    # Serialize the comparison and write across HTTP threads and other server processes.
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        if revision == 0:
            current = snapshot(conn, profile)
            if current["revision"]:
                return 409, current
            hour = int(time.time()) // 3600
            quota = conn.execute("SELECT count FROM registrations WHERE id=1 AND hour=?", (hour,)).fetchone()
            count = quota[0] if quota else 0
            if count >= NEW_PROFILES_PER_HOUR:
                return 429, {"error": "registration_limited"}
            conn.execute("INSERT OR REPLACE INTO registrations VALUES (1, ?, ?)", (hour, count + 1))
            conn.execute("INSERT INTO progress VALUES (?, 1, ?)", (profile, encoded))
        else:
            cursor = conn.execute("""UPDATE progress SET revision=revision+1, state=?
                                     WHERE profile=? AND revision=?""", (encoded, profile, revision))
            if cursor.rowcount == 0:
                return 409, snapshot(conn, profile)
    return 200, {"revision": revision + 1}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # Paths and auth-related request data must never enter the service log.
        pass

    def reply(self, status, payload=None):
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("ascii")
        self.send_response(status)
        if self.headers.get("Origin") == ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
        self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 204:
            self.send_header("Access-Control-Allow-Methods", "GET, PUT, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
        if status in (429, 503):
            delay = 3600 - int(time.time()) % 3600 if status == 429 else 3
            self.send_header("Retry-After", str(delay))
        if body:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def dispatch(self):
        if self.path != PATH:
            return self.reply(404, {"error": "not_found"})
        if self.headers.get("Origin") not in (None, ORIGIN):
            return self.reply(403, {"error": "origin"})
        if self.command == "OPTIONS":
            return self.reply(204)
        profile = profile_id(self.headers.get("Authorization", ""))
        if profile is None:
            return self.reply(401, {"error": "unauthorized"})
        try:
            if self.command == "GET":
                with closing(connect(self.server.database)) as conn:
                    result = snapshot(conn, profile)
                return self.reply(200, result)
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"error": "json_required"})
            length = self.headers.get("Content-Length", "")
            if not re.fullmatch(r"[0-9]{1,10}", length):
                return self.reply(411, {"error": "length_required"})
            if int(length) > MAX_BODY:
                return self.reply(413, {"error": "too_large"})
            raw = self.rfile.read(int(length))
            data = json.loads(raw.decode("utf-8"))
            if (len(raw) != int(length) or not isinstance(data, dict)
                    or not isinstance(data.get("state"), dict) or type(data.get("revision")) is not int
                    or type(data["state"].get("v")) is not int or data["state"]["v"] < 1
                    or not 0 <= data["revision"] < 2**53 - 1):
                raise ValueError()
            with closing(connect(self.server.database)) as conn:
                status, result = save(conn, profile, data["revision"], data["state"])
            return self.reply(status, result)
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "invalid_progress"})
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                return self.reply(507, {"error": "storage_full"})
            return self.reply(503, {"error": "storage_unavailable"})

    do_OPTIONS = do_GET = do_PUT = dispatch


def create_server(database, port):
    prepare(database)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.database = database
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8849)
    args = parser.parse_args()
    os.umask(0o077)
    with create_server(args.db, args.port) as app:
        app.serve_forever()
