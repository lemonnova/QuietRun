"""Entry point for both source and portable distributions."""

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from quietrun.artifacts import COUNT, SIZE, MANIFEST, RESULT
from quietrun.engine import Engine, COOLDOWN
from quietrun.storage import sha


def base_dir():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def demonstrate(directory):
    started = time.monotonic()
    records = []
    names = []

    def record(label, snap):
        row = dict(event=label, seconds=round(time.monotonic() - started, 2), state=snap.state,
                   reason=snap.reason, batches=snap.done, bytes=snap.size(),
                   candidate_bytes=snap.size('候选'), candidates=len(snap.candidates))
        records.append(row)
        if sys.stdout:
            print(json.dumps(row, ensure_ascii=False), flush=True)

    def wait(engine, predicate, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            snap = engine.tick()
            require(snap.state != '需检查', snap.reason)
            if predicate(snap):
                return snap
            time.sleep(0.1)
        raise TimeoutError('任务超过预期时长')

    with Engine(directory, source=lambda: names) as engine:
        engine.tick('simulation', True)
        first = engine.tick('start')
        require(first.state == '等待中' and first.done == 0, '未正确等待')
        record('游戏中开始', first)
        names.append('CSGO.EXE')
        require(engine.tick('simulation', False).signal == 'game', '检测源独立性异常')
        names[:] = ['cs2.exe']
        require('cs2.exe' in engine.tick('scan').reason, 'CS2 避让异常')
        names.clear()
        wait(engine, lambda s: s.done == 3, 12)
        frozen = engine.tick('simulation', True)
        require(frozen.state == '已暂停' and all(e.category == '保护' for e in frozen.files), '保护异常')
        record('暂停', frozen)
        until = time.monotonic() + 5
        while time.monotonic() < until:
            time.sleep(0.2)
            stable = engine.tick()
            require(stable.files == frozen.files and stable.done == frozen.done, '暂停状态不稳定')
        record('暂停满 5 秒', stable)
    with Engine(directory, source=lambda: names) as engine:
        reopened = engine.tick()
        require(reopened == frozen, '重开后状态变化')
        record('重开', reopened)
        before = time.monotonic()
        record('取消模拟', engine.tick('simulation', False))
        resumed = wait(engine, lambda s: s.done > frozen.done, 8)
        require(time.monotonic() - before >= COOLDOWN and resumed.done == 4, '冷却或批次异常')
        record('恢复', resumed)
        final = wait(engine, lambda s: s.complete, 45)
        require(final.size('候选') == SIZE * COUNT and len(final.candidates) == COUNT, '候选异常')
        folder = directory / final.key
        manifest = json.loads((folder / MANIFEST).read_bytes())
        merged = (folder / RESULT).read_bytes()
        parts = [(folder / item['name']).read_bytes() for item in manifest['parts']]
        require(len(parts) == COUNT and b''.join(parts) == merged, '分片内容异常')
        require(len(merged) == COUNT * SIZE and sha(merged) == manifest['result']['sha256'], '产物异常')
        record('核验通过', final)
    with (directory / 'report.json').open('x', encoding='utf-8') as report:
        json.dump(records, report, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description='QuietRun · 本地工作区')
    parser.add_argument('--demo', action='store_true', help='在独立目录执行完整验收')
    parser.add_argument('--headless', action='store_true', help='不打开窗口')
    parser.add_argument('--ui-check', action='store_true', help='以隐藏窗口验证界面与后台线程')
    args = parser.parse_args()
    if args.demo or args.ui_check:
        directory = Path(tempfile.mkdtemp(prefix='.quietrun-proof-', dir=base_dir()))
        if args.ui_check:
            from quietrun.ui import check_ui
            check_ui(directory)
        else:
            demonstrate(directory)
        if sys.stdout:
            print('验收记录位于', directory.name)
    elif args.headless:
        parser.error('--headless 请与 --demo 或 --ui-check 一起使用')
    else:
        from quietrun.ui import launch
        launch(base_dir() / '.quietrun-demo')


if __name__ == '__main__':
    if '--headless' in sys.argv and sys.stderr is None:
        # A windowed executable must never open an error dialog in headless mode.
        try:
            main()
        except BaseException:
            sys.exit(1)
    else:
        main()
