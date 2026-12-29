"""Own SQLite, file I/O and polling on one non-UI thread."""

import queue
import sqlite3
import threading
import time

from .detection import process_names
from .engine import Engine, explain
from .storage import Unsafe


class Worker(threading.Thread):
    def __init__(self, root, source=process_names):
        super().__init__(name='quietrun-worker')
        self.root = root
        self.source = source
        self.commands = queue.Queue()
        self.events = queue.SimpleQueue()

    def send(self, action, value=None):
        self.commands.put((action, value))

    def run(self):
        try:
            with Engine(self.root, source=self.source) as engine:
                snap = None
                action, value = 'scan', None
                while action != 'close':
                    new = engine.tick(action, value)
                    if new != snap or action:
                        self.events.put(new)
                        snap = new
                    now = time.monotonic()
                    delay = min(1, max(0.05, engine.probe_due - now)) if engine.detection else 1
                    if new.state in ('运行中', '校验中'):
                        delay = min(delay, max(0.02, engine.due - now))
                    if engine.until:
                        delay = min(delay, max(0.03, engine.until - now))
                    try:
                        action, value = self.commands.get(timeout=delay)
                    except queue.Empty:
                        action, value = '', None
        except (OSError, Unsafe) as exc:
            self.events.put(explain(exc))
        except sqlite3.Error as exc:
            self.events.put('检查点无法读写，请检查磁盘或文件权限。' + getattr(exc, 'sqlite_errorname', ''))
        except Exception as exc:
            self.events.put(f'任务已安全停止 · {type(exc).__name__}')
