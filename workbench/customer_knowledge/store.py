"""Persist enterprise documents, versions, and their searchable evidence."""

import base64
import binascii
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .extract import EXTENSIONS, Extractor, Unreadable


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, enterprise INTEGER NOT NULL, owner INTEGER NOT NULL,
    conversation TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
    latest TEXT, current TEXT, updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_scope ON documents(enterprise, conversation, owner, archived, updated);
CREATE TABLE IF NOT EXISTS versions (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id),
    number INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, digest TEXT NOT NULL,
    data BLOB NOT NULL, status TEXT NOT NULL, problem TEXT, missing TEXT NOT NULL DEFAULT '[]',
    lease TEXT, lease_until INTEGER, created INTEGER NOT NULL, UNIQUE(document_id, number)
);
CREATE INDEX IF NOT EXISTS versions_jobs ON versions(status, lease_until, created);
CREATE TABLE IF NOT EXISTS parts (
    id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id), ordinal INTEGER NOT NULL,
    locator TEXT NOT NULL, page INTEGER, text TEXT NOT NULL, UNIQUE(version_id, ordinal)
);
"""
VISIBLE = "d.enterprise = ? AND d.archived = 0 AND (d.conversation = '' OR (d.conversation = ? AND d.owner = ?))"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Actor:
    enterprise: int
    member: int
    role: str


class Problem(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


class Library:
    def __init__(self, database, max_bytes):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.extractor = Extractor()
        self.parser_lock = threading.Lock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def document(db, actor, document_id, conversation=""):
        row = db.execute(
            f"SELECT d.* FROM documents d WHERE {VISIBLE} AND d.id = ?",
            (actor.enterprise, conversation, actor.member, document_id),
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return row

    @staticmethod
    def metadata(db, document_id):
        row = db.execute(
            """SELECT d.id, d.title, d.updated, d.conversation, d.latest AS latest_version_id,
                      d.current AS version_id, v.status, v.problem, v.missing, v.name, v.number
               FROM documents d JOIN versions v ON v.id = d.latest WHERE d.id = ?""",
            (document_id,),
        ).fetchone()
        return {**row, "missing": json.loads(row["missing"])}

    def documents(self, actor, params):
        search = text_param(params, "query", 120, "")
        status = params.get("status", "")
        if status not in ("", "ready", "processing", "failed"):
            raise Problem(400, "invalid_request")
        offset = params.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= 100_000:
            raise Problem(400, "invalid_request")
        status_sql = {
            "": "", "ready": " AND d.current IS NOT NULL",
            "processing": " AND v.status IN ('queued','working')", "failed": " AND v.status = 'failed'",
        }[status]
        with self.connect() as db:
            rows = db.execute(
                """SELECT d.id FROM documents d JOIN versions v ON v.id = d.latest
                   WHERE d.enterprise = ? AND d.conversation = '' AND d.archived = 0
                     AND (? = '' OR instr(lower(d.title), lower(?)) > 0)"""
                + status_sql + " ORDER BY d.updated DESC, d.id LIMIT 51 OFFSET ?",
                (actor.enterprise, search, search, offset),
            ).fetchall()
            return {
                "documents": [self.metadata(db, row["id"]) for row in rows[:50]],
                "next_offset": offset + 50 if len(rows) > 50 else None,
                "max_bytes": self.max_bytes,
                "can_manage": actor.role == "admin",
            }

    def upload(self, actor, params, *, conversation="", target=None):
        name = filename(text_param(params, "name", 220))
        if ("text" in params) == ("file" in params):
            raise Problem(400, "invalid_request")
        try:
            data = (text_param(params, "text", self.max_bytes).encode("utf-8")
                    if "text" in params else base64.b64decode(text_param(params, "file", self.max_bytes * 2), validate=True))
        except (binascii.Error, UnicodeError) as error:
            raise Problem(400, "invalid_format") from error
        title = text_param(params, "title", 140, PurePosixPath(name).stem[:140])
        return self.save(actor, title, name, data, conversation, target,
                         text_param(params, "expected_version_id", 64, ""))

    def save(self, actor, title, name, data, conversation="", target=None, expected=""):
        if not conversation and actor.role != "admin":
            raise Problem(403, "forbidden")
        if not data or len(data) > self.max_bytes:
            raise Problem(413, "file_limit")
        mime = EXTENSIONS.get(PurePosixPath(name).suffix.lower())
        if mime is None:
            raise Problem(415, "invalid_format")
        digest = hashlib.sha256(data).hexdigest()
        now = int(time.time())
        with self.connect(write=True) as db:
            if target:
                current = self.document(db, actor, target)
                current_version = db.execute(
                    "SELECT number, digest FROM versions WHERE id = ?", (current["latest"],)
                ).fetchone()
                if current_version["digest"] == digest:
                    return self.metadata(db, target)
                if expected != current["latest"]:
                    raise Problem(409, "version_changed")
                document_id, number = target, current_version["number"] + 1
            else:
                duplicate = db.execute(
                    """SELECT d.id FROM documents d JOIN versions v ON v.id = d.latest
                       WHERE d.enterprise = ? AND d.conversation = ? AND d.archived = 0
                         AND (? = '' OR d.owner = ?) AND v.digest = ? LIMIT 1""",
                    (actor.enterprise, conversation, conversation, actor.member, digest),
                ).fetchone()
                if duplicate:
                    return self.metadata(db, duplicate["id"])
                document_id, number = "doc_" + uuid4().hex, 1
                db.execute("INSERT INTO documents(id, enterprise, owner, conversation, title, updated) VALUES(?,?,?,?,?,?)",
                           (document_id, actor.enterprise, actor.member, conversation, title, now))
            version = "ver_" + uuid4().hex
            db.execute(
                """INSERT INTO versions(id, document_id, number, name, mime, digest, data, status, created)
                   VALUES(?,?,?,?,?,?,?,'queued',?)""",
                (version, document_id, number, name, mime, digest, data, now),
            )
            db.execute("UPDATE documents SET latest = ?, updated = ? WHERE id = ?", (version, now, document_id))
            return self.metadata(db, document_id)

    def manage(self, actor, params, action):
        if actor.role != "admin":
            raise Problem(403, "forbidden")
        document_id = text_param(params, "id", 64)
        if action == "replace":
            return self.upload(actor, params, target=document_id)
        with self.connect(write=True) as db:
            row = self.document(db, actor, document_id)
            if action == "archive":
                db.execute("UPDATE documents SET archived = 1, updated = ? WHERE id = ?",
                           (int(time.time()), document_id))
                return {"id": document_id}
            db.execute("UPDATE versions SET status = 'queued', problem = NULL WHERE id = ? AND status = 'failed'",
                       (row["latest"],))
            return self.metadata(db, document_id)

    def promote(self, actor, source_id, conversation):
        if actor.role != "admin":
            raise Problem(403, "forbidden")
        with self.connect() as db:
            source = self.find_source(db, actor, source_id, conversation, blob=True)
            if not source["conversation"]:
                raise Problem(400, "invalid_request")
        return self.save(actor, source["title"], source["name"], source["data"])

    def process(self, version=None):
        with self.parser_lock:
            return self.process_one(version)

    def process_one(self, version):
        lease = uuid4().hex
        now = int(time.time())
        with self.connect(write=True) as db:
            row = db.execute(
                """SELECT v.id, v.document_id, v.name, v.data FROM versions v JOIN documents d ON d.latest = v.id
                   WHERE d.archived = 0 AND (v.status = 'queued' OR (v.status = 'working' AND v.lease_until < ?))
                     AND (? IS NULL OR v.id = ?) ORDER BY v.created, v.id LIMIT 1""", (now, version, version),
            ).fetchone()
            if row is None:
                return False
            db.execute("UPDATE versions SET status = 'working', lease = ?, lease_until = ? WHERE id = ?",
                       (lease, now + 600, row["id"]))

        try:
            parts, missing = self.extractor.extract(row["name"], row["data"])
            problem = None
        except Unreadable as error:
            parts, missing, problem = [], [], str(error)
        except Exception:
            LOGGER.warning("Cannot parse customer knowledge version %s", row["id"])
            parts, missing, problem = [], [], "parse_failed"

        with self.connect(write=True) as db:
            changed = db.execute(
                """UPDATE versions SET status = ?, missing = ?, problem = ?, lease = NULL, lease_until = NULL
                   WHERE id = ? AND lease = ?""",
                ("ready" if not problem else "failed", json.dumps(missing), problem, row["id"], lease),
            ).rowcount
            if changed and not problem:
                db.executemany("INSERT INTO parts(id, version_id, ordinal, locator, page, text) VALUES(?,?,?,?,?,?)",
                               (("src_" + uuid4().hex, row["id"], ordinal, part.locator, part.page, part.text)
                                for ordinal, part in enumerate(parts)))
                db.execute(
                    "UPDATE documents SET current = ?, updated = ? WHERE id = ? AND latest = ? AND archived = 0",
                    (row["id"], int(time.time()), row["document_id"], row["id"]),
                )
        return True

    def search(self, actor, params, conversation):
        query = text_param(params, "query", 240)
        scope = params.get("scope", "auto")
        if not isinstance(scope, str):
            raise Problem(400, "invalid_request")
        condition = {"auto": "", "enterprise": " AND d.conversation = ''",
                     "attachment": " AND d.conversation <> ''"}.get(scope)
        if condition is None:
            raise Problem(400, "invalid_request")
        terms = keywords(query)
        if not terms:
            return {"sources": []}
        score = " + ".join(
            "((instr(lower(d.title), ?) > 0) * 3 + (instr(lower(p.text), ?) > 0))"
            for term in terms
        )
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT p.id AS source_id, p.locator, p.page, p.text, d.title, d.id AS document_id,
                           d.conversation, v.number AS version, ({score}) AS score
                    FROM documents d JOIN versions v ON v.id = d.current JOIN parts p ON p.version_id = v.id
                    WHERE {VISIBLE} {condition}
                    ORDER BY score DESC, d.updated DESC, p.ordinal LIMIT 12""",
                (*(token for term in terms for token in (term, term)), actor.enterprise, conversation, actor.member),
            ).fetchall()
        sources = []
        for row in rows:
            if row["score"] == 0:
                break
            if sum(source["document_id"] == row["document_id"] for source in sources) >= 2:
                continue
            sources.append({
                "source_id": row["source_id"], "title": row["title"], "locator": row["locator"],
                "page": row["page"], "excerpt": row["text"], "version": row["version"],
                "scope": "attachment" if row["conversation"] else "enterprise", "document_id": row["document_id"],
            })
            if len(sources) == 6:
                break
        return {"sources": sources}

    @staticmethod
    def find_source(db, actor, source_id, conversation, blob=False):
        fields = "v.data," if blob else ""
        row = db.execute(
            f"""SELECT {fields} d.title, d.id AS document_id, d.conversation, v.name, v.mime, v.number AS version,
                       p.id AS source_id, p.locator, p.page, p.text AS excerpt
                FROM parts p JOIN versions v ON p.version_id = v.id JOIN documents d ON d.id = v.document_id
                WHERE {VISIBLE} AND p.id = ? AND v.status = 'ready'""",
            (actor.enterprise, conversation, actor.member, source_id),
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return row

    def preview(self, actor, params, conversation, blob):
        target = text_param(params, "id", 64)
        with self.connect() as db:
            if target.startswith("src_"):
                row = self.find_source(db, actor, target, conversation, blob=blob)
            else:
                doc = self.document(db, actor, target, conversation)
                field = "v.data," if blob else ""
                row = db.execute(
                    f"""SELECT {field} d.title, d.conversation, v.name, v.mime, v.number AS version,
                                     p.id AS source_id, p.locator, p.page, p.text AS excerpt
                        FROM documents d JOIN versions v ON v.id = coalesce(d.current,d.latest)
                        LEFT JOIN parts p ON p.version_id = v.id AND p.ordinal = 0 WHERE d.id = ?""",
                    (doc["id"],),
                ).fetchone()
        response = dict(row)
        response["scope"] = "attachment" if response.pop("conversation") else "enterprise"
        if blob:
            response["file"] = base64.b64encode(response.pop("data")).decode("ascii")
        return response


def text_param(params, key, limit, default=None):
    value = params.get(key, default)
    if not isinstance(value, str) or len(value) > limit or (default is None and not value.strip()):
        raise Problem(400, "invalid_request")
    return value.strip() if key != "text" else value


def filename(name):
    cleaned = PurePosixPath(name.replace("\\", "/")).name
    return re.sub(r"[\x00-\x1f\x7f]", "", cleaned)[:220]


def keywords(question):
    terms = []
    for word in re.findall(r"[a-z0-9][a-z0-9_.-]*|[\u3400-\u9fff]+", question.lower()):
        if re.fullmatch(r"[\u3400-\u9fff]+", word):
            if len(word) <= 6:
                terms.append(word)
            terms.extend(word[index:index + 2] for index in range(len(word) - 1))
        else:
            terms.append(word)
    stop = {"我们", "一下", "什么", "怎么", "如何", "公司", "请问", "刚才", "这个", "the", "is", "a", "how", "to", "what"}
    return list(dict.fromkeys(word for word in terms if word not in stop))[:32]
