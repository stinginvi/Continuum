"""无界面、无档案写权限的项目发现。后台只读取来源元数据和目录身份。"""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .contracts import Agent, Stream
from .source_paths import folder, local, identify, Location


class DiscoveryAdapter(Protocol):
    profile: Agent
    def homes(self,previous="") -> tuple[str,...]: ...
    def streams(self,home) -> tuple[list[Stream],int]: ...


@dataclass(frozen=True)
class Candidate:
    location: Location
    updated: float
    sessions: tuple[Stream,...]

    @property
    def root(self):
        return self.location.root


@dataclass(frozen=True)
class SessionCandidate:
    stream: Stream
    updated: float
    root: Path | None
    title: str

    @property
    def name(self):
        return self.title or (self.root.name if self.root else "未归项目")+" · "+self.stream.thread[-8:]


@dataclass(frozen=True)
class Catalog:
    home: str
    items: tuple[Candidate,...]
    skipped: int
    sessions: tuple[SessionCandidate,...] = ()


def project_folder(value,home):
    path=folder(value)
    if path.is_relative_to(home) or Path(home).is_relative_to(path):
        raise ValueError("项目与会话存储位置不能包含彼此。")
    return path


def locate_project(value,home,known=()):
    cwd=project_folder(value,home)
    # 优先沿用显式绑定，嵌套仓库不能错误合并到上层项目。
    for path in (cwd,*cwd.parents):
        if path.parent==path or path==Path.home():
            break
        if path in known or local(path/".git").exists():
            root=project_folder(path,home)
            return identify(cwd,[root])
    return Location(cwd)


def catalog(adapter: DiscoveryAdapter,home,known=()):
    home=folder(home)
    streams,skipped=adapter.streams(home)
    counts=Counter(s.thread for s in streams)
    buckets={}
    cache={}
    sessions=[]
    titles=adapter.titles(home) if hasattr(adapter,"titles") else {}
    for s in streams:
        if counts[s.thread]!=1:
            skipped+=1
            continue
        try:
            updated=local(s.path).stat().st_mtime
        except (OSError,ValueError):
            skipped+=1
            continue
        if s.directory not in cache:
            try:
                cache[s.directory]=locate_project(s.directory,home,known) if s.directory else None
            except (OSError,ValueError):
                cache[s.directory]=None
        loc=cache[s.directory]
        sessions.append(SessionCandidate(s,updated,loc.root if loc else None,titles.get(s.thread,"")))
        if loc:
            buckets.setdefault(loc,[]).append((updated,s))
    items=[]
    for loc,rows in buckets.items():
        rows.sort(key=lambda pair:pair[0],reverse=True)
        items.append(Candidate(loc,rows[0][0],tuple(s for _,s in rows)))
    return Catalog(str(home),tuple(sorted(items,key=lambda x:-x.updated)),skipped,
                   tuple(sorted(sessions,key=lambda x:-x.updated)))


def available_bindings(capture,pid=None):
    if not capture:
        return {}
    try:
        if not local(folder(capture.config["home"])/"sessions").is_dir():
            return {}
    except (OSError,ValueError):
        return {}
    result={}
    for b in capture.bindings.values():
        if (b.get("thread") or b["state"]!="bound" or (pid and b["project"]!=pid)
                or Path(b["home"])!=Path(capture.config["home"])):
            continue
        try:
            loc=identify(b["root"],capture.config["roots"])
            if loc and capture.repo.route(b["home"],loc,False)==b:
                result[loc.root]=b
        except (ValueError,OSError):
            pass
    return result


def invalid_bindings(capture):
    valid=available_bindings(capture)
    return [b for b in capture.bindings.values() if b["state"]=="bound" and not b.get("thread")
            and Path(b["home"])==Path(capture.config["home"])
            and Path(b["root"]) not in valid]


def history(capture):
    """只列明已授权目录内或单独选定、身份未变的会话。不触发自动绑定。"""
    if not capture.config["enabled"]:
        raise ValueError("请先开启采集。")
    home=capture.config["home"]
    streams,_,_=capture.adapter.discover(home)
    ids=Counter(s.thread for s in streams)
    rows=[]
    for s in streams:
        if ids[s.thread]!=1:
            continue
        try:
            b=capture.binding_for(s,False)
            if b:
                rows.append((local(s.path).stat().st_mtime,b["project"],s))
        except (ValueError,OSError):
            continue
    return sorted(rows,key=lambda x:x[0],reverse=True)
