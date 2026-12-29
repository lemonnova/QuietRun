"""Deterministic sample data, intent journal and recoverable task steps."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from functools import lru_cache
import json

from .storage import Unsafe, check_optional, identity, publish, regular, sha, verify

COUNT = 30
SIZE = 128 * 1024
OWNER = 'merge'
RESULT = 'result.bin'
MANIFEST = 'manifest.json'


def filename(index):
    return f'part-{index:03}.bin'


def data_for(key, index):
    tag = hashlib.sha256(f'QuietRun/1/{key}/{index}'.encode()).digest()
    return tag * (SIZE // len(tag))


@lru_cache(maxsize=4)
def plan(key):
    product = hashlib.sha256()
    parts = []
    records = {}
    for n in range(1, COUNT + 1):
        data = data_for(key, n)
        product.update(data)
        name = filename(n)
        records[name] = ('part', SIZE, sha(data))
        parts.append(dict(name=name, size=SIZE, sha256=records[name][2]))
    digest = product.hexdigest()
    records[RESULT] = ('result', COUNT * SIZE, digest)
    manifest = json.dumps(dict(schema=1, run=key, parts=parts,
                               result=dict(name=RESULT, size=COUNT * SIZE, sha256=digest)),
                          indent=2, sort_keys=True).encode() + b'\n'
    records[MANIFEST] = ('manifest', len(manifest), sha(manifest))
    return records, manifest


def validate(run, rows):
    """Reject inconsistent progress and untrusted paths before accessing files."""
    done, complete = run['done'], run['complete']
    if not 0 <= done <= COUNT or complete not in (0, 1):
        raise Unsafe('进度记录异常')
    expected, _ = plan(run['id'])
    names = list(expected)
    if [r['name'] for r in rows] != names[:len(rows)]:
        raise Unsafe('登记路径越界或分片顺序异常')
    pending = [r for r in rows if r['pending'] is not None]
    if pending and (len(pending) != 1 or pending[0] != rows[-1]
                    or not re.fullmatch(r'\.writing-[0-9a-f]{32}', pending[0]['pending'])):
        raise Unsafe('暂存记录异常')
    if done != min(len(rows) - len(pending), COUNT):
        raise Unsafe('检查点与分片数不一致')
    if complete and (pending or len(rows) != COUNT + 2):
        raise Unsafe('缺少产物或清单登记')
    for row in rows:
        if (row['kind'], row['size'], row['digest']) != expected[row['name']]:
            raise Unsafe('登记信息与任务清单不一致')


class Task:
    def __init__(self, store, fault):
        self.store = store
        self.db = store.db
        self.fault = fault

    def load(self, key):
        run = self.db.execute('SELECT * FROM runs WHERE id=?', (key,)).fetchone()
        if not run:
            raise Unsafe('找不到该任务')
        rows = self.db.execute('SELECT * FROM files WHERE run=? ORDER BY rowid', (key,)).fetchall()
        return run, rows

    def check(self, key, *, recover=False):
        run, rows = self.load(key)
        with self.store.folder(run) as folder:
            validate(run, rows)
            for row in rows:
                name = row['name']
                try:
                    if row['pending'] is None:
                        verify(folder / name, row)
                    elif recover:
                        self.finish(folder, row)
                    else:
                        raise Unsafe('等待核对中断写入')
                except (OSError, Unsafe) as exc:
                    why = str(exc) if isinstance(exc, Unsafe) else '缺失或无法读取'
                    raise Unsafe(f'{name} · {why}') from exc
            if len(rows) < COUNT + 2:
                next_name = list(plan(key)[0])[len(rows)]
                if check_optional(folder / next_name):
                    raise Unsafe(f'{next_name} · 目标已存在，已保留原文件')

    def stage(self, folder, key, name, data):
        kind, size, digest = plan(key)[0][name]
        if len(data) != size or sha(data) != digest:
            raise Unsafe('生成内容与清单不符')
        if check_optional(folder / name):
            raise Unsafe(f'{name} · 已有同名文件')
        temp = '.writing-' + uuid.uuid4().hex
        with (folder / temp).open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            fid = identity(regular(os.fstat(stream.fileno())))
        st = regular((folder / temp).lstat())
        if identity(st) != fid:
            raise Unsafe('暂存文件被替换')
        with self.db:
            self.db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?,?)',
                            (key, name, kind, size, digest, fid, st.st_mtime_ns, temp))
            if kind == 'part':
                self.db.execute('INSERT INTO refs VALUES(?,?,?)', (key, name, OWNER))
        self.fault('staged', name)
        self.finish(folder, self.load(key)[1][-1])

    def finish(self, folder, row):
        temp = folder / row['pending']
        name = row['name']
        target = folder / name
        if check_optional(temp):
            verify(temp, row)
            if check_optional(target):
                raise Unsafe('同名冲突，两份文件均已保留')
            publish(temp, target)
            self.fault('published', name)
        # If interrupted after publication, accept only the original file identity.
        verify(target, row)
        with self.db:
            self.db.execute('UPDATE files SET pending=NULL WHERE run=? AND name=?',
                            (row['run'], name))
            if row['kind'] == 'part':
                self.db.execute('UPDATE runs SET done=done+1 WHERE id=?', (row['run'],))

    def advance(self, key):
        self.check(key, recover=True)
        run, rows = self.load(key)
        if run['complete']:
            return
        with self.store.folder(run) as folder:
            if run['done'] < COUNT:
                n = run['done'] + 1
                self.stage(folder, key, filename(n), data_for(key, n))
                return
            if len(rows) == COUNT:
                data = b''.join(verify(folder / r['name'], r, keep=True) for r in rows)
                self.stage(folder, key, RESULT, data)
                return
            if len(rows) == COUNT + 1:
                self.stage(folder, key, MANIFEST, plan(key)[1])
                return
            # Every artifact was re-read and compared with the canonical plan.
            self.fault('verified', MANIFEST)
            with self.db:
                self.db.execute('DELETE FROM refs WHERE run=? AND owner=?', (key, OWNER))
                self.db.execute('UPDATE runs SET complete=1 WHERE id=?', (key,))
