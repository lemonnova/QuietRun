import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quietrun.clients import CLIENTS, Measurement, Scan, allowed
from quietrun.detection import detect, probe
from quietrun.engine import Engine
from quietrun.worker import Worker


class ClientsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='.', prefix='.quietrun-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).absolute()
        self.home = self.base / 'profile'
        self.roaming = self.home / 'AppData' / 'Roaming'
        self.roaming.mkdir(parents=True)
        self.locations = dict(home=self.home, roaming=self.roaming, codex_home='')

    def scan(self, index=0, **kw):
        scan = Scan(CLIENTS[index], **(self.locations | kw))
        self.addCleanup(scan.close)
        for _ in range(100):
            event = scan.advance()
            if event:
                return event
        self.fail('Scan did not finish')

    def test_all_presets_with_no_content_reads(self):
        for i, client in enumerate(CLIENTS):
            with self.subTest(client=client.name):
                folder = self.home / client.home / 'nested'
                folder.mkdir(parents=True)
                file = folder / 'sample'
                file.write_bytes(b'data')
                stamp = file.stat().st_mtime_ns
                with patch('builtins.open', side_effect=AssertionError), patch('io.open', side_effect=AssertionError):
                    event = self.scan(i)
                self.assertEqual(event, Measurement(client.name, '已统计', 4, 1, 0, 1))
                self.assertEqual(file.stat().st_mtime_ns, stamp)

    def test_dsh_roaming_and_home(self):
        for path in (self.home / '.dsh', self.roaming / 'DSH Desktop'):
            path.mkdir()
            (path / 'file').write_bytes(b'12345')
        self.assertEqual(self.scan(1), Measurement('DSH Desktop', '已统计', 10, 2, 0, 2))
        self.assertEqual(self.scan().status, '未找到目录')

    def test_custom_codex_home_and_overlap(self):
        directory = self.roaming / 'Codex'
        directory.mkdir()
        (directory / 'data').write_bytes(b'abc')
        event = self.scan(codex_home=str(directory))
        self.assertEqual(event.size, 3)
        self.assertEqual(event.count, 1)
        self.assertEqual(event.skipped, 1)

    def test_unsafe_paths(self):
        for path in (self.home, self.roaming, self.base, Path(self.home.anchor), Path('relative'),
                     self.home / '..' / 'data', Path('//server/share/name')):
            self.assertFalse(allowed(path, self.home, self.roaming))
        self.assertEqual(self.scan(codex_home=str(self.home)).status, '无法统计')

    def test_override_only_measures_selected_folder(self):
        other = self.base / 'other'
        other.mkdir()
        (other / 'sample').write_bytes(b'files')
        (self.home / '.codex').mkdir()
        (self.home / '.codex' / 'sample').write_bytes(b'ignored')
        self.assertEqual(self.scan(selected=other), Measurement('Codex', '已统计', 5, 1, 0, 1))
        self.assertEqual(self.scan(selected=self.home).status, '无法统计')

    def test_limit_and_permission_error(self):
        folder = self.home / '.codex'
        folder.mkdir()
        for n in range(4):
            (folder / str(n)).write_bytes(b'abc')
        self.assertEqual(self.scan(limit=2), Measurement('Codex', '达到上限', 6, 2, 0, 1))
        with patch('quietrun.clients.os.scandir', side_effect=PermissionError):
            self.assertEqual(self.scan(), Measurement('Codex', '部分统计', 0, 0, 1, 1))

    def test_junction_and_hardlink_skipped(self):
        folder = self.home / '.dsh'
        folder.mkdir()
        other = self.base / 'outside'
        other.mkdir()
        (other / 'data').write_bytes(b'foreign')
        os.link(other / 'data', folder / 'hardlink')
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(other), str(folder / 'link'))
            _winapi.CreateJunction(str(other), str(self.home / '.codex'))
        else:
            (folder / 'link').symlink_to(other, target_is_directory=True)
            (self.home / '.codex').symlink_to(other, target_is_directory=True)
        self.assertEqual(self.scan(1), Measurement('DSH Desktop', '部分统计', 0, 0, 2, 1))
        self.assertEqual(self.scan().status, '无法统计')

    def test_process_pair_and_custom(self):
        for name in ['CSGO.EXE', 'Cs2.Exe']:
            self.assertEqual(detect('csgo.exe', lambda: [name]), ('game', name.lower()))
        self.assertEqual(probe('csgo.exe', lambda: ['Overwatch.exe','mycsgo.exe','cs2.exe.old']), 'clear')
        self.assertEqual(probe('different.exe', lambda: ['csgo.exe', 'cs2.exe']), 'clear')

    def test_migrate_once_keeps_resume_and_preferences(self):
        root = self.base / 'demo'
        with Engine(root, source=lambda: []) as engine:
            self.assertEqual(engine.tick('start').target, 'csgo.exe')
            engine.tick('manual', True)
            with engine.db as db:
                db.execute("UPDATE controls SET target='Overwatch.exe'")
                db.execute('PRAGMA user_version=1')
        with Engine(root, source=lambda: ['CS2.EXE']) as engine:
            snap = engine.tick()
            self.assertEqual(snap.target, 'csgo.exe')
            self.assertTrue(snap.manual)
            self.assertIn('cs2.exe', snap.reason)
            engine.tick('target', 'Overwatch.exe')
        with Engine(root, source=lambda: []) as engine:
            self.assertEqual(engine.tick().target, 'Overwatch.exe')
            engine.tick('target', 'Other.exe')
            engine.db.execute('PRAGMA user_version=1')
        with Engine(root, source=lambda: []) as engine:
            self.assertEqual(engine.tick().target, 'Other.exe')

    def test_worker_defers_read_until_clear(self):
        names = ['csgo.exe']
        worker = Worker(self.base / 'demo', source=lambda: names,
                        scan_factory=lambda c, **kw: Scan(c, **self.locations, **kw))
        def event():
            for _ in range(12):
                obj = worker.events.get(timeout=6)
                if isinstance(obj, Measurement):
                    return obj
                self.assertNotIsInstance(obj, str)
            self.fail('missing client scan')
        worker.start()
        try:
            worker.send('measure', (CLIENTS[0], None))
            self.assertEqual(event().status, '等待恢复')
            names.clear()
            worker.send('scan')
            self.assertEqual(event().status, '统计中')
            self.assertEqual(event().status, '未找到目录')
        finally:
            worker.send('close')
            worker.join(5)
        self.assertFalse(worker.is_alive())
