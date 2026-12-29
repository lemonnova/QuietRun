"""Single-owner task engine. The UI communicates with it through queues."""

from __future__ import annotations

import time
from dataclasses import dataclass

from .artifacts import COUNT, Task
from .detection import detect, process_names, valid_target
from .storage import Workspace, Unsafe, identity, regular

COOLDOWN = 3.0


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    category: str
    reason: str
    digest: str = ''
    refs: int = 0


@dataclass(frozen=True)
class Snapshot:
    key: str
    state: str
    reason: str
    done: int
    complete: bool
    manual: bool
    simulation: bool
    detection: bool
    signal: str
    target: str
    files: tuple[Entry, ...]
    history: tuple[str, ...]
    viewing: bool

    def size(self, category=None):
        return sum(e.size for e in self.files if category is None or e.category == category)

    @property
    def candidates(self):
        return tuple(e for e in self.files if e.category == '候选')


def explain(exc):
    if isinstance(exc, Unsafe):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return '目录或文件缺失，请检查工作区'
    if isinstance(exc, PermissionError):
        return '文件被占用或没有访问权限'
    return f'读写失败（系统错误 {getattr(exc, "winerror", None) or exc.errno}）'


class Engine:
    def __init__(self, root, *, clock=time.monotonic, source=process_names,
                 fault=lambda point, name: None):
        self.store = Workspace(root)
        self.db = self.store.db
        self.task = Task(self.store, fault)
        self.clock = clock
        self.source = source
        self.until = None
        self.match = ''
        self.due = self.probe_due = self.audit_due = 0
        self.error = ''
        self.audited = False
        self.selected = ''
        self.current = ''
        try:
            c = self.db.execute('SELECT * FROM controls WHERE id=1').fetchone()
            if (not c or any(c[k] not in (0, 1) for k in ('simulation', 'detection', 'manual', 'cooldown'))
                    or not valid_target(c['target'])):
                raise Unsafe('避让设置异常')
            self.simulation = bool(c['simulation'])
            self.detection = bool(c['detection'])
            self.manual = bool(c['manual'])
            self.cooldown = bool(c['cooldown'])
            self.signal = c['signal']
            self.target = c['target']
            self.last_saved = self.settings()
            self.history = tuple(r[0] for r in self.db.execute('SELECT id FROM runs ORDER BY rowid DESC'))
            if self.history:
                self.current = self.history[0]
        except BaseException:
            self.close()
            raise

    def close(self):
        self.store.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def settings(self):
        return self.simulation, self.detection, self.manual, self.cooldown, self.signal, self.target

    def gate(self, now, force=False):
        if not self.detection:
            self.signal = 'off'
            self.match = ''
        elif force or now >= self.probe_due:
            self.signal, self.match = detect(self.target, self.source)
            self.probe_due = now + 1
        reasons = []
        if self.simulation:
            reasons.append('模拟游戏中')
        if self.signal == 'game':
            reasons.append(f'检测到 {self.match}')
        if self.signal == 'error':
            reasons.append('进程检测失败，等待重试')
        if reasons:
            self.cooldown = True
            self.until = None
        elif self.cooldown:
            if self.until is None:
                self.until = now + COOLDOWN
            if now >= self.until:
                self.cooldown = False
                self.until = None
            else:
                import math
                reasons.append(f'冷却中 · {math.ceil(self.until - now)} 秒后复查')
        if self.manual:
            reasons.insert(0, '手动暂停')
        if self.settings() != self.last_saved:
            with self.db:
                self.db.execute('UPDATE controls SET simulation=?,detection=?,manual=?,cooldown=?,signal=?,target=?',
                                self.settings())
            self.last_saved = self.settings()
        return reasons

    def tick(self, action='', value=None):
        """Process an explicit control or perform at most one scheduled step."""
        now = self.clock()
        key = self.selected or self.current
        run = self.task.load(key)[0] if key else None
        active = run is not None and not run['complete'] and not self.selected
        if action == 'simulation':
            self.simulation = bool(value)
        elif action == 'detection':
            self.detection = bool(value)
        elif action == 'target':
            if not valid_target(value):
                raise ValueError('请输入完整的进程文件名，例如 csgo.exe')
            self.target = value
        elif action == 'manual' and active:
            self.manual = bool(value)
        elif action == 'start' and not active and not self.selected:
            self.current = key = self.store.create()
            self.history = (key, *self.history)
            self.manual = False
            self.error = ''
            self.due = now + 1
            self.audit_due = 0
            self.audited = False
        elif action == 'select' and value in self.history and not active:
            self.selected = '' if value == self.current else value
            key = value
            self.error = ''
            self.audited = False
            self.audit_due = 0
        elif action == 'retry':
            self.error = ''
            self.audit_due = 0
        reasons = self.gate(now, bool(action))
        if not key:
            return self.snapshot('', '待开始', ' · '.join(reasons) or '准备就绪，等待开始示例任务')
        run, rows = self.task.load(key)
        if reasons:
            self.due = now
            self.audited = False
            self.audit_due = 0
        elif not self.error:
            try:
                if not run['complete'] and not self.selected and not action and now >= self.due:
                    if rows and rows[-1]['pending'] is not None:
                        self.task.check(key, recover=True)
                    else:
                        self.task.advance(key)
                    run, rows = self.task.load(key)
                    self.due = self.clock() + (1 if run['done'] < COUNT else 0.15)
                    self.audited = bool(run['complete'])
                    self.audit_due = self.clock() + 5
                elif now >= self.audit_due or action == 'scan':
                    self.task.check(key, recover=not self.selected)
                    run, rows = self.task.load(key)
                    self.audited = bool(run['complete'])
                    self.audit_due = now + 5
            except (OSError, Unsafe) as exc:
                self.error = explain(exc)
                self.audited = False
        if self.error:
            state, reason = '需检查', ' · '.join([self.error, *reasons])
        elif run['complete']:
            state = '已完成'
            reason = '已核对分片、产物与清单' if self.audited else '暂缓校验 · ' + ' · '.join(reasons)
        elif self.selected:
            state, reason = '历史记录', '查看历史任务'
        elif reasons:
            state, reason = ('已暂停' if run['done'] or self.manual else '等待中'), ' · '.join(reasons)
        elif run['done'] == COUNT:
            state, reason = '校验中', '正在合并分片并核对结果'
        else:
            state, reason = '运行中', '每秒写入一批 · 已开启断点保护'
        return self.snapshot(key, state, reason, run, rows)

    def snapshot(self, key, state, reason, run=None, rows=()):
        entries = []
        if run:
            try:
                entries = self.inventory(run, rows)
            except (OSError, Unsafe) as exc:
                self.error = explain(exc)
                self.audited = False
                state, reason = '需检查', self.error
        size = self.store.path.stat().st_size
        entries.append(Entry('checkpoint.sqlite3', size, '保护', '工作区检查点 · 始终保留'))
        return Snapshot(key, state, reason, run['done'] if run else 0,
                        bool(run and run['complete']), self.manual, self.simulation, self.detection,
                        self.signal, self.target, tuple(entries), self.history, bool(self.selected))

    def inventory(self, run, rows):
        refs = dict(self.db.execute('SELECT name,count(*) FROM refs WHERE run=? GROUP BY name', (run['id'],)))
        index = {r['name']: r for r in rows}
        entries = []
        matched = set()
        with self.store.folder(run) as folder:
            for path in sorted(folder.iterdir()):
                name = path.name
                row = index.get(name)
                category, why, size = '保护', '未登记 · 归属不明', 0
                count = refs.get(name, 0)
                try:
                    st = regular(path.lstat())
                    size = st.st_size
                    if row:
                        if row['pending'] is not None:
                            why = '等待中断恢复'
                        elif (identity(st), size, st.st_mtime_ns) != (row['file_id'], row['size'], row['modified']):
                            why = '文件属性已变化'
                        else:
                            matched.add(name)
                            if self.error:
                                why = '任务校验异常'
                            elif row['kind'] != 'part':
                                category = '保留'
                                why = '最终产物' if row['kind'] == 'result' else '校验清单'
                            elif count:
                                why = f'仍有 {count} 个引用'
                            elif not self.audited or not run['complete']:
                                why = '等待完整校验'
                            else:
                                category, why = '候选', '已校验 · 零引用'
                    elif name.startswith('.writing-'):
                        why = '暂存文件 · 保留待核对'
                except (OSError, Unsafe) as exc:
                    why = explain(exc)
                entries.append(Entry(name, size, category, why, row['digest'] if row else '', count))
        for missing in sorted(set(index) - {e.name for e in entries}):
            entries.append(Entry(missing, 0, '保护', '待落盘或文件缺失'))
        if self.audited and matched != set(index):
            self.audited = False
            self.audit_due = 0
            entries = [Entry(e.name, e.size, '保护', '文件集发生变化', e.digest, e.refs)
                       if e.name in index else e for e in entries]
        return entries
