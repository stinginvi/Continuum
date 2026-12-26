"""项目接入编排。发现、归档、交付授权与后台联动相互独立。"""
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3

from .automatic import token
from .discovery import catalog, invalid_bindings, available_bindings
from .policy import Scope


@dataclass(frozen=True)
class SetupPlan:
    home: str
    choices: tuple
    hooks: tuple
    follow: object
    auto: bool
    previous: tuple
    retire: dict | None = None
    threads: tuple = ()
    history: tuple = ()


class Setup:
    def __init__(self,capture,discovery,automation=None,lifecycle=None):
        self.capture=capture
        self.discovery=discovery
        self.auto=automation
        self.life=lifecycle
        self.key=discovery.profile.key

    def connections(self):
        return {Path(b["manifest"]["root"]):b for b in self.auto.connections.values()
                if b["adapter"]==self.key} if self.auto else {}

    def sources(self):
        return self.discovery.homes(self.capture.config["home"])

    def scan(self,home):
        # 在主线程取不可变副本。后台不接触档案或连接状态。
        known=tuple(Path(b["root"]) for b in self.capture.bindings.values()
                    if not b.get("thread") and b["state"]=="bound" and Path(b["home"])==Path(home)
                    and b["root"] not in self.capture.config.get("exact",[]))
        adapter=self.discovery
        return lambda:catalog(adapter,home,known)

    def targets(self,home):
        existing={root:b["project"] for root,b in self.connections().items()}
        for b in self.capture.bindings.values():
            if not b.get("thread") and b["state"]=="bound" and Path(b["home"])==Path(home):
                existing[Path(b["root"])]=b["project"]
        return existing

    def thread_targets(self,home):
        return {k:b["project"] for k,b in self.capture.thread_links(home).items() if b["state"]=="bound"}

    def saved(self,home):
        if not self.capture.config["home"] or Path(self.capture.config["home"])!=Path(home):
            return {},{}
        roots={root:b["project"] for root,b in available_bindings(self.capture).items()}
        return roots,self.thread_targets(home)

    def prepare_threads(self,home,choices):
        if not choices:
            raise ValueError("请至少选择一个会话。")
        c=self.capture.config
        if c["enabled"] and Path(home)!=Path(c["home"]):
            raise ValueError("更换会话库前请先暂停采集。")
        return SetupPlan(str(home),(),(),None,False,self.snapshot(),threads=tuple(choices))

    def snapshot(self):
        config=self.capture.config
        return (self.capture.epoch,config["home"],tuple(config["roots"]),
                tuple(sorted((k,b["state"],b["project"]) for k,b in self.capture.bindings.items())),
                tuple(sorted(str(k) for k in self.connections())),
                self.auto.links.state()["revision"] if self.auto else None)

    def prepare(self,home,choices,inject=False,follow=False,auto=False,retire=None):
        if not choices:
            raise ValueError("请至少选择一个项目。")
        if self.capture.config["enabled"] and Path(home)!=Path(self.capture.config["home"]):
            raise ValueError("更换会话库前，请在采集设置中暂停原来的采集。")
        if retire:
            if (retire not in invalid_bindings(self.capture) or len(choices)!=1
                    or choices[0][1]!=retire["project"] or inject or auto):
                raise ValueError("重新定位时请仅选择一个新位置，不调整其他授权。")
            if choices[0][0].root in self.connections():
                raise ValueError("目标位置存在旧的首句连接，请先核对并断开该连接。")
        hooks=[]
        if inject:
            if not self.auto or not self.auto.alive or self.key not in self.auto.adapters:
                raise ValueError("首句服务尚未就绪，请先只开启本地采集。")
            if self.auto.connections and not self.auto.links.state()["enabled"]:
                raise ValueError("首句带入已全部暂停。请先单独恢复，或仅设置采集。")
            adapter=self.auto.adapters[self.key]
            connected=self.connections()
            for i,(loc,pid) in enumerate(choices):
                if loc.root in connected:
                    if pid!=connected[loc.root]["project"]:
                        raise ValueError("该目录已连接其他项目，请先核对原连接。")
                    continue
                if pid and self.auto.work.branch(pid)!=self.auto.work.repo.main(pid):
                    raise ValueError("未来工作摘要仅适用于主线，请先切回主线。")
                hooks.append((i,adapter.inspect(str(loc.root),token())))
        client=self.life.client.approve() if follow else None
        return SetupPlan(str(home),tuple(choices),tuple(hooks),client,auto,self.snapshot(),retire)

    def with_history(self,plan,catalog):
        """冻结本次发现并选中的会话和目标下标。确认后不从整个档案反推范围。"""
        if Path(catalog.home)!=Path(plan.home):
            raise ValueError("会话库已变更，请重新发现。")
        if plan.threads:
            rows=tuple((src,i) for i,(src,_) in enumerate(plan.threads))
        else:
            roots={loc.root:i for i,(loc,_) in enumerate(plan.choices)}
            singles=self.capture.thread_links(plan.home)
            selected=[]
            for item in catalog.sessions:
                if item.root not in roots:
                    continue
                i=roots[item.root]
                b=singles.get(item.stream.thread)
                if b and (b["state"]!="bound" or b["project"]!=plan.choices[i][1]):
                    continue
                selected.append((item.stream,i))
            rows=tuple(selected)
        return replace(plan,history=rows)

    def apply(self,plan):
        if self.snapshot()!=plan.previous:
            raise ValueError("目录或连接已变化，请返回上一步重新确认。")
        if plan.retire and plan.retire not in invalid_bindings(self.capture):
            raise ValueError("原位置已恢复，请重新核对。")
        if plan.threads:
            previous=set(self.capture.bindings)
            links=self.capture.add_projects(plan.home,(),threads=plan.threads)
            added=sum(b["id"] not in previous for b in links)
            return [f"新增 {added} 个会话，沿用 {len(links)-added} 个已有归属。已开启新轮次采集。",
                    "未新增目录权限、首句连接或分享授权。"]
        links=self.capture.add_projects(plan.home,plan.choices,plan.auto,plan.retire)
        results=[f"已接入 {len(links)} 个项目，已开启新轮次采集。"]
        if plan.retire:
            results.append("已解除原采集绑定及其来源许可。新位置仅在本机采集，原档案保留。首句连接请在连接设置中单独核对。")
        for i,manifest in plan.hooks:
            link=links[i]
            pid=link["project"]
            name=Path(link["root"]).name
            try:
                work=next((k for k,v in self.capture.repo.store.labels(pid,"category").items()
                           if v=="工作"),None)
                if not work or self.auto.work.branch(pid)!=self.auto.work.repo.main(pid):
                    raise ValueError("请检查主线和工作分类。")
                self.auto.connect(pid,self.auto.work.branch(pid),self.key,manifest,
                                  Scope(set(),{work},False,True,link["id"]),self.auto.links.version(pid))
                results.append(name+"  ·  请在客户端审查两项钩子，收到调用后再确认就绪。")
            except (ValueError,OSError,sqlite3.Error) as exc:
                results.append(name+"  ·  首句接入未完成。"+(str(exc) if isinstance(exc,ValueError)
                               else "请在连接设置中核对。"))
        if plan.follow:
            try:
                self.life.enable(plan.follow)
                results.append("已登记桌面联动，请在后台设置中核对状态。")
            except (ValueError,OSError) as exc:
                results.append("联动未完成。"+(str(exc) if isinstance(exc,ValueError)
                               else "请在后台设置中检查并修复。"))
        return results


def install(window,discovery):
    """组合入口只在具备本地采集能力时挂载。"""
    controls=window.capture_ui
    if controls:
        controls.setup=Setup(controls.service,discovery,window.automation,
                             window.desktop.life if window.desktop else None)
        window.reload()
