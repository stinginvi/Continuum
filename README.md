# Continuum

Windows 上的本地 AI 对话档案与项目交接工具。把对话中的决定、约束和进度与原句关联，让新会话可以沿用已经确认的项目背景。

**v0.2.0 · Windows x64 · Python 3.12 · PySide6 Widgets · MIT**

> 当前公开版本提供编号摘要和本地原句定位。Windows Codex 桌面端的跨会话身份验证尚未通过，向模型提供原句的功能保持关闭。程序不会自动登记 MCP 工具。不要把本机目录、工具参数或摘要里的引用当作身份凭据。

![最近带入与编号回查，使用虚构项目](docs/recent.png)

## 试用

在 Windows 11 x64 安装 CPython 3.12 x64。用 PowerShell 进入仓库根目录，下面的命令会在项目本地安装锁定的依赖并构建目录包。构建守护程序还需要 Windows 自带的 .NET Framework 4.x x64 C# 编译器。

```powershell
$python = py -3.12 -c "import sys; print(sys.executable)"
.\build.ps1 -Python $python
.\dist\v0.2.0\Continuum\Continuum.exe
```

请保留完整的 Continuum 目录。主程序、首句钩子、控制程序、守护程序和 MCP 桥共用目录内的运行库。第一次构建需要联网下载依赖。

1. 新建项目，导入仓库中的 [虚构对话样例](Continuum_M2_试用样例.md)。尝试生成「继续主线、核对每包上限、导入进度」的交接预览。分享前需显式授权来源和分类。
2. 在「快速接入」选择项目或独立会话。可勾选「同时采集历史对话」。未勾选时只采集新轮次。
3. 如需自动带入，单独配置 Codex 项目连接，在客户端审查项目钩子。通过首句命中已授权内容后，打开「最近带入」，选择记录及编号，点击「本地定位原句」。
4. 「钩子已输出」表示钩子刷新标准输出后回执成功。模型是否接收、是否采用仍由宿主决定。可在连接设置中暂停、撤销或断开。

仅需验证界面和手动导入时，可直接从源码运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-m1.lock
.\.venv\Scripts\python.exe main.py
```

## 数据、授权与升级

- 档案位于 `%LOCALAPPDATA%\Continuum\data`。正文及敏感字段由当前 Windows 用户的 DPAPI 保护，SQLite 中还包含结构化元数据。请把整个目录当作私密资料保管。
- 手动交接、自动摘要、原句许可相互独立。采集不等于授权发送。开启摘要会向接收方发送符合条件的内容，请先核对授权范围。
- 项目接入可能创建或修改项目的 `.codex/hooks.json`，可能包含本机路径。提交项目仓库前检查改动。登录联动需另行开启。
- 从 v0.1.x 升级时，先退出旧版托盘与守护程序，备份完整数据目录。资料库从 v4 升级到 v5，原句许可初始为空。旧程序无法写入 v5。回退需停止新版，恢复升级前的备份和与之匹配的程序。不要在两版间共用正在写入的库。
- 项目路径变化后需要核对钩子和登录项指向。软件不会静默替换客户端信任记录。

## 验证与开发

```powershell
.\test.ps1 -Python $python
.\dist\v0.2.0\Continuum\Continuum.exe --smoke-test
```

测试使用虚构资料和临时档案。请在支持 Windows 桌面的交互式会话中运行。见 [v0.2 设计与验证范围](docs/v0.2.md)。

| 入口 | 职责 |
| --- | --- |
| `main.py`、`continuum_m1/window.py` | Windows 组合入口与桌面界面 |
| `domain.py`、`policy.py`、`selection.py`、`retrieval.py` | 记忆状态、权限、编号与选取 |
| `capture.py`、`agents/` | 增量采集及平台适配 |
| `automatic.py`、`expansion.py`、`raw_store.py` | 自动交接、回执、授权快照与直接引句复核 |
| `bridge_entry.py`、`mcp_entry.py`、`watch/` | 钩子和控制入口、独立 stdio 桥、Windows 守护程序 |

Python 内部模块保留在 `continuum_m1/` 下。请勿在公开 Issue、测试或截图中包含真实对话、个人目录、密钥和档案。

## 许可

项目源码以 [MIT](LICENSE) 发布。第三方依赖保留各自的许可证。公开仓库仅包含项目源码、构建与验证材料，不包含构建后的第三方运行库。
