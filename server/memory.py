"""YaGPT: local append-only recipe store. Requires Python 3.10+."""
import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import unicodedata
from urllib.parse import parse_qs, urlsplit


def fold(text):
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold().replace("ё", "е")


def setup(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    auth = folder / "token"
    if not auth.exists():
        with auth.open("x", encoding="ascii") as out:
            out.write(secrets.token_hex(32))
    token = auth.read_text(encoding="ascii").strip()
    if not re.fullmatch("[0-9a-f]{64}", token):
        raise ValueError("Invalid local token file")
    db = folder / "recipes.db"
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS recipes (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS additions (
                id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL REFERENCES recipes(id),
                request_id TEXT NOT NULL UNIQUE, ingredients TEXT NOT NULL,
                normalized TEXT NOT NULL, added_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS additions_by_recipe ON additions(recipe_id, id);
        """)
    return token, db


def append(db, data):
    if not isinstance(data, dict) or set(data) != {"name", "ingredients", "request_id"}:
        raise ValueError
    name, items, key = data["name"], data["ingredients"], data["request_id"]
    if not isinstance(name, str) or not name.strip() or len(name) > 160:
        raise ValueError
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", key):
        raise ValueError
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError
    if any(not isinstance(i, str) or not i.strip() or len(i) > 512 for i in items):
        raise ValueError
    packed = json.dumps([i.strip() for i in items], ensure_ascii=False)
    db.execute("BEGIN IMMEDIATE")
    prior = db.execute("""SELECT r.id, r.normalized, a.ingredients FROM additions a
        JOIN recipes r ON a.recipe_id=r.id WHERE a.request_id=?""", (key,)).fetchone()
    if prior:
        if prior[1:] != (fold(name), packed):
            return 409, {"error": "request_id reused with different data"}
        return 200, {"id": prior[0], "added": False}
    db.execute("INSERT OR IGNORE INTO recipes(name,normalized) VALUES(?,?)",
               (name.strip(), fold(name)))
    rid = db.execute("SELECT id FROM recipes WHERE normalized=?", (fold(name),)).fetchone()[0]
    db.execute("""INSERT INTO additions(recipe_id,request_id,ingredients,normalized)
        VALUES(?,?,?,?)""", (rid, key, packed, fold(" ".join(items))))
    return 201, {"id": rid, "added": True}


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No recipes, queries or headers in logs.

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def reply(self, status, result):
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self, db):
        url = urlsplit(self.path)
        if self.command == "GET" and url.path == "/health":
            db.execute("SELECT 1 FROM recipes LIMIT 1").fetchone()
            return 200, {"status": "ok", "service": "yagpt-recipes"}
        auth = self.headers.get("Authorization", "").encode()
        if not secrets.compare_digest(auth, self.server.auth):
            return 401, {"error": "unauthorized"}
        if self.command == "POST" and url.path == "/recipes":
            if self.headers.get_content_type() != "application/json":
                return 415, {"error": "expected JSON"}
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 32768:
                return 413, {"error": "invalid body size"}
            return append(db, json.loads(self.rfile.read(n).decode()))
        if self.command == "GET" and url.path == "/recipes":
            query = fold(parse_qs(url.query).get("q", [""])[0])
            rows = db.execute("""SELECT r.id, r.name, MAX(a.id) FROM recipes r
                JOIN additions a ON r.id=a.recipe_id
                GROUP BY r.id HAVING instr(r.normalized,?) OR MAX(instr(a.normalized,?))
                ORDER BY MAX(a.id) DESC LIMIT 50""", (query, query))
            return 200, {"recipes": [{"id": i, "name": name} for i, name, _ in rows]}
        if self.command == "GET" and re.fullmatch(r"/recipes/[0-9]{1,18}", url.path):
            rid = int(url.path.split("/")[-1])
            rows = db.execute("""SELECT r.name,a.ingredients,a.added_utc FROM recipes r
                JOIN additions a ON r.id=a.recipe_id WHERE r.id=? ORDER BY a.id""", (rid,)).fetchall()
            if rows:
                return 200, {"id": rid, "name": rows[0][0], "updated_utc": rows[-1][2],
                             "ingredients": [i for _, packed, _ in rows for i in json.loads(packed)]}
        return 404, {"error": "not found"}

    def do_GET(self):
        try:
            with contextlib.closing(sqlite3.connect(self.server.db)) as db, db:
                status, result = self.dispatch(db)
        except (ValueError, RecursionError):
            status, result = 400, {"error": "invalid input"}
        except sqlite3.Error:
            status, result = 503, {"error": "storage unavailable"}
        self.reply(status, result)

    do_POST = do_GET


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data")
    parser.add_argument("--port", type=int, default=28761)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), API) as server:
        token, server.db = setup(args.data)
        server.auth = ("Bearer " + token).encode()
        print(server.server_port, flush=True)
        server.serve_forever()
