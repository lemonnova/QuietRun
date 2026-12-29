"""Own SQLite, file I/O and polling on one non-UI thread."""

import queue
import sqlite3
import threading
import time

from .detection import process_names
from .clients import CLIENTS, Measurement, Scan
from .engine import Engine, explain
from .storage import Unsafe


class Worker(threading.Thread):
    def __init__(self, root, source=process_names, *, scan_factory=Scan):
        super().__init__(name='quietrun-worker')
        self.root = root
        self.source = source
        self.scan_factory = scan_factory
        self.commands = queue.Queue()
        self.events = queue.SimpleQueue()

    def send(self, action, value=None):
        self.commands.put((action, value))

    def run(self):
        scan = None
        scan_state = ''
        try:
            with Engine(self.root, source=self.source) as engine:
                snap = None
                action, value = 'scan', None
                while action != 'close':
                    if action == 'measure' and scan is None:
                        client, selected = value
                        if client in CLIENTS:
                            scan = self.scan_factory(client, selected=selected)
                            scan_state = ''
                    elif action == 'cancel' and scan:
                        scan.close()
                        self.events.put(Measurement(scan.client.name, '已取消'))
                        scan = None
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
                    held = (new.manual or new.simulation or engine.cooldown
                            or new.signal in ('game', 'error'))
                    if scan:
                        status = '等待恢复' if held else '统计中'
                        if scan_state != status:
                            scan_state = status
                            self.events.put(Measurement(scan.client.name, status))
                    end = time.monotonic() + delay
                    # Work in small slices between scheduled engine ticks. Check commands
                    # between slices so closing and pausing don't wait for a full scan.
                    action, value = '', None
                    while time.monotonic() < end:
                        if scan and not held:
                            result = scan.advance()
                            if result:
                                self.events.put(result)
                                scan = None
                        timeout = max(0, end - time.monotonic())
                        if scan and not held:
                            timeout = min(.04, timeout)
                        try:
                            action, value = self.commands.get(timeout=timeout)
                            break
                        except queue.Empty:
                            continue
        except (OSError, Unsafe) as exc:
            self.events.put(explain(exc))
        except sqlite3.Error as exc:
            self.events.put('检查点无法读写，请检查磁盘或文件权限。' + getattr(exc, 'sqlite_errorname', ''))
        except Exception as exc:
            self.events.put(f'任务已安全停止 · {type(exc).__name__}')
        finally:
            if scan:
                scan.close()
