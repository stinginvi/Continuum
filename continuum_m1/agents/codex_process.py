"""只读 Windows 包清单。将核准客户端转换为守护所需的固定身份。"""
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path
from .codex import file_hash, clean_path
from .registry import DESKTOP

FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"


@dataclass(frozen=True)
class ApprovedClient:
    package: str
    desktop: str
    cli: str = ""
    digest: str = ""


class CodexProcess:
    profile = DESKTOP

    def cli_candidates(self):
        from .codex_discovery import cli_candidates
        return cli_candidates()

    def installed(self):
        kernel = ct.windll.kernel32
        count, size = wt.UINT(), wt.UINT()
        rc = kernel.GetPackagesByPackageFamily(FAMILY, ct.byref(count), None, ct.byref(size), None)
        if rc != 122 or not 0 < count.value <= 64 or not 0 < size.value <= 32768:
            return []
        names = (wt.LPWSTR * count.value)()
        buffer = ct.create_unicode_buffer(size.value)
        if kernel.GetPackagesByPackageFamily(FAMILY, ct.byref(count), names, ct.byref(size), buffer):
            return []
        found = []
        for name in names:
            if not name.startswith("OpenAI.Codex_") or not name.endswith("__2p2nqsd0c76g0"):
                continue
            length = wt.UINT(32768)
            path = ct.create_unicode_buffer(length.value)
            if kernel.GetPackagePathByFullName(name, ct.byref(length), path):
                continue
            exe = Path(path.value) / "app" / "ChatGPT.exe"
            if exe.is_file():
                found.append(ApprovedClient(name, str(exe)))
        return found

    def approve(self, cli=""):
        packages = self.installed()
        if len(packages) != 1:
            raise ValueError("未找到唯一可信的 Codex 桌面安装，请检查安装或更新状态。")
        desktop = packages[0]
        if not cli:
            return desktop
        path = clean_path(cli)
        if not path.is_file() or path.name.casefold() != "codex.exe":
            raise ValueError("请明确选择本机的 codex.exe。")
        return ApprovedClient(desktop.package, desktop.desktop, str(path), file_hash(path))
