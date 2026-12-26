"""本机归档根及 Git 工作树身份。只读元数据，不执行 Git 或仓库中的程序。"""
from dataclasses import dataclass
from pathlib import Path
import os
import re
import stat
import tempfile
from urllib.parse import urlsplit


def local(value):
    raw = str(value)
    if (not raw or not Path(raw).is_absolute() or raw.replace("/", "\\").startswith("\\\\")
            or ".." in Path(raw).parts or ":" in raw[len(Path(raw).drive):]):
        raise ValueError("请选择本机绝对路径。")
    path = Path(os.path.abspath(raw))
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise ValueError("只支持本机固定磁盘。")
    for p in (*reversed(path.parents), path):
        if p.is_symlink() or p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("不能访问链接或重解析点。")
    return path


def folder(value):
    path = local(value)
    if not path.is_dir() or path in (path.parent, Path.home(), Path(tempfile.gettempdir())):
        raise ValueError("请选独立目录，不可选家目录、系统临时根或盘符根。")
    return path


def remote_key(raw):
    text = re.split(r"[?#]", raw.strip().strip('"'), 1)[0].rstrip("/")
    scp = re.fullmatch(r"(?:[^/@]+@)?([\w.-]+):([^/].*)", text)
    if scp:
        host, repo = scp.groups()
    else:
        url = urlsplit(text)
        if url.scheme not in {"https","ssh","http","git"} or not url.hostname:
            return ""
        host, repo = url.hostname, url.path.lstrip("/")
        if url.port and (url.scheme,url.port) not in {("https",443),("ssh",22),("http",80)}:
            host += ":"+str(url.port)
    return host.lower()+"/"+repo.removesuffix(".git") if repo else ""


def metadata(path):
    path = local(path)
    if not path.is_file() or path.stat().st_size > 262144 or path.stat().st_nlink != 1:
        raise ValueError("Git 元数据不可核对。")
    return path.read_text(encoding="utf8")


def relative_to(base, value, roots):
    path = Path(os.path.abspath(base / value))
    if not any(path.is_relative_to(r) for r in roots):
        raise ValueError("工作树元数据超出允许根。")
    return folder(path)


@dataclass(frozen=True)
class Location:
    root: Path
    common: str = ""
    remote: str = ""


def identify(value, roots):
    # 先按路径组件筛选，再查询元数据。
    if not any(Path(value).is_relative_to(r) for r in roots):
        return None
    cwd = folder(value)
    for root in (cwd, *cwd.parents):
        if not any(root.is_relative_to(r) for r in roots):
            break
        git = local(root/".git")
        if not git.exists():
            continue
        if git.is_dir():
            common = git
        else:
            marker = metadata(git).strip()
            if not marker.startswith("gitdir:"):
                raise ValueError("无法核实工作树。")
            common = relative_to(root, marker[7:].strip(), roots)
        if (common/"commondir").exists():
            common = relative_to(common, metadata(common/"commondir").strip(), roots)
        if common.name != ".git":
            raise ValueError("无法核实 Git 公共目录。")
        remote = ""
        if local(common/"config").is_file():
            active = False
            for line in metadata(common/"config").splitlines():
                line = line.strip()
                if line.startswith("["):
                    active = line.casefold() == '[remote "origin"]'
                elif active and re.match(r"(?i)^url\s*=",line):
                    remote = remote_key(line.split("=",1)[1])
                    break
        return Location(root, os.path.normcase(str(common)), remote)
    return Location(cwd)
