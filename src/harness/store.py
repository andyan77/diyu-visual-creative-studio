"""H07、H08：单个 SQLite 文件保存状态，原件按内容摘要存成文件。

原件先写完并读回校验，之后才允许登记进数据库。
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

from contracts.codec import canonical, text_digest

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE runs (
  run_id TEXT PRIMARY KEY, project TEXT NOT NULL, operator TEXT NOT NULL, kind TEXT NOT NULL,
  grant_id TEXT NOT NULL, grant_body TEXT NOT NULL, opened_at REAL NOT NULL);
CREATE TABLE records (
  run_id TEXT NOT NULL REFERENCES runs, kind TEXT NOT NULL, key TEXT NOT NULL, ref TEXT NOT NULL,
  PRIMARY KEY (run_id, kind, key));
CREATE TABLE requests (
  request_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, position TEXT NOT NULL,
  predecessor TEXT UNIQUE REFERENCES requests, reason TEXT, task_ref TEXT NOT NULL, sent_ref TEXT NOT NULL,
  state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, instance TEXT NOT NULL,
  running INTEGER NOT NULL DEFAULT 1,
  need TEXT NOT NULL, hold TEXT NOT NULL, settled TEXT, metered TEXT,
  reconcile_by REAL, raw_ref TEXT, visibility TEXT, result TEXT, note TEXT);
CREATE TABLE revocations (
  run_id TEXT NOT NULL REFERENCES runs, position TEXT NOT NULL, decided_by TEXT NOT NULL, basis TEXT NOT NULL,
  PRIMARY KEY (run_id, position));
CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, request_id TEXT, kind TEXT NOT NULL,
  body TEXT NOT NULL, at REAL NOT NULL);
"""


class Store:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.originals = self.home / "originals"
        self.instances = self.home / "instances"
        for folder in (self.originals, self.instances):
            folder.mkdir(parents=True, exist_ok=True)
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise RuntimeError(f"数据格式版本 {version} 不受支持，原数据未改动")
        # 进程存活期间持有自己的锁文件。进程一退出锁即释放，恢复时据此区分在途与中断。
        self.instance = uuid.uuid4().hex
        self._lock = open(self.instances / self.instance, "w")
        fcntl.flock(self._lock, fcntl.LOCK_EX)

    def close(self) -> None:
        self._lock.close()
        (self.instances / self.instance).unlink(missing_ok=True)

    def alive(self, instance: str) -> bool:
        if instance == self.instance:
            return True
        try:
            with open(self.instances / instance) as other:
                fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except FileNotFoundError:
            return False
        except BlockingIOError:
            return True
        return False

    @contextmanager
    def _connect(self, begin: str):
        db = sqlite3.connect(self.home / "harness.sqlite3", timeout=30, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(begin)
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def write(self):
        return self._connect("BEGIN IMMEDIATE")

    def read(self):
        return self._connect("BEGIN")

    def keep(self, text: str) -> str:
        """写入原件并读回校验，成功后返回可登记的引用。"""
        ref = text_digest(text)
        target = self.originals / ref
        if not target.exists():
            draft = self.originals / f".{ref}.{uuid.uuid4().hex}"
            with open(draft, "w", encoding="utf-8", newline="") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            os.replace(draft, target)
            folder = os.open(self.originals, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        self.fetch(ref)
        return ref

    def fetch(self, ref: str) -> str:
        with open(self.originals / ref, encoding="utf-8", newline="") as file:
            text = file.read()
        if text_digest(text) != ref:
            raise OSError(f"原件 {ref[:12]} 与登记的校验值不符")
        return text


def event(db, run_id: str, request_id: str | None, kind: str, body, at: float) -> None:
    db.execute(
        "INSERT INTO events (run_id, request_id, kind, body, at) VALUES (?, ?, ?, ?, ?)",
        (run_id, request_id, kind, canonical(body), at),
    )


def owner_project(home: Path, operator: str, run_id: str) -> str | None:
    """按运行 ID 找到该操作者自己的运行所属项目，供只凭运行 ID 查询和恢复。"""
    path = Path(home) / "harness.sqlite3"
    if not path.exists():
        return None
    db = sqlite3.connect(path, timeout=30)
    try:
        row = db.execute("SELECT project FROM runs WHERE run_id = ? AND operator = ?", (run_id, operator)).fetchone()
    finally:
        db.close()
    return row[0] if row else None


def loads(text: str | None):
    return None if text is None else json.loads(text)
