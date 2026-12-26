"""Codex 只读探测。客户端探测只查安装元数据，目录发现需用户主动发起。"""
import json
import os
from pathlib import Path

from .registry import DESKTOP
from ..source_paths import folder, local


def cli_candidates(paths=None, npm=None):
    """仅枚举明确的安装位置。绝不执行发现的程序或搜索当前工作目录。"""
    if paths is None:
        paths=os.environ.get("PATH","").split(os.pathsep)
    if npm is None:
        npm=os.environ.get("APPDATA","")
    found=[]
    for value in paths:
        try:
            base=folder(value.strip('"'))
            if base==Path.cwd():
                continue
            file=local(base/"codex.exe")
            if file.is_file() and file not in found:
                found.append(file)
        except (ValueError,OSError):
            continue
    if npm:
        try:
            base=local(Path(npm)/"npm/node_modules/@openai/codex")
            for vendor in (base/"vendor",base/"node_modules/@openai/codex-win32-x64/vendor",
                           base/"node_modules/@openai/codex-win32-arm64/vendor"):
                for arch in ("x86_64-pc-windows-msvc","aarch64-pc-windows-msvc"):
                    file=local(vendor/(arch+"/codex/codex.exe"))
                    if file.is_file() and file not in found:
                        found.append(file)
        except (ValueError,OSError):
            pass
    return tuple(map(str,found))


class CodexDiscovery:
    profile=DESKTOP

    def __init__(self,source):
        self.source=source

    def homes(self,previous=""):
        found=[]
        for value in (previous,self.source.default_home(),Path.home()/".codex"):
            if not value:
                continue
            try:
                home=folder(value)
                if local(home/"sessions").is_dir() and home not in found:
                    found.append(home)
            except (ValueError,OSError):
                continue
        return tuple(map(str,found))

    def streams(self,home):
        root=folder(home)
        if not local(root/"sessions").is_dir():
            raise ValueError("还没有可用的 Codex 记录。请先在本机完成一轮对话。")
        streams,_,errors=self.source.discover(root)
        return streams,errors

    def titles(self,home):
        """可选的本地标题索引。只作展示，不用它决定来源、项目或权限。"""
        result={}
        try:
            path=local(folder(home)/"session_index.jsonl")
            if not path.is_file() or path.stat().st_nlink!=1:
                return result
            with path.open("rb") as f:
                while line:=f.readline(65537):
                    if len(line)>65536:
                        break
                    try:
                        entry=json.loads(line)
                        key,title=entry["id"],entry["thread_name"]
                        if isinstance(key,str) and isinstance(title,str):
                            result[key]=" ".join(title.split())[:120]
                    except (ValueError,KeyError,TypeError,RecursionError):
                        continue
        except (ValueError,OSError):
            pass
        return result
