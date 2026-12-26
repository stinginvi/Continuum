"""项目双钩子。仅负责客户端协议和配置，不接触记忆库。"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from ..contracts import Event
from .registry import DESKTOP


class CodexProtocol:
    @staticmethod
    def decode(data):
        def field(name,limit):
            value=data.get(name)
            return value if isinstance(value,str) and 0<len(value)<=limit and "\0" not in value else ""
        sid = field("session_id",256)
        cwd = field("cwd",4096)
        if not sid:
            raise ValueError("无会话标识")
        if data.get("hook_event_name")=="SessionStart":
            kind = "start" if data.get("source")=="startup" and cwd else "cancel"
            return Event(kind,sid,cwd)
        if data.get("hook_event_name")=="UserPromptSubmit":
            return Event("submit",sid,cwd,field("turn_id",256),field("prompt",4096))
        return Event("cancel",sid,cwd)

    @staticmethod
    def encode(summary):
        if not summary or len(summary)>800 or len(summary.encode("utf-8"))>2000:
            return {}
        return {"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":summary}}


def fingerprint(content):
    return hashlib.sha256(content).hexdigest()


def file_hash(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def clean_path(value):
    if not value or not Path(value).is_absolute() or str(value).startswith(("//","\\\\")):
        raise ValueError("仅支持本机绝对路径。")
    path=Path(os.path.abspath(value))
    for part in (path,*path.parents):
        if part.is_symlink() or (part.exists() and getattr(part.lstat(),"st_file_attributes",0)
                                 & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("不支持符号链接或重解析点。")
    return path


def directory(value):
    path=clean_path(value)
    if not path.is_dir() or path==Path.home() or path==path.parent:
        raise ValueError("请选择独立的本机项目目录。")
    return path


def belongs(root,cwd):
    try:
        root,current=directory(root),directory(cwd)
        if not current.is_relative_to(root):
            return False
        while current!=root:
            if (current/".git").exists() or (current/".codex"/"hooks.json").exists():
                return False
            current=current.parent
        return True
    except (OSError,ValueError):
        return False


def unique(pairs):
    data={}
    for key,value in pairs:
        if key in data:
            raise ValueError("钩子文件有重复字段，已停止。")
        data[key]=value
    return data


def read(path):
    clean_path(path)
    if not path.exists():
        return None,{}
    if not path.is_file() or path.stat().st_size>1024*1024 or path.stat().st_nlink!=1:
        raise ValueError("钩子配置的类型、链接或大小异常。")
    raw=path.read_bytes()
    try:
        obj=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=unique,
                       parse_constant=lambda x: (_ for _ in ()).throw(ValueError()))
    except (ValueError,RecursionError):
        raise ValueError("现有钩子文件格式不明确，未改动。") from None
    if not isinstance(obj,dict) or not isinstance(obj.get("hooks",{}),dict):
        raise ValueError("现有钩子配置结构不兼容。")
    for groups in obj.get("hooks",{}).values():
        if not isinstance(groups,list) or any(not isinstance(g,dict) or not isinstance(g.get("hooks"),list)
                                             or not all(isinstance(h,dict) for h in g["hooks"]) for g in groups):
            raise ValueError("现有钩子分组不兼容。")
    return raw,obj


def encode(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode("utf-8")


def exchange(path,expected,new):
    """调用方已在本地保存受保护的原文副本。只替换指纹仍符合预期的配置。"""
    clean_path(path)
    if read(path)[0]!=expected:
        raise ValueError("配置已被其他程序改动，请重新核对。")
    if new is None:
        if expected is not None:
            path.unlink()
        return
    path.parent.mkdir(exist_ok=True)
    clean_path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    try:
        if read(path)[0]!=expected:
            raise ValueError("配置已变化，未替换。")
        if expected is None:
            tmp.rename(path)
        else:
            os.replace(tmp,path)
        if read(path)[0]!=new:
            raise ValueError("钩子配置回读不一致，请检查。")
    finally:
        tmp.unlink(missing_ok=True)


class ProjectHooks:
    profile=DESKTOP

    def __init__(self,exe,lab=False):
        self.exe=Path(exe).absolute()
        self.lab=lab

    def contains(self,manifest,cwd):
        return belongs(manifest["root"],cwd)

    def definitions(self,connection):
        path=self.exe.as_posix()
        if not re.fullmatch("[a-f0-9]{32}",connection) or re.search(r'["\x60$%&|^!<>\r\n]',path):
            raise ValueError("请使用不含命令特殊字符的安装路径。")
        args=' --lab' if self.lab else ''
        # Codex Windows 通过 PowerShell 执行。加引号的路径需要调用运算符。
        literal=path.replace("'","''")
        command=f"& '{literal}' {connection}{args}"
        return {event:{"hooks":[{"type":"command","command":command,
                                "commandWindows":command,"timeout":3}]}
                for event in ("SessionStart","UserPromptSubmit")}

    def inspect(self,root,connection):
        root=directory(root)
        path=root/".codex"/"hooks.json"
        before,obj=read(path)
        own=self.definitions(connection)
        if "continuum-hook" in json.dumps(obj).casefold():
            raise ValueError("已有同名钩子，请先核对旧连接。")
        for event,group in own.items():
            obj.setdefault("hooks",{}).setdefault(event,[]).append(group)
        installed=encode(obj)
        return dict(root=str(root),path=str(path),id=connection,
                    original=before.hex() if before is not None else None,installed=installed.hex(),
                    own=own,exe=file_hash(self.exe),hash=fingerprint(installed),
                    created_dir=not path.parent.exists())

    def install(self,plan):
        original=bytes.fromhex(plan["original"]) if plan["original"] is not None else None
        exchange(Path(plan["path"]),original,bytes.fromhex(plan["installed"]))

    def verify(self,m):
        try:
            raw,_=read(Path(m["path"]))
            return bool(raw and fingerprint(raw)==m["hash"] and m["own"]==self.definitions(m["id"])
                        and file_hash(self.exe)==m["exe"])
        except (OSError,ValueError):
            return False

    def remove(self,m):
        path=Path(m["path"])
        directory(m["root"])
        current,obj=read(path)
        old=bytes.fromhex(m["original"]) if m["original"] is not None else None
        if current is None or current==old:
            return
        if fingerprint(current)==m["hash"]:
            result=old
        else:
            groups=obj.get("hooks",{})
            for event,group in m["own"].items():
                entries=groups.get(event,[])
                if entries.count(group)>1:
                    raise ValueError("发现重复定义，请本人检查。")
                if group in entries:
                    entries.remove(group)
                    if not entries:
                        del groups[event]
            if m["id"] in json.dumps(obj) or "continuum-hook" in json.dumps(obj).casefold():
                raise ValueError("自有钩子已被改写。已停用许可，保留配置供核对。")
            result=encode(obj)
        exchange(path,current,result)
        if result is None and m.get("created_dir") and not any(path.parent.iterdir()):
            path.parent.rmdir()
