# Continuum

在 Windows 上整理 AI 对话，把确认过的决定带到新会话。比如你和助手讨论过三种封面配色，最后定了绿色。下次开新会话时，Continuum 可以带上这条决定，你也可以按编号回到当时的原话。

**[下载 Windows x64 便携版 · v0.2.0 · 43 MB](https://github.com/stinginvi/Continuum/releases/download/v0.2.0/Continuum-v0.2.0-Windows-x64.zip)**　|　**[中文使用教程](docs/guide.md)**　|　[发布页](https://github.com/stinginvi/Continuum/releases/tag/v0.2.0)　|　[SHA-256 校验文件](https://github.com/stinginvi/Continuum/releases/download/v0.2.0/Continuum-v0.2.0-Windows-x64.zip.sha256)

## 下载后怎么用

1. 在 Windows x64 上右键点击下载的 ZIP，选择「全部解压」，放到一个打算长期保留的目录。
2. 打开解压后的 `Continuum` 文件夹，双击 **`Continuum.exe`**。保留文件夹里的所有文件，无需安装 Python。
3. **第一次试用**，点「新建项目」→「导入对话」，按[海报配色示例](docs/guide.md#第一次手动交接)粘贴三句话，生成第一份交接预览。全程可以只用虚构资料，无需连接 Codex。

> **从 v0.1.x 升级**　请先退出旧版托盘和守护程序，备份 `%LOCALAPPDATA%\Continuum\data`。新版会升级资料库，旧版无法写入升级后的库。[查看升级与恢复步骤](docs/guide.md#升级备份与卸载)

## 你想做什么

| 目标 | 从这里开始 |
| --- | --- |
| 把 ChatGPT、Claude 或其他工具里的对话交给下一个助手 | [粘贴文字或打开文件，选择接收方并预览摘要](docs/guide.md#第一次手动交接) |
| 自动归档本机 Codex 对话，包括没有项目目录的会话 | [快速接入与历史补录](docs/guide.md#接入本机的-codex-对话) |
| 确认历史是否补完，检查最后一轮有没有入库 | [看懂采集状态](docs/guide.md#怎么看采集是否完成) |
| 让 Codex 新会话的第一句话用上项目背景 | [设置首句自动带入](docs/guide.md#让-codex-新会话带上背景) |
| 找到决定的出处，更新已经改变的决定 | [原句、纠错与后续交接](docs/guide.md#核对原句和更新决定) |
| 暂停、解绑或设置随 Codex 启停 | [管理开关和后台运行](docs/guide.md#暂停断开与后台运行) |

## 一条决定是怎么带过去的

Continuum 在本机按规则整理对话。明确的用户决定可以生效，助手建议保留为待确认内容。遇到冲突，相应记忆会暂停交接。你可以先看摘要，也可以只把指定项目的合格摘要授权给 Codex。

![虚构项目的「最近带入」窗口，可选择记录和编号，在本机定位原句](docs/recent.png)

- **采集和发送分开控制。** 接入会话只用于归档。手动交接需要选择接收方、来源和分类，首句自动带入需另行授权。任务文字会随手动摘要一起交付。
- **原句留在本机。** v0.2.0 支持按编号本地回查。Windows Codex 桌面端的会话身份验证尚未通过，向模型提供原句的功能关闭，程序不会自动登记 MCP 工具。
- **保护好本地档案。** 正文及敏感字段使用当前 Windows 用户的 DPAPI 保护，资料库还含结构化元数据。请勿把档案、真实对话、密钥或含个人路径的截图上传到公开 Issue。

[常见问题](docs/guide.md#常见问题) · [版本设计与验证范围](docs/v0.2.md) · [报告问题](https://github.com/stinginvi/Continuum/issues)

## 开发者指南

普通用户可直接使用上方的 Windows 便携包。以下命令供需要修改源码、运行测试或自行打包的开发者使用。

### 从源码构建

在 Windows 11 x64 安装 CPython 3.12 x64。用 PowerShell 进入仓库根目录，下面的命令会在项目本地安装锁定的依赖并构建目录包。构建守护程序还需要 Windows 自带的 .NET Framework 4.x x64 C# 编译器。

```powershell
$python = py -3.12 -c "import sys; print(sys.executable)"
.\build.ps1 -Python $python
.\dist\v0.2.0\Continuum\Continuum.exe
```

请保留完整的 Continuum 目录。主程序、首句钩子、控制程序、守护程序和 MCP 桥共用目录内的运行库。第一次构建需要联网下载依赖。

可用 [虚构对话样例](Continuum_M2_试用样例.md) 测试冲突与修订。

### 直接运行源码

仅需验证界面和手动导入时，可直接从源码运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-m1.lock
.\.venv\Scripts\python.exe main.py
```

### 运行测试与自检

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
