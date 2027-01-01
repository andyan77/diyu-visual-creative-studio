"""H07、H08：单个 SQLite 文件保存状态，原件按内容摘要存成文件，每个运行一把推进锁。

原件先写完并读回校验，之后才允许登记进数据库。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from contracts.codec import canonical, text_digest

SCHEMA_VERSION = 4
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
  state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  running INTEGER NOT NULL DEFAULT 1, stopping INTEGER NOT NULL DEFAULT 0,
  need TEXT NOT NULL, hold TEXT NOT NULL, settled TEXT, metered TEXT,
  reconcile_by REAL, raw_ref TEXT, visibility TEXT, result TEXT, note TEXT);
CREATE TABLE revocations (
  run_id TEXT NOT NULL REFERENCES runs, position TEXT NOT NULL, decided_by TEXT NOT NULL, basis TEXT NOT NULL,
  PRIMARY KEY (run_id, position));
CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, request_id TEXT, kind TEXT NOT NULL,
  body TEXT NOT NULL, at REAL NOT NULL);
"""


# 只加快查找，不改内容，旧数据打开时补上，旧版照样能用。
INDEXES = (
    "CREATE INDEX IF NOT EXISTS events_of_request ON events (request_id)", "CREATE INDEX IF NOT EXISTS requests_of_run ON requests (run_id, position)",
    "CREATE INDEX IF NOT EXISTS events_of_run ON events (run_id, kind)", "CREATE INDEX IF NOT EXISTS records_of_key ON records (kind, key)")


class Busy(Exception):
    """等不到数据库的写入权，什么都没有写。"""


class Lease:
    """一个运行的推进权。会话之间互斥，会话内可重入，进程退出即由系统释放。"""

    def __init__(self, path: Path):
        self.path, self.file, self.holders, self.lock = path, None, 0, threading.Lock()

    def acquire(self, wait_s: float, alone: bool = False) -> bool:
        """alone 表示本会话别处正拿着也要等，不重入。"""
        end = time.monotonic() + wait_s
        while True:
            with self.lock:
                if not self.file:
                    file = open(self.path, "w")
                    try:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        self.file = file
                    except BlockingIOError:
                        file.close()
                if self.file and not (alone and self.holders):
                    self.holders += 1
                    return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)

    def release(self) -> None:
        with self.lock:
            self.holders -= 1
            if not self.holders:
                self.file.close()
                self.file = None


class Store:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.originals = self.home / "originals"
        self.locks = self.home / "locks"
        self._leases: dict[str, Lease] = {}
        self._open = threading.local()
        for folder in (self.originals, self.locks):
            folder.mkdir(parents=True, exist_ok=True)
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise RuntimeError(f"数据格式版本 {version} 不受支持，原数据未改动")
            for statement in INDEXES:
                db.execute(statement)

    def lease(self, run_id: str) -> Lease:
        return self._leases.setdefault(run_id, Lease(self.locks / f"{text_digest(run_id)}.lead"))

    @contextmanager
    def _connect(self, begin: str):
        db = sqlite3.connect(self.home / "harness.sqlite3", timeout=30, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            try:
                db.execute(begin)
            except sqlite3.OperationalError as error:
                raise Busy(f"数据库一直被占用，这一步没有登记，请重试：{error}") from error
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    @contextmanager
    def write(self):
        """同一线程里再次读写，都并入最外层的这个写事务，一起提交或撤回。里层自己失败的，先撤回它写的那部分。"""
        if outer := getattr(self._open, "db", None):
            outer.execute("SAVEPOINT inner_write")
            try:
                yield outer
            except BaseException:
                outer.execute("ROLLBACK TO inner_write")
                raise
            finally:
                outer.execute("RELEASE inner_write")
            return
        with self._connect("BEGIN IMMEDIATE") as db:
            self._open.db = db
            try:
                yield db
            finally:
                self._open.db = None

    @contextmanager
    def read(self):
        if outer := getattr(self._open, "db", None):
            yield outer
            return
        with self._connect("BEGIN") as db:
            yield db

    def keep(self, content: str | bytes) -> str:
        """写入原件并读回校验，成功后返回可登记的引用。文字和图片都按字节保存。"""
        return self.keep_all([content])[0]

    def keep_all(self, contents) -> list[str]:
        """一次写入几份原件。每份各自落盘，目录最后落盘一次，全部读回校验之后才返回引用。"""
        def put(content: str | bytes) -> tuple[str, bool]:
            data = content.encode("utf-8") if isinstance(content, str) else content
            ref = hashlib.sha256(data).hexdigest()
            target = self.originals / ref
            if target.exists():
                return ref, False
            draft = self.originals / f".{ref}.{uuid.uuid4().hex}"
            with open(draft, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(draft, target)
            return ref, True
        contents = list(contents)
        if len(contents) > 1:
            with ThreadPoolExecutor(max_workers=8) as pool:
                found = list(pool.map(put, contents))
        else:
            found = [put(content) for content in contents]
        if any(new for _, new in found):
            folder = os.open(self.originals, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        for ref in dict.fromkeys(ref for ref, _ in found):
            self.fetch_bytes(ref)
        return [ref for ref, _ in found]

    def fetch(self, ref: str) -> str:
        return self.fetch_bytes(ref).decode("utf-8")

    def fetch_bytes(self, ref: str) -> bytes:
        data = (self.originals / ref).read_bytes()
        if hashlib.sha256(data).hexdigest() != ref:
            raise OSError(f"原件 {ref[:12]} 与登记的校验值不符")
        return data


def event(db, run_id: str, request_id: str | None, kind: str, body, at: float) -> None:
    db.execute(
        "INSERT INTO events (run_id, request_id, kind, body, at) VALUES (?, ?, ?, ?, ?)",
        (run_id, request_id, kind, canonical(body), at),
    )


def in_repository(*places: Path) -> bool:
    """目录是否在代码仓库内。认法与 git 相同，空的 .git 目录不算。"""
    marks = {folder / ".git" for place in places for folder in (place, *place.parents)}
    return any(mark.is_file() or (mark / "HEAD").is_file() for mark in marks)


def owner_project(home: Path, operator: str, run_id: str) -> str | None:
    """按运行 ID 找到该操作者自己的运行所属项目，供只凭运行 ID 查询和恢复。"""
    path = Path(home) / "harness.sqlite3"
    if not path.exists():
        return None
    db = sqlite3.connect(path, timeout=30)
    try:
        # 建表和写版本号在同一事务内，版本号为 0 就是还没建成，自然没有任何运行。
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            return None
        row = db.execute("SELECT project FROM runs WHERE run_id = ? AND operator = ?", (run_id, operator)).fetchone()
    finally:
        db.close()
    return row[0] if row else None


def loads(text: str | None):
    return None if text is None else json.loads(text)
