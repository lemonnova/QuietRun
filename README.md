# QuietRun

Windows 中文桌面工具，用一个可恢复的示例任务演示游戏避让、断点恢复和工作区空间分析。**v0.1 只提供回收预演，没有删除文件的功能。**

[下载 Windows x64 便携版](https://github.com/lemonnova/QuietRun/releases/tag/v0.1.0) · [测试记录](docs/verification.md) · [技术取舍](docs/design.md)

## 快速体验

下载 `QuietRun-v0.1.0-windows-x64.zip`，完整解压到本地可写目录，双击 `QuietRun.exe`。请保留旁边的 `_internal` 目录。便携版自带运行库，无需预装 Python。首版未经代码签名，下载后可用 PowerShell 的 `Get-FileHash` 对照发布页的 SHA-256。

1. 点击 **开始示例任务**。每秒写入一个 128 KiB 分片，一共 30 批。
2. 运行几批后开启 **模拟游戏中**。观察 5 秒，进度、分片和空间占用保持稳定。此时可点击 **回收预演**，候选应为 0。
3. 关闭窗口，再次打开同一个程序。确认暂停状态和批次数，关闭模拟。没有其他暂停原因时，冷却 3 秒后继续。
4. 完成后点击 **回收预演**。正常情况下会列出 30 个候选，共 3.75 MiB。实际释放 0 字节。最终产物、校验清单和检查点保留。

**自动检测** 默认按完整进程名匹配 `Overwatch.exe`，忽略大小写，可更改或关闭。若游戏实际在运行，关闭模拟后仍会等待。手动暂停需要手动解除，检测异常会保持等待并重试。关闭窗口时后台线程会完成当前安全写入并退出。再次打开后按检查点和当前条件恢复。

按 **F5** 重新核验，双击文件查看登记摘要。完成一次后可新建任务，顶部列表可在完成后复查历史记录。出现“需检查”时，先保留原件、核对提示，解决冲突后再点“重新检查”。程序不会自动覆盖同名文件。

## 数据范围

- 应用离线运行，无账号、遥测或常驻服务。仅比较进程名称，不控制游戏或其他外部程序。
- 便携版使用可执行文件旁的 `.quietrun-demo/`，源码版使用项目下的同名目录。每个任务有独立目录，包含分片、`result.bin` 和 `manifest.json`。SQLite 保存本地设置、相对文件名、引用和进度。
- 空间分析仅统计所选任务目录第一层可确认的普通文件和共享检查点的逻辑字节数。目录、链接和无法读取的文件不计大小。不会扫描全盘。每次完成示例会保留约 7.5 MiB 的数据，多次新建会累积。
- “受保护”表示不会进入预演候选，不会阻止其他程序修改文件。校验的是当前快照，外部修改可能到下一次核验才反映。使用本地可信、可写的目录，避免共享或同步目录。
- 首版只调度内置示例，尚未接入任意脚本、实际 AI 工作区或系统托盘。

## 从源码运行

在 Windows x64 使用含 Tcl/Tk 的 Python 3.12。以下命令在仓库根目录执行，`python` 应指向该解释器。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe -B -m quietrun
~~~

### 后台验收与打包

~~~powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -X utf8 -m unittest discover -s tests -v
& $py -B -X utf8 -m quietrun --demo --headless
& $py -B -X utf8 -m quietrun --ui-check --headless
& $py -m pip install -r requirements-build.txt
& $py -B -X utf8 tools/build.py
~~~

两项验收各自创建独立的 `.quietrun-proof-*` 目录，生成 `report.json` 或 `ui-report.json`。进程列表由测试注入，无需启动游戏。构建目标为 `dist/QuietRun/`。构建脚本拒绝覆盖已有发布目录。
