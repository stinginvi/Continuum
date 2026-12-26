"""本地来源用例。适配器只读，写入与权限由应用服务控制。"""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import time
import sqlite3

from .contracts import Stream
from .source_paths import folder, identify
from .returns import strip_return

ERRORS=(ValueError,OSError,sqlite3.Error,TypeError,KeyError,AttributeError,RecursionError)


class Capture:
    def __init__(self,repo,adapter,clock=time.time):
        self.repo,self.adapter,self.clock=repo,adapter,clock
        self.config=repo.preferences()
        self.repo.work.freshness=self
        self.watch=set()
        self.errors=0
        self.problem=""
        self.due=True
        self.known={}
        self.stamps={}
        self.next_full=0
        self.scanning=False
        self.progress=0
        self.checked_at=0
        self.checked_count=0
        self.archived_count=0
        self.epoch=0
        self.refresh()

    def refresh(self):
        self.bindings=self.repo.bindings()
        self.cursors={key:(bid,detail) for key,bid,detail in self.repo.cursors()}

    def thread_links(self,home):
        return {b["thread"]:b for b in self.bindings.values() if b.get("thread")
                and b["state"]!="retired" and Path(b["home"])==Path(home)}

    def has_range(self):
        return bool(self.config["roots"]) or any(
            b["state"]=="bound" for b in self.thread_links(self.config["home"]).values())

    @staticmethod
    def in_scope(b,config):
        return Path(b["home"])==Path(config["home"]) and (bool(b.get("thread")) or
            any(Path(b["root"]).is_relative_to(r) for r in config["roots"]))

    def binding_for(self,src,auto):
        c=self.config
        b=self.thread_links(c["home"]).get(src.thread)
        if b:
            if b["state"]!="bound":
                return None
            if (src.identity,src.directory)!=(b["identity"],b["directory"]):
                raise ValueError("单独接入的会话身份已变化，请核对后重新接入。")
            return b
        loc=self.locate(src,c)
        return loc and self.repo.route(c["home"],loc,auto and self.automatic_for(loc))

    def enable(self,home,roots,auto=True,auto_roots=None):
        home=folder(home)
        roots=list(dict.fromkeys(str(folder(r)) for r in roots))
        threads={k for k,b in self.thread_links(home).items() if b["state"]=="bound"}
        if not (roots or threads) or not (home/"sessions").is_dir():
            raise ValueError("请选择含 sessions 的来源目录及至少一个允许的开发目录。")
        if any(Path(r).is_relative_to(home) or home.is_relative_to(Path(r)) for r in roots):
            raise ValueError("请将来源与允许归档的开发目录分开。")
        if self.config["enabled"]:
            raise ValueError("更改范围前请先暂停采集。")
        config=dict(home=str(home),roots=roots,auto=auto,enabled=True,since=self.clock(),paused=0)
        if auto_roots is not None:
            config["auto_roots"]=[r for r in auto_roots if r in roots]
        if Path(self.config["home"])==home:
            for name in ("last_mode","picked_sessions"):
                if name in self.config:
                    config[name]=self.config[name]
            config["exact"]=[r for r in self.config.get("exact",[]) if r in roots]
        # 初次启用仅登记文件头及末尾，不解析旧消息。启动补查沿用原游标。
        streams,self.watch,self.errors=self.adapter.discover(home)
        marks={}
        for src in streams:
            if src.thread in threads or (not src.archived and src.directory and any(Path(src.directory).is_relative_to(root) for root in roots)):
                marks[self.repo.key(home,src.thread).hex()]=self.adapter.initial(src)
        config["marks"]=marks
        self.repo.configure(config)
        self.config=config
        self.epoch+=1
        self.due=True
        self.stamps={}
        self.known={}
        self.problem=""
        self.refresh()

    def add_projects(self,home,choices,auto=False,retire=None,*,threads=()):
        """显式选择的项目。已开启时只为新增来源建基线，保留旧游标。"""
        from .discovery import project_folder
        home=folder(home)
        old=self.config
        same=bool(old["home"]) and home==Path(old["home"])
        if retire:
            if (self.bindings.get(retire["id"])!=retire or retire["state"]!="bound"
                    or len(choices)!=1 or choices[0][1]!=retire["project"]):
                raise ValueError("请重新选择待修复项目。")
        if old["enabled"] and not same:
            raise ValueError("更换会话库前请暂停采集。")
        if threads and (choices or auto or retire):
            raise ValueError("按会话接入不能同时改变项目目录。")
        if not (choices or threads) or not (home/"sessions").is_dir():
            raise ValueError("请先选择可用的项目。")
        roots=list(old["roots"]) if same else []
        if retire and retire["root"] in roots:
            roots.remove(retire["root"])
        for loc,_ in choices:
            root=project_folder(loc.root,home)
            if root not in map(Path,roots):
                roots.append(str(root))
        if len(set(loc.root for loc,_ in choices))!=len(choices):
            raise ValueError("请勿重复选择同一目录。")
        for loc,_ in choices:
            if identify(loc.root,roots)!=loc:
                raise ValueError("项目位置或仓库身份发生变化，请重新发现。")
        since=old["since"] if old["enabled"] else self.clock()
        streams,watch,errors=self.adapter.discover(home)
        marks=dict(old["marks"]) if old["enabled"] else {}
        existing=self.repo.bindings(home)
        selected={loc.root for loc,_ in choices}
        previous={Path(b["root"]) for b in existing.values() if b["state"]=="bound" and not b.get("thread") and b!=retire}
        singles=self.thread_links(home)
        requested={s.thread:s for s,_ in threads}
        destinations={s.thread:pid for s,pid in threads}
        retained={}
        counts=Counter(s.thread for s in streams)
        if len(requested)!=len(threads) or any(counts[k]!=1 for k in requested):
            raise ValueError("所选会话重复或已消失，请重新发现。")
        for src in streams:
            if src.thread in requested:
                expected=requested[src.thread]
                if (expected.identity,expected.directory)!=(src.identity,src.directory):
                    raise ValueError("所选会话身份已变化，请重新发现。")
                prior=self.binding_for(src,False) if same else None
                if prior:
                    if destinations[src.thread]!=prior["project"]:
                        raise ValueError("该会话已接入其他项目，请重新发现并核对归属。")
                    retained[src.thread]=prior
                    if old["enabled"]:
                        continue
                marks[self.repo.key(home,src.thread).hex()]=self.adapter.initial(src)
                continue
            if src.thread in singles:
                if not old["enabled"] and singles[src.thread]["state"]=="bound":
                    marks[self.repo.key(home,src.thread).hex()]=self.adapter.initial(src)
                continue
            if src.archived or not src.directory:
                continue
            path=Path(src.directory)
            if not any(path.is_relative_to(r) for r in roots):
                continue
            if old["enabled"]:
                if not any(path.is_relative_to(r) for r in selected-previous):
                    continue
                key=self.repo.key(home,src.thread)
                if not retire and (key in self.cursors or key.hex() in marks):
                    continue
            marks[self.repo.key(home,src.thread).hex()]=self.adapter.initial(src)
        automatic=list(old.get("auto_roots",old["roots"])) if same and old["auto"] else []
        automatic=[r for r in automatic if r in roots and (not retire or r!=retire["root"])]
        if auto:
            automatic=list(dict.fromkeys(automatic+[str(r) for r in selected]))
        exact=[r for r in old.get("exact",[]) if same and r in roots]
        for loc,_ in choices:
            if not loc.common and loc.root not in previous:
                exact.append(str(loc.root))
        config=dict(home=str(home),roots=roots,exact=list(dict.fromkeys(exact)),
                    auto=bool(automatic),auto_roots=automatic,
                    enabled=True,since=since,paused=0,marks=marks)
        additional=[(src,pid) for src,pid in threads if src.thread not in retained]
        config["last_mode"]="sessions" if threads else "projects"
        config["picked_sessions"]=([src.thread for src,_ in threads] if threads else
                                   old.get("picked_sessions",[]) if same else [])
        links=self.repo.register(config,choices,retire,additional)
        if threads:
            retained.update({link["thread"]:link for link in links})
            links=[retained[src.thread] for src,_ in threads]
        self.config=config
        self.watch,self.errors=watch,errors
        self.known,self.stamps={},{}
        self.problem=""
        self.epoch+=1
        self.next_full=0
        self.due=True
        self.refresh()
        return links

    def automatic_for(self,loc):
        c=self.config
        return c["auto"] and any(loc.root.is_relative_to(r) for r in c.get("auto_roots",c["roots"]))

    def pause(self):
        if not self.config["enabled"]:
            return
        # 已观察到的尾部变化不能因暂停而被当成已整理。
        for key,(bid,d) in self.cursors.items():
            b=self.bindings[bid]
            if b["state"]!="bound" or d.get("gap") or b["home"]!=self.config["home"]:
                continue
            if not self.in_scope(b,self.config):
                continue
            try:
                if self.adapter.unchanged(Stream(**d["stream"]),d["cp"]):
                    continue
            except ERRORS:
                pass
            d["gap"]="暂停时有未核对的轮次"
            self.repo.save(key,bid,d)
        config=dict(self.config,enabled=False,paused=self.clock())
        self.repo.configure(config)
        self.config=config
        self.epoch+=1
        self.scanning=False
        self.watch=set()
        self.known={}

    @staticmethod
    def locate(stream,config):
        return Capture.location(stream.directory,config)

    @staticmethod
    def location(directory,config):
        if not directory or not config["roots"]:
            return None
        loc=identify(directory,config["roots"])
        if loc and not loc.common and config.get("exact"):
            enclosing=[Path(r) for r in config["roots"] if loc.root.is_relative_to(r)]
            if enclosing:
                parent=max(enclosing,key=lambda p:len(p.parts))
                if parent in map(Path,config["exact"]) and parent!=loc.root:
                    return None
        return loc

    def choose(self,path,project=None,ignore=False):
        if not self.config["enabled"]:
            raise ValueError("请先启用允许目录。")
        loc=self.location(path,self.config)
        if not loc:
            raise ValueError("目录不在允许范围内。")
        b=self.repo.bind(self.config["home"],loc,project,"ignored" if ignore else "bound")
        self.refresh()
        self.epoch+=1
        self.due=True
        return b

    def unbind(self,bid):
        self.repo.unbind(bid)
        self.refresh()
        self.epoch+=1
        self.due=True

    def step(self,src,link,cp,since):
        def allowed(path):
            if link.get("thread"):
                # 授权仅指向这一份会话文件。缺少初始 cwd 时不推断目录许可。
                return not src.directory or path==src.directory
            if Path(path)==Path(src.directory):
                return True
            loc=self.location(path,self.config)
            return loc and (loc.root==Path(link["root"]) or not loc.common
                and not link["common"] and loc.root.is_relative_to(Path(link["root"])))
        return self.adapter.advance(src,cp,since,allowed)

    def process(self,src,key,link,history=None):
        c=self.config
        existing=self.cursors.get(key)
        fresh=not existing or existing[0]!=link["id"]
        detail={} if fresh else dict(existing[1])
        old=dict(detail)
        if not history and not fresh and detail.get("since")==c["since"] and not detail.get("gap"):
            if src.path==detail["stream"]["path"] and self.adapter.unchanged(src,detail["cp"]):
                return
        if history:
            cp=None
            start,end=history
        else:
            start,end=c["since"],float("inf")
            if detail.get("since")==start:
                cp=detail.get("cp")
            else:
                cp=c["marks"].get(key.hex())
                if detail.get("gap"):
                    # 暂停不能通过重置基线默默消除已知缺口。
                    detail["gap"]="暂停前存在缺口，请选择该线程补录"
                    self.repo.save(key,link["id"],detail)
                    return
        detail.update(stream=asdict(src),since=c["since"])
        while True:
            if not c["enabled"] or self.config is not c:
                return
            part=self.step(src,link,cp,start)
            cp=part.checkpoint
            turn=part.turn
            detail.update(cp=cp,gap=part.gap,pending=part.pending)
            if turn and turn.started>end:
                break
            if turn and turn.state!="outside":
                detail.update(discovered=max(detail.get("discovered",0),turn.ended),state=turn.state)
                detail["dropped"]=detail.get("dropped",0)+turn.dropped
                detail["unknown"]=detail.get("unknown",0)+turn.unknown
                turn,delivery=strip_return(self.repo.store,link["project"],turn)
            else:
                delivery=None
            if not history:
                self.repo.put(key,link,detail,turn,delivery)
                self.cursors[key]=(link["id"],dict(detail))
            elif turn and turn.state!="outside":
                # 补录只写指定时间段。单独的历史扫描不能推进日常增量位置。
                baseline=old or dict(stream=asdict(src),since=c["since"],gap="",pending="",
                                     cp=c["marks"].get(key.hex()) or self.adapter.baseline(src))
                self.repo.put(key,link,baseline,turn,delivery)
            if turn:
                self.progress+=1
            yield
            if not turn or cp.get("pos",0)>=src.size and self.adapter.unchanged(src,cp):
                break
        if history:
            if detail.get("gap"):
                raise ValueError("指定范围存在缺口，已保留完整轮次。")
            if (cp and cp["pos"]>=src.size and (not turn or turn.started<=end)
                    and (not old or not old.get("gap") or start<=old.get("since",0))):
                self.repo.save(key,link["id"],detail)
            self.refresh()

    def saved_turns(self,streams):
        return self.repo.saved_turns({self.repo.key(self.config["home"],s.thread) for s in streams})

    def backfill(self,path,start,end,expected=None):
        for _ in self.backfill_steps(path,start,end,expected):
            pass

    def history_index(self):
        """批量补录只发现一次来源，逐个打开前仍须由适配器复核会话头。"""
        if not self.config["enabled"]:
            raise ValueError("请先开启采集。")
        streams,_,_=self.adapter.discover(self.config["home"])
        counts=Counter(src.thread for src in streams)
        return {Path(src.path):src for src in streams if counts[src.thread]==1}

    def backfill_steps(self,path,start,end,expected=None,*,project=None,index=None):
        if not self.config["enabled"] or not 0<=start<end:
            raise ValueError("请先启用采集并指定有效时间范围。")
        refresh=getattr(self.adapter,"refresh_stream",None)
        if index is not None and refresh and expected:
            current=index.get(Path(path))
            src=refresh(current) if current else None
        else:
            src=self.history_index().get(Path(path))
        if not src:
            raise ValueError("请选择唯一且可识别的活跃或归档线程。")
        if expected and (src.thread,src.identity,src.directory)!=(expected.thread,expected.identity,expected.directory):
            raise ValueError("所选会话已变动，请重新选择。")
        link=self.binding_for(src,not expected)
        if not link:
            raise ValueError("请先接入此会话或绑定工作目录。")
        if project is not None and link["project"]!=project:
            raise ValueError("会话归属已变化，未补录到其他项目。")
        key=self.repo.key(self.config["home"],src.thread)
        self.epoch+=1
        try:
            yield from self.process(src,key,link,(start,end))
        finally:
            self.refresh()
            self.due=True

    def scan(self):
        for _ in self.cycle():
            pass

    def cycle(self,full=True):
        self.scanning=True
        try:
            yield from self._cycle(full)
        finally:
            self.scanning=False

    def _cycle(self,full):
        c=self.config
        if not c["enabled"]:
            return
        epoch=self.epoch
        self.problem=""
        self.checked_at=0
        self.due=False
        self.refresh()
        try:
            changed=any(Path(k).stat().st_mtime_ns!=v for k,v in self.stamps.items())
            if full or changed or time.monotonic()>=self.next_full:
                streams,watch,self.errors=self.adapter.discover(c["home"])
                self.next_full=time.monotonic()+30
            else:
                streams=list(self.known.values())
                watch=set(self.stamps)
        except ERRORS:
            self.next_full=0
            self.stamps={}
            self.problem="来源不可用"
            return
        self.known={s.path:s for s in streams}
        self.watch=watch
        self.stamps={}
        for path in watch:
            try:
                self.stamps[path]=Path(path).stat().st_mtime_ns
            except OSError:
                self.problem="来源目录变化，等待核对"
        counts=Counter(s.thread for s in streams)
        seen=set()
        for src in streams:
            if self.epoch!=epoch:
                return
            key=self.repo.key(c["home"],src.thread)
            if src.archived and key not in self.cursors and key.hex() not in c["marks"]:
                continue
            try:
                link=self.binding_for(src,True)
                if not link:
                    continue
                self.bindings[link["id"]]=link
                if counts[src.thread]!=1:
                    self.problem="同一线程存在多份记录，需先核对"
                    continue
                seen.add(key)
                self.watch.add(src.path)
                yield from self.process(src,key,link)
                if self.epoch!=epoch:
                    return
            except ERRORS as exc:
                self.problem=str(exc) if type(exc) is ValueError else "来源读取或提交失败"
            yield
        if self.epoch!=epoch:
            return
        self.refresh()
        for key,(bid,d) in self.cursors.items():
            link=self.bindings[bid]
            if (key not in seen and link["state"]=="bound" and self.in_scope(link,c)):
                d["gap"]="来源不可用或归属待核"
                self.repo.save(key,bid,d)

        bound=self.thread_links(c["home"])
        if any(b["state"]=="bound" and self.repo.key(c["home"],sid) not in seen
               for sid,b in bound.items()):
            self.problem=self.problem or "单独接入的会话不可用，请核对来源"
        self.checked_count=len(seen)
        self.archived_count=self.repo.saved_turns(seen)
        self.checked_at=self.clock()

    def issues(self):
        active=[d for bid,d in self.cursors.values() if self.bindings[bid]["state"]=="bound"
                and self.in_scope(self.bindings[bid],self.config)]
        gaps=[d["gap"] for d in active if d.get("gap")]
        waiting=gaps.count("轮次未结束")+gaps.count("末尾写入中")
        pending=sum(b["state"]=="pending" and self.in_scope(b,self.config) for b in self.bindings.values())
        return pending,len(gaps)-waiting,waiting

    def related(self,pid):
        for key,(bid,d) in self.cursors.items():
            b=self.bindings[bid]
            if b["project"]==pid and b["state"]=="bound":
                yield key,b,d

    def note(self,pid):
        if not self.config["enabled"] and self.config["paused"] and any(self.related(pid)):
            return "采集已暂停，仅据 "+datetime.fromtimestamp(self.config["paused"]).strftime("%Y-%m-%d %H:%M")+" 前的档案。"
        return ""

    def check(self,pid,request=None,gate=None):
        c=self.config
        if not c["home"]:
            return
        related=list(self.related(pid))
        active=[b for b in self.bindings.values() if b["project"]==pid and b["state"]=="bound"]
        if not active:
            return
        if self.problem:
            raise ValueError(self.problem+"，请到采集设置立即核对。")
        if c["enabled"]:
            if self.scanning or not self.stamps:
                raise ValueError("采集扫描未完成，请稍后再试。")
            if request:
                dirs=[k for k,v in self.stamps.items() if Path(k).stat().st_mtime_ns!=v]
                fresh=self.adapter.changes(dirs,set(self.known)|set(self.stamps))
            else:
                fresh,_,_=self.adapter.discover(c["home"])
            roots=[Path(b["root"]) for b in active if not b.get("thread")]
            for s in fresh:
                if (not s.archived and s.path not in self.known and
                        any(Path(s.directory).is_relative_to(r) for r in roots)):
                    self.due=True
                    if (request and gate and gate.matches(request["sid"],s.thread)
                            and self.adapter.current_input(s,None,request.get("turn"),request.get("prompt"))):
                        continue
                    raise ValueError("发现新来源，请先立即核对。")
        for _,b,d in related:
            gap=d.get("gap")
            if not c["enabled"]:
                if gap:
                    raise ValueError("暂停前的来源有缺口。")
                continue
            if not self.in_scope(b,c):
                raise ValueError("旧来源不在当前采集范围，请先核对或解绑。")
            src=Stream(**d["stream"])
            try:
                if not gap and self.adapter.unchanged(src,d["cp"]):
                    continue
                if (request and gate and gap in ("","轮次未结束",None)
                        and gate.matches(request["sid"],src.thread)
                        and self.adapter.current_input(src,d["cp"],request.get("turn"),request.get("prompt"))):
                    continue
            except ERRORS:
                pass
            self.due=True
            raise ValueError((gap or "有尚未核对的新记录")+"，请在采集设置立即核对。")
