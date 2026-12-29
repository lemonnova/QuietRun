"""Build an isolated Windows portable folder. Never overwrite a previous release."""

import importlib.metadata
import os
import sys
import subprocess
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from quietrun import __version__
from quietrun.detection import DEFAULT_TARGET, probe


def icon(path):
    # Reproduce the interface mark as a multi-resolution 32-bit DIB icon.
    images = []
    sizes = [16, 24, 32, 48, 64, 128]
    for n in sizes:
        dib = bytearray(struct.pack('<IIIHHIIIIII', 40, n, 2*n, 1, 32, 0, 4*n*n, 0, 0, 0, 0))
        for j in reversed(range(n)):
            for i in range(n):
                inside = white = 0
                for dx in (.25, .75):
                    for dy in (.25, .75):
                        x, y = (i+dx)*36/n, (j+dy)*36/n
                        if max(0, abs(x-18)-10)**2 + max(0, abs(y-18)-10)**2 > 64:
                            continue
                        inside += 1
                        if (8.7**2 <= (x-17)**2 + (y-17)**2 <= 11.8**2
                                or (abs(x-y)<2.3 and 44 < x+y < 58)
                                or (1<abs(x-17)<3.2 and 14<y<20)):
                            white += 1
                dib.extend([round(c+(255-c)*white/4) for c in (214,87,38)] + [round(255*inside/4)])
        dib.extend(bytes(((n+31)//32)*4*n))
        images.append(dib)
    with path.open('xb') as f:
        f.write(struct.pack('<HHH', 0, 1, len(images)))
        offset = 6 + len(images)*16
        for n, bitmap in zip(sizes, images):
            f.write(struct.pack('<BBBBHHII', n, n, 0, 0, 1, 32, len(bitmap), offset))
            offset += len(bitmap)
        for bitmap in images:
            f.write(bitmap)


def main():
    if sys.platform != 'win32' or sys.maxsize < 2**32:
        raise SystemExit('请在 64 位 Windows 上构建')
    if probe(DEFAULT_TARGET) != 'clear':
        raise SystemExit('检测到游戏或无法检查进程，暂停构建')
    work = ROOT / 'build' / ('v' + __version__)
    out = ROOT / 'dist' / ('v' + __version__)
    if (out / 'QuietRun').exists():
        raise SystemExit('该版本已存在，请使用干净的构建目录')
    work.mkdir(parents=True, exist_ok=True)
    ico = work / 'quietrun.ico'
    if not ico.exists():
        icon(ico)
    env = os.environ.copy()
    env['PYINSTALLER_CONFIG_DIR'] = str(work / 'cache')
    subprocess.run([
        sys.executable, '-B', '-X', 'utf8', '-m', 'PyInstaller', '--windowed', '--onedir',
        '--name', 'QuietRun', '--icon', str(ico), '--noupx', '--log-level', 'WARN',
        '--specpath', str(work), '--workpath', str(work), '--distpath', str(out),
        '--paths', str(ROOT), '--add-data', str(ico) + ':res', str(ROOT / 'quietrun' / '__main__.py')
    ], cwd=ROOT, env=env, check=True)
    target = out / 'QuietRun'
    licenses = target / 'licenses'
    licenses.mkdir()
    py = Path(sys.base_prefix)
    for name, src in [('Python.txt', py / 'LICENSE.txt'), ('Tk.txt', py / 'tcl/tk8.6/license.terms')]:
        (licenses / name).write_bytes(src.read_bytes())
    for module in ['psutil', 'pyinstaller']:
        dist = importlib.metadata.distribution(module)
        for file in dist.files:
            if file.name.upper() in {'LICENSE', 'LICENSE.TXT', 'COPYING.TXT'}:
                (licenses / (module + '.txt')).write_bytes(file.locate().read_bytes())
                break
        else:
            raise RuntimeError(f'Missing license: {module}')
    print(target / 'QuietRun.exe')


if __name__ == '__main__':
    main()
