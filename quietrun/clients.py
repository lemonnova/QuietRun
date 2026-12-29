"""User-requested, metadata-only measurements. No directory contents leave this module."""

from __future__ import annotations

import ctypes
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from .storage import linked


@dataclass(frozen=True)
class Client:
    name: str
    home: str
    roaming: str = ''

    def locations(self, home, roaming, codex_home):
        if self.name == 'Codex' and codex_home:
            yield Path(codex_home)
        else:
            yield home / self.home
        if self.roaming and roaming:
            yield roaming / self.roaming

    @property
    def hint(self):
        first = '~/' + self.home
        if self.name == 'Codex':
            first = 'CODEX_HOME 或 ' + first
        return first + (('  ·  %APPDATA%/' + self.roaming) if self.roaming else '')


CLIENTS = (
    Client('Codex', '.codex', 'Codex'),
    Client('DSH Desktop', '.dsh', 'DSH Desktop'),
    Client('Qoder', '.qoder', 'Qoder'),
    Client('WorkBuddy', '.workbuddy', 'WorkBuddy'),
    Client('Cursor', '.cursor', 'Cursor'),
    Client('Claude Code', '.claude'),
    Client('TRAE', '.trae', 'Trae'),
    Client('Antigravity', '.gemini/antigravity', 'Antigravity'),
)


@dataclass(frozen=True)
class Measurement:
    name: str
    status: str
    size: int = 0
    count: int = 0
    skipped: int = 0
    roots: int = 0


def allowed(path, home, roaming):
    # Reject UNC/device paths, mapped drives, broad or relative environment overrides.
    if (not path.is_absolute() or '..' in path.parts or str(path).startswith(('\\\\', '//'))
            or path == Path(path.anchor) or path in (home, roaming)
            or path in home.parents or (roaming and path in roaming.parents)):
        return False
    if os.name == 'nt':
        if len(path.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            return False
    return True


def valid_dir(folder):
    for path in (*reversed(folder.parents), folder):
        st = path.lstat()
        if linked(st) or not stat.S_ISDIR(st.st_mode):
            return False
    return True


def walk(client, *, home=None, roaming=None, codex_home=None, selected=None, limit=250_000):
    """Yield at each directory or entry. Return aggregate data only."""
    home = Path.home() if home is None else Path(home)
    if roaming is None:
        roaming = os.getenv('APPDATA')
    roaming = Path(roaming) if roaming else None
    if codex_home is None:
        codex_home = os.getenv('CODEX_HOME')
    size = count = skipped = found = visited = 0
    seen = []
    roots = (Path(selected),) if selected else client.locations(home, roaming, codex_home)
    for root in roots:
        if not allowed(root, home, roaming) or any(
                root.is_relative_to(p) or p.is_relative_to(root) for p in seen):
            skipped += 1
            continue
        try:
            if not valid_dir(root):
                skipped += 1
                continue
        except FileNotFoundError:
            continue
        except (ValueError, OSError):
            skipped += 1
            continue
        found += 1
        seen.append(root)
        todo = [(root, 0)]
        while todo:
            folder, depth = todo.pop()
            yield None
            try:
                if depth > 40 or not valid_dir(folder):
                    skipped += 1
                    continue
                with os.scandir(folder) as entries:
                    for item in entries:
                        if visited >= limit:
                            return Measurement(client.name, '达到上限', size, count, skipped, found)
                        visited += 1
                        try:
                            # DirEntry.stat() on Windows reports st_nlink=0 even for ordinary files.
                            info = os.lstat(item.path)
                            if linked(info) or getattr(info, 'st_file_attributes', 0) & 0x441000:
                                skipped += 1
                            elif stat.S_ISDIR(info.st_mode):
                                todo.append((Path(item.path), depth+1))
                            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                                size += info.st_size
                                count += 1
                            else:
                                skipped += 1
                        except OSError:
                            skipped += 1
                        yield None
            except (OSError, ValueError):
                skipped += 1
    if found:
        state = '部分统计' if skipped else '已统计'
    else:
        state = '无法统计' if skipped else '未找到目录'
    return Measurement(client.name, state, size, count, skipped, found)


class Scan:
    """Advance a bounded amount on the same worker as the game-aware task."""
    def __init__(self, client, **locations):
        self.client = client
        self.iterator = walk(client, **locations)

    def advance(self):
        deadline = time.monotonic() + .009
        for _ in range(256):
            try:
                next(self.iterator)
            except StopIteration as stopped:
                self.iterator = None
                return stopped.value
            if time.monotonic() >= deadline:
                break
        return None

    def close(self):
        if self.iterator is not None:
            self.iterator.close()
            self.iterator = None
