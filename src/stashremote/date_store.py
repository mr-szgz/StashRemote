"""Persistent, per-instance modification dates for saved profiles."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import time


class DateStore:
    def __init__(self, settings, uid, url, mappings):
        self.path = Path(settings.fileName()).with_name("modification-dates.sqlite3")
        self.uid = uid
        self.scope = sha256(
            json.dumps([url, mappings], sort_keys=True).encode()
        ).digest()
        self.lock = Lock()
        self.active = True
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS dates (
                    instance TEXT, scope BLOB, kind TEXT, path TEXT,
                    expires REAL, data TEXT, times BLOB,
                    PRIMARY KEY (instance, kind, path)
                )
            """)
            db.execute(
                "DELETE FROM dates WHERE expires <= ? OR (instance = ? AND scope != ?)",
                (time(), uid, self.scope),
            )
            db.commit()

    def read(self, kind):
        with closing(sqlite3.connect(self.path)) as db:
            for path, expires, data, times in db.execute(
                "SELECT path, expires, data, times FROM dates "
                "WHERE instance = ? AND scope = ? AND kind = ? AND expires > ?",
                (self.uid, self.scope, kind, time()),
            ):
                yield path, expires, json.loads(data), times

    def write(self, kind, rows):
        with self.lock:
            if not self.active:
                return
            with closing(sqlite3.connect(self.path)) as db:
                db.executemany(
                    "INSERT OR REPLACE INTO dates VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        (
                            self.uid,
                            self.scope,
                            kind,
                            path,
                            expires,
                            json.dumps(data),
                            times,
                        )
                        for path, expires, data, times in rows
                    ),
                )
                db.commit()

    def clear(self):
        with self.lock:
            self.active = False
            with closing(sqlite3.connect(self.path)) as db:
                db.execute("DELETE FROM dates WHERE instance = ?", (self.uid,))
                db.commit()
