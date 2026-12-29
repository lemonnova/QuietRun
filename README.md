# QuietRun

Windows 中文桌面工具。检测到游戏（例如：CS:GO 等）运行时，暂停示例任务和目录统计，待游戏退出后自动继续。可查看 **Codex、DSH Desktop、Qoder、WorkBuddy、Cursor、Claude Code、TRAE、Antigravity** 的目录占用。**只读分析，回收仅预演，不删除文件。**

[下载 Windows x64 便携版](https://github.com/lemonnova/QuietRun/releases/tag/v0.1.2) · [测试记录](docs/verification.md) · [技术取舍](docs/design.md)

## 快速体验

下载 `QuietRun-v0.1.2-windows-x64.zip`，完整解压到本地可写目录，双击 `QuietRun.exe`。请保留旁边的 `_internal` 目录。便携版自带运行库，无需预装 Python。程序未经代码签名，下载后可用 PowerShell 的 `Get-FileHash` 对照发布页的 SHA-256。

### 查看 AI 客户端占用

点击顶部 **AI 客户端**，选中一行后点击 **分析所选**。每次只统计一个客户端，显示文件数、逻辑大小和状态。没有找到预设目录时，或数据目录是联接时，可点击 **指定目录**，手动选取真实本地目录，仅替代这一次的统计范围。

| 客户端 | 用户目录下的预设 | %APPDATA% 下的预设 |
| --- | --- | --- |
| Codex | `.codex`，优先采用 `CODEX_HOME` | `Codex` |
| DSH Desktop | `.dsh` | `DSH Desktop` |
| Qoder | `.qoder` | `Qoder` |
| WorkBuddy | `.workbuddy` | `WorkBuddy` |
| Cursor | `.cursor` | `Cursor` |
| Claude Code | `.claude` | — |
| TRAE | `.trae` | `Trae` |
| Antigravity | `.gemini/antigravity` | `Antigravity` |

以上是目录预设，不保证覆盖每个安装渠道或自定义工作区。统计按需进行，只读取文件系统元数据，跳过目录联接、符号链接、硬链接和不可访问项。结果仅在本次运行中显示。每次最多检查 25 万项，深度上限 40 层，部分结果会标示。关闭软件会终止客户端统计，不保存扫描进度。**所有客户端文件都排除在回收预演之外。**

### 验证示例任务的暂停和恢复

1. 点击 **开始示例任务**。每秒写入一个 128 KiB 分片，一共 30 批。
2. 运行几批后开启 **模拟游戏中**。观察 5 秒，进度、分片和空间占用保持稳定。此时可点击 **回收预演**，候选应为 0。
3. 关闭窗口，再次打开同一个程序。确认暂停状态和批次数，关闭模拟。没有其他暂停原因时，冷却 3 秒后继续。
4. 完成后点击 **回收预演**。正常情况下会列出 30 个候选，共 3.75 MiB。实际释放 0 字节。最终产物、校验清单和检查点保留。

**自动检测** 默认匹配 CS:GO 的 `csgo.exe` 和 CS2 的 `cs2.exe`，按完整进程名比较，忽略大小写。设置为其他名称时只匹配该名称。若游戏实际在运行，关闭模拟后仍会等待。手动暂停需要手动解除，检测异常会保持等待并重试。关闭窗口时后台线程会完成当前安全写入并退出。再次打开后按检查点和当前条件恢复。

从 v0.1.0 升级时，建议单独解压。若需沿用旧任务，退出旧版后将原来的整个 `.quietrun-demo` 复制到尚无数据的新版目录，保留旧版备份。新版会升级数据库格式，并将旧默认值 `Overwatch.exe` 一次性改为 `csgo.exe`。旧版没有记录该值是否手动设置，仍需它时可在升级后重新指定。其他自定义名称不变。旧版无法打开升级后的数据库。

按 **F5** 重新核验，双击文件查看登记摘要。完成一次后可新建任务，顶部列表可在完成后复查历史记录。出现“需检查”时，先保留原件、核对提示，解决冲突后再点“重新检查”。程序不会自动覆盖同名文件。

## 数据范围

- 应用离线运行，无账号、遥测或常驻服务。仅比较进程名称，不控制游戏或其他外部程序。
- 便携版使用可执行文件旁的 `.quietrun-demo/`，源码版使用项目下的同名目录。每个任务有独立目录，包含分片、`result.bin` 和 `manifest.json`。SQLite 保存本地设置、相对文件名、引用和进度。
- 任务工作区只统计所选任务目录第一层可确认的普通文件和共享检查点的逻辑字节数。目录、链接和无法读取的文件不计大小。不会扫描全盘。每次完成示例会保留约 7.5 MiB 的数据，多次新建会累积。
- “受保护”表示不会进入预演候选，不会阻止其他程序修改文件。校验的是当前快照，外部修改可能到下一次核验才反映。使用本地可信、可写的目录，避免共享或同步目录。
- 任务调度目前只接入内置示例。客户端页面提供目录统计，不接管客户端进程、会话或外部脚本。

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

两项验收各自创建独立的 `.quietrun-proof-*` 目录，生成 `report.json` 或 `ui-report.json`。进程列表由测试注入，无需启动游戏。构建目标为 `dist/v0.1.2/QuietRun/`。构建脚本拒绝覆盖已有发布目录。
