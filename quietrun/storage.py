"""Local workspace boundaries, no-clobber publication and durable checkpoints."""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import sqlite3
import stat
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .detection import DEFAULT_TARGET


class Unsafe(Exception):
    """A recoverable conflict. Never overwrite or remove either file."""


class Busy(Unsafe):
    pass


def linked(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def regular(st):
    if linked(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Unsafe('检测到链接、共享硬链接或非常规文件')
    if not st.st_ino:
        raise Unsafe('无法确认文件身份')
    return st


def identity(st):
    return f'{st.st_dev}:{st.st_ino}'


def check_dir(path: Path):
    st = path.lstat()
    if linked(st) or not stat.S_ISDIR(st.st_mode):
        raise Unsafe('目录是重解析点或类型不符')
    return identity(st)


@contextmanager
def pin(path: Path):
    """On Windows deny directory deletion/renaming while resolving children."""
    before = check_dir(path)
    if os.name != 'nt':
        yield before
        return
    from ctypes import wintypes as w
    win = ctypes.WinDLL('kernel32', use_last_error=True)
    create = win.CreateFileW
    create.restype = w.HANDLE
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    win.CloseHandle.argtypes = [w.HANDLE]
    # FILE_READ_ATTRIBUTES, SHARE_READ | SHARE_WRITE, OPEN_EXISTING,
    # BACKUP_SEMANTICS | OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80, 3, None, 3, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if check_dir(path) != before:
            raise Unsafe('目录已更换')
        yield before
    finally:
        win.CloseHandle(handle)


def check_optional(path):
    try:
        regular(path.lstat())
    except FileNotFoundError:
        return False
    return True


def exclusive_lock(path):
    check_optional(path)
    lock = path.open('a+b')
    try:
        regular(os.fstat(lock.fileno()))
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        lock.close()
        raise Busy('此工作区已被占用，请检查是否已打开 QuietRun。') from e
    except BaseException:
        lock.close()
        raise
    return lock


SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE controls (
    id INTEGER PRIMARY KEY CHECK(id=1), simulation INTEGER NOT NULL,
    detection INTEGER NOT NULL, manual INTEGER NOT NULL, cooldown INTEGER NOT NULL,
    signal TEXT NOT NULL, target TEXT NOT NULL
) STRICT;
INSERT INTO controls VALUES(1,0,1,0,0,'checking','{DEFAULT_TARGET}');
CREATE TABLE runs (
    id TEXT PRIMARY KEY, folder_id TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;
CREATE TABLE files (
    run TEXT REFERENCES runs(id), name TEXT NOT NULL, kind TEXT NOT NULL,
    size INTEGER NOT NULL, digest TEXT NOT NULL, file_id TEXT NOT NULL,
    modified INTEGER NOT NULL, pending TEXT, PRIMARY KEY(run,name)
) STRICT;
CREATE TABLE refs (
    run TEXT, name TEXT, owner TEXT, PRIMARY KEY(run,name,owner),
    FOREIGN KEY(run,name) REFERENCES files(run,name)
) STRICT;
PRAGMA application_id=1364342065;
PRAGMA user_version=2;
COMMIT;
"""


class Workspace:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.stack = ExitStack()
        try:
            if '..' in self.root.parts or str(self.root).startswith('\\\\'):
                raise Unsafe('仅允许本地演示目录')
            for parent in reversed(self.root.parents):
                check_dir(parent)
            self.root.mkdir(exist_ok=True)
            self.stack.enter_context(pin(self.root))
            self.stack.enter_context(exclusive_lock(self.root / 'instance.lock'))
            self.path = self.root / 'checkpoint.sqlite3'
            existing = check_optional(self.path)
            for suffix in ('-wal', '-shm', '-journal'):
                if check_optional(self.path.with_name(self.path.name + suffix)) and not existing:
                    raise Unsafe('检查点缺失，发现残留日志')
            if existing:
                with self.path.open('rb') as stream:
                    header = stream.read(72)
                if header[:16] != b'SQLite format 3\0' or int.from_bytes(header[68:72]) != 1364342065:
                    raise Unsafe('检查点格式不明，已停止写入')
            self.db = db = sqlite3.connect(self.path, timeout=0.5)
            self.stack.callback(db.close)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            if not existing:
                db.executescript(SCHEMA)
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if (version not in (1, 2)
                    or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok'
                    or db.execute('PRAGMA foreign_key_check').fetchone()
                    or db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone()):
                raise Unsafe('检查点异常或版本不兼容，已停止写入')
            if version == 1:
                # v0.1.0 stored no explicit preference flag. Migrate the exact old default once.
                with db:
                    db.execute('UPDATE controls SET target=? WHERE id=1 AND target=?',
                               (DEFAULT_TARGET, 'Overwatch.exe'))
                    db.execute('PRAGMA user_version=2')
        except BaseException:
            self.close()
            raise

    def close(self):
        self.stack.close()

    @contextmanager
    def folder(self, run):
        if not re.fullmatch('[0-9a-f]{16}', run['id']):
            raise Unsafe('任务编号异常')
        path = self.root / run['id']
        with pin(path) as fid:
            if fid != run['folder_id']:
                raise Unsafe('任务目录已被替换')
            yield path

    def create(self):
        key = uuid.uuid4().hex[:16]
        directory = self.root / key
        directory.mkdir()
        with pin(directory) as fid, self.db:
            self.db.execute('INSERT INTO runs(id,folder_id) VALUES (?,?)', (key, fid))
            self.db.execute('UPDATE controls SET manual=0')
        return key


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(path, row, *, keep=False):
    def inspect(st):
        regular(st)
        if (st.st_size != row['size'] or identity(st) != row['file_id']
                or st.st_mtime_ns != row['modified']):
            raise Unsafe('大小、修改时间或文件身份已变化')

    inspect(path.lstat())
    with path.open('rb') as stream:
        inspect(os.fstat(stream.fileno()))
        data = stream.read(row['size'] + 1)
        inspect(os.fstat(stream.fileno()))
    inspect(path.lstat())
    if len(data) != row['size'] or sha(data) != row['digest']:
        raise Unsafe('摘要校验失败')
    if keep:
        return data


def publish(temp, target):
    if os.name == 'nt':
        # Windows rename fails atomically if another actor created target.
        os.rename(temp, target)
    else:
        # Never fall back to an overwriting POSIX rename.
        libc = ctypes.CDLL(None, use_errno=True)
        if not hasattr(libc, 'renameat2'):
            raise Unsafe('此平台不支持无覆盖改名')
        if libc.renameat2(-100, os.fsencode(temp), -100, os.fsencode(target), 1):
            raise OSError(ctypes.get_errno(), '无法安全改名')
