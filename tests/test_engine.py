import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quietrun.artifacts import COUNT, SIZE, MANIFEST, RESULT, filename, data_for
from quietrun.detection import probe
from quietrun.engine import Engine
from quietrun.storage import Busy, Unsafe, Workspace, sha


class SimulatedCrash(BaseException):
    pass


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='.', prefix='.quietrun-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'work'
        self.now = 0
        self.names = []
        self.reopen()
        self.addCleanup(lambda: self.engine.close())

    def reopen(self, **kw):
        if hasattr(self, 'engine'):
            self.engine.close()
        self.engine = Engine(self.root, clock=lambda: self.now, source=lambda: self.names, **kw)
        self.tick = self.engine.tick

    def step(self, n=1):
        for _ in range(n):
            self.now += 1
            snap = self.tick()
        return snap

    def begin(self):
        snap = self.tick('start')
        self.key = snap.key
        self.folder = self.root / self.key
        self.part = self.folder / filename(1)
        return snap

    def finish(self):
        self.begin()
        snap = self.step(COUNT + 3)
        self.assertEqual('已完成', snap.state, snap.reason)
        return snap

    def test_full_outcome_and_read_only_preview(self):
        final = self.finish()
        self.assertLess(final.size(), 10 * 1024 ** 2)
        self.assertEqual(final.size('候选'), COUNT * SIZE)
        self.assertEqual(len(final.candidates), COUNT)
        self.assertEqual({x.name for x in final.candidates}, {filename(i+1) for i in range(COUNT)})
        manifest = json.loads((self.folder / MANIFEST).read_bytes())
        result = (self.folder / RESULT).read_bytes()
        self.assertEqual(manifest['result']['sha256'], sha(result))
        self.assertEqual(result, b''.join((self.folder / p['name']).read_bytes() for p in manifest['parts']))
        before = {p.name: p.stat() for p in self.folder.iterdir()}
        self.reopen()
        self.assertEqual(final, self.tick('scan'))
        self.assertEqual(before, {p.name: p.stat() for p in self.folder.iterdir()})

    def test_simulation_and_restart(self):
        self.begin()
        self.step(3)
        snap = self.tick('simulation', True)
        self.assertEqual(snap.done, 3)
        self.assertEqual(len(snap.files), 4)
        self.assertTrue(all(x.category == '保护' for x in snap.files))
        self.assertEqual(snap, self.step(5))
        self.reopen()
        self.assertEqual(snap, self.tick())
        self.tick('simulation', False)
        self.assertEqual(3, self.step(2).done)
        self.assertEqual(4, self.step().done)
        self.assertEqual(30, len(self.step(29).candidates))

    def test_start_while_gaming_and_simultaneous_holds(self):
        self.names = ['OverWATCH.Exe']
        self.tick('simulation', True)
        snap = self.begin()
        self.assertIn('模拟', snap.reason)
        self.assertIn('Overwatch', snap.reason)
        self.assertEqual(snap.state, '等待中')
        self.tick('simulation', False)
        self.assertEqual(self.step(5).done, 0)
        self.tick('manual', True)
        self.names.clear()
        self.assertEqual('手动暂停', self.step(6).reason)
        self.reopen()
        self.assertTrue(self.tick().manual)
        self.assertEqual(0, self.step(8).done)
        self.tick('manual', False)
        self.assertEqual(1, self.step().done)

    def test_cooldown_retrigger_and_restart(self):
        self.begin()
        self.tick('simulation', True)
        self.tick('simulation', False)
        self.step(2)
        self.reopen()
        self.assertIn('冷却', self.tick().reason)
        self.step(2)
        self.names.append('overwatch.exe')
        self.assertEqual(0, self.step().done)
        self.names.clear()
        self.assertEqual(0, self.step(3).done)
        self.assertEqual(1, self.step().done)

    def test_detector_errors_and_opt_out(self):
        self.engine.source = lambda: 1/0
        self.assertEqual(self.begin().signal, 'error')
        self.assertIn('检测失败', self.step(6).reason)
        self.assertEqual(0, self.step().done)
        self.tick('detection', False)
        self.assertEqual(1, self.step(3).done)
        self.reopen()
        self.assertFalse(self.tick().detection)
        self.assertEqual('error', probe('test.exe', lambda: [None]))
        self.assertEqual('clear', probe('test.exe', lambda: ['mytest.exe']))

    def test_configure_process_name(self):
        self.names.append('My Game.exe')
        self.assertEqual('game', self.tick('target', 'my game.exe').signal)
        self.reopen()
        self.assertEqual('my game.exe', self.begin().target)
        with self.assertRaises(ValueError):
            self.tick('target', '../My Game.exe')
        self.assertEqual(0, self.step(2).done)

    def test_shared_reference_stays_protected(self):
        self.begin()
        self.step(3)
        with self.engine.db as db:
            db.execute('INSERT INTO refs VALUES(?,?,?)', (self.key, filename(2), 'another-task'))
        snap = self.step(COUNT)
        self.assertEqual(len(snap.candidates), COUNT - 1)
        self.assertTrue(any(e.name == filename(2) and e.refs == 1 and e.category == '保护' for e in snap.files))
        self.assertEqual(snap.size('候选'), (COUNT - 1)*SIZE)

    def crash(self, point='published', name=filename(1)):
        def fault(phase, item):
            if phase == point and item == name:
                raise SimulatedCrash()
        self.reopen(fault=fault)
        self.begin()
        with self.assertRaises(SimulatedCrash):
            self.step(COUNT + 3)

    def test_interrupted_before_publish(self):
        self.crash('staged')
        self.assertFalse(self.part.exists())
        self.reopen()
        self.assertEqual(self.tick().done, 1)
        self.assertEqual(self.part.read_bytes(), data_for(self.key, 1))
        self.assertEqual(len(self.step(COUNT+2).candidates), COUNT)

    def test_interrupted_after_publish(self):
        self.crash()
        stamp = self.part.stat()
        self.reopen()
        self.assertEqual(self.tick().done, 1)
        self.assertEqual(self.step().done, 2)
        self.assertEqual(self.part.stat(), stamp)
        self.assertEqual(len(self.step(COUNT+1).candidates), COUNT)

    def test_conflict_keeps_both_copies(self):
        self.crash('staged')
        self.part.write_bytes(b'foreign')
        self.reopen()
        snap = self.tick()
        self.assertEqual('需检查', snap.state)
        self.assertEqual(snap.done, 0)
        self.assertEqual(self.part.read_bytes(), b'foreign')
        self.assertEqual(next(self.folder.glob('.writing-*')).read_bytes(), data_for(self.key, 1))
        self.assertEqual(self.step().candidates, ())

    def test_replacement_with_identical_content_not_adopted(self):
        self.crash()
        old = self.folder / 'preserved'
        self.part.rename(old)
        self.part.write_bytes(old.read_bytes())
        os.utime(self.part, ns=(old.stat().st_atime_ns, old.stat().st_mtime_ns))
        self.reopen()
        self.assertEqual(self.tick().state, '需检查')
        self.assertEqual(self.step().done, 0)

    def test_recover_merge(self):
        self.crash('published', RESULT)
        self.reopen()
        self.assertEqual(self.tick().candidates, ())
        self.assertEqual(len(self.step(2).candidates), COUNT)

    def test_interrupted_verification_does_not_release(self):
        self.crash('verified', MANIFEST)
        self.assertEqual(self.engine.db.execute('SELECT count(*) FROM refs').fetchone()[0], COUNT)
        (self.folder / MANIFEST).write_bytes(b'changed')
        self.reopen()
        snap = self.tick()
        self.assertFalse(snap.complete)
        self.assertFalse(snap.candidates)
        self.assertIn(MANIFEST, snap.reason)

    def test_same_size_same_timestamp_modification(self):
        self.finish()
        stamp = self.part.stat()
        self.part.write_bytes(b'!' * SIZE)
        os.utime(self.part, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        snap = self.tick('scan')
        self.assertIn('摘要', snap.reason)
        self.assertFalse(snap.candidates)
        self.assertEqual(self.part.read_bytes(), b'!' * SIZE)

    def test_live_modification_and_retry(self):
        self.begin()
        self.step()
        moved = self.folder / 'my-copy'
        self.part.rename(moved)
        self.assertEqual(self.step().state, '需检查')
        moved.rename(self.part)
        self.assertEqual(self.tick('retry').state, '运行中')
        self.assertEqual(self.step().done, 2)

    def test_missing_final_and_unregistered_files(self):
        self.finish()
        foreign = self.folder / 'important.tmp'
        foreign.write_bytes(b'keep')
        snap = self.tick('scan')
        self.assertEqual(len(snap.candidates), COUNT)
        self.assertEqual(next(e for e in snap.files if e.name == foreign.name).category, '保护')
        (self.folder / RESULT).rename(self.folder / 'preserved')
        self.assertFalse(self.tick().candidates)
        self.assertEqual(self.tick('scan').state, '需检查')
        self.assertEqual(foreign.read_bytes(), b'keep')

    def test_refuse_unowned_matching_file(self):
        self.begin()
        self.part.write_bytes(data_for(self.key, 1))
        self.assertEqual(self.step().state, '需检查')
        self.assertEqual(self.step().done, 0)

    def test_traversal_and_database_tamper(self):
        self.begin()
        self.step()
        with self.engine.db as db:
            db.execute('DELETE FROM refs')
            db.execute("UPDATE files SET name='../external'")
        self.assertIn('路径', self.step().reason)
        self.assertFalse(self.tick().candidates)
        self.assertFalse((self.root / 'external').exists())

    def test_file_hardlink_stops_job(self):
        self.begin()
        self.step()
        os.link(self.part, self.base / 'sibling')
        self.assertEqual(self.step().state, '需检查')
        self.assertFalse(self.tick().candidates)

    def test_directory_link_never_followed(self):
        self.begin()
        self.folder.rename(self.root / 'preserved')
        other = self.base / 'outside'
        other.mkdir()
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(other), str(self.folder))
        else:
            self.folder.symlink_to(other, target_is_directory=True)
        self.assertEqual(self.step().state, '需检查')
        self.assertFalse(list(other.iterdir()))
        with self.assertRaises(Unsafe):
            Workspace(self.folder)

    def test_foreign_database_preserved(self):
        self.engine.close()
        path = self.root / 'checkpoint.sqlite3'
        path.write_bytes(b'unrelated personal data')
        with self.assertRaises(Unsafe):
            self.reopen()
        self.assertEqual(path.read_bytes(), b'unrelated personal data')

    def test_exclusive_instance(self):
        with self.assertRaises(Busy):
            Workspace(self.root)
        self.reopen()
        self.assertEqual(self.tick().state, '待开始')

    def test_failed_disk_write_keeps_progress(self):
        self.begin()
        with patch('quietrun.artifacts.os.fsync', side_effect=OSError(28, 'full')):
            snap = self.step()
        self.assertEqual(snap.state, '需检查')
        self.assertEqual(snap.done, 0)
        self.tick('retry')
        self.assertEqual(self.step().done, 1)
        self.assertTrue(any(e.name.startswith('.writing-') and e.category == '保护' for e in self.tick().files))

    def test_history_is_read_only(self):
        previous = self.finish()
        new = self.tick('start')
        self.assertNotEqual(new.key, previous.key)
        self.assertEqual(self.tick('select', previous.key).key, new.key)
        self.step(COUNT + 3)
        snap = self.tick('select', previous.key)
        self.assertTrue(snap.viewing)
        self.assertEqual(snap.files[:-1], previous.files[:-1])
        self.assertEqual(self.tick('start').key, previous.key)
        self.assertFalse(self.tick('select', new.key).viewing)

    def test_real_process_death_after_rename(self):
        self.engine.close()
        program = """
import os, sys
from quietrun.engine import Engine
def fault(phase, name):
    if phase == 'published':
        os._exit(73)
e = Engine(sys.argv[1], clock=lambda: 0, source=lambda: [], fault=fault)
e.tick('start')
e.due = 0
e.tick()
"""
        p = subprocess.run([sys.executable, '-B', '-c', program, str(self.root)],
                           timeout=12, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(p.returncode, 73)
        self.reopen()
        self.assertEqual(self.tick().done, 1)
        self.assertEqual(len(self.step(COUNT+2).candidates), COUNT)


if __name__ == '__main__':
    unittest.main()
