"""Local display transcripts. One short transaction commits a turn and its prompt projection."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3

from .chat_history import ContextStale, PAGE, PAGE_BYTES, display_reply


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ChatDatabase:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # SQLite inherits the database's permissions for the rollback journal.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chat_context (
                    sid TEXT PRIMARY KEY, seq INTEGER NOT NULL, prompt TEXT
                );
                CREATE TABLE IF NOT EXISTS chat_turn (
                    sid TEXT NOT NULL, seq INTEGER NOT NULL, turn TEXT NOT NULL, item BLOB NOT NULL,
                    PRIMARY KEY (sid, seq), UNIQUE (sid, turn)
                );
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def reset(self, sid):
        with self.connect() as db:
            db.execute("PRAGMA secure_delete=ON")
            # Keep only a tombstone for a previously committed context. Old tabs
            # cannot resume it or race a delayed write back into existence.
            db.execute("UPDATE chat_context SET seq=0, prompt=NULL WHERE sid=?", (sid,))
            db.execute("DELETE FROM chat_turn WHERE sid=?", (sid,))


class StoredHistory:
    def __init__(self, database, sid):
        self.database, self.sid, self.seq = database, sid, 0

    def restore(self):
        with self.database.connect() as db:
            row = db.execute("SELECT seq, prompt FROM chat_context WHERE sid=?", (self.sid,)).fetchone()
        if row is None:
            return None
        if row[1] is None:
            raise ContextStale("上下文已清空")
        self.seq = row[0]
        return json.loads(row[1])

    def append(self, turn, question, reply, prompt):
        seq = self.seq + 1
        item = {"seq": seq, "turn": turn, "question": question, "reply": display_reply(reply)}
        with self.database.connect() as db:
            if self.seq:
                changed = db.execute("""UPDATE chat_context SET seq=?, prompt=?
                    WHERE sid=? AND seq=? AND prompt IS NOT NULL""", (seq, _encode(prompt), self.sid, self.seq))
            else:
                changed = db.execute("INSERT OR IGNORE INTO chat_context(sid,seq,prompt) VALUES(?,?,?)",
                                     (self.sid, seq, _encode(prompt)))
            if changed.rowcount != 1:
                raise ContextStale("对话已更新")
            db.execute("INSERT INTO chat_turn(sid,seq,turn,item) VALUES(?,?,?,?)",
                       (self.sid, seq, turn, _encode(item).encode("utf-8", "replace")))
        self.seq = seq
        return seq

    def contains(self, turn):
        with self.database.connect() as db:
            return db.execute("SELECT 1 FROM chat_turn WHERE sid=? AND turn=?", (self.sid, turn)).fetchone() is not None

    def completed(self, turn):
        with self.database.connect() as db:
            row = db.execute("SELECT item FROM chat_turn WHERE sid=? AND turn=?", (self.sid, turn)).fetchone()
        if row:
            item = json.loads(row[0])
            return {**item["reply"], "history_seq": item["seq"]}
        return None

    def page(self, before=None, after=None):
        ascending = after is not None
        clause = "seq > ? ORDER BY seq ASC" if ascending else "seq < ? ORDER BY seq DESC"
        cursor = after if ascending else (before or 2**53)
        items, size = [], 0
        with self.database.connect() as db:
            db.execute("BEGIN")  # Rows and both page-boundary flags share one snapshot.
            rows = db.execute(f"SELECT item FROM chat_turn WHERE sid=? AND {clause} LIMIT ?", (self.sid, cursor, PAGE))
            for (raw,) in rows:
                if items and size + len(raw) > PAGE_BYTES:
                    break
                items.append(json.loads(raw))
                size += len(raw)
            if not ascending:
                items.reverse()
            first = items[0]["seq"] if items else (after + 1 if ascending else cursor)
            last = items[-1]["seq"] if items else (after if ascending else cursor - 1)
            older, newer = db.execute("""
                SELECT EXISTS(SELECT 1 FROM chat_turn WHERE sid=? AND seq<?),
                       EXISTS(SELECT 1 FROM chat_turn WHERE sid=? AND seq>?)
            """, (self.sid, first, self.sid, last)).fetchone()
        return {"items": items, "older": bool(older), "newer": bool(newer)}
