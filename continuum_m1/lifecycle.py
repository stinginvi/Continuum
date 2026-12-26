"""生命周期用例。这里不认识具体的 Agent、Qt、注册表和档案正文。"""
from dataclasses import dataclass
from typing import Protocol
from pathlib import Path
import time
import uuid


class ProcessProfile(Protocol):
    def approve(self, cli=""): ...


@dataclass(frozen=True)
class Registration:
    generation: str
    root: Path
    package: str
    cli: str
    digest: str


@dataclass(frozen=True)
class Report:
    generation: str
    cycle: str
    phase: str
    count: int


PHASES = {
    "idle":"正在等待客户端", "launch":"正在启动", "starting":"等待主程序就绪",
    "linked":"后台运行", "manual":"已手动接管", "grace":"等待 45 秒宽限期",
    "waiting":"等待安全提交", "release":"准备退出", "unknown":"应用身份待核实",
    "suppressed":"本周期已手动退出", "failed":"连续失败，已停止重试",
    "backoff":"启动异常，等待重试"
}


class Lifecycle:
    def __init__(self, platform, client, clock=time.monotonic):
        self.platform = platform
        self.client = client
        self.clock = clock
        self.cycle = ""
        self.started = None
        self.last = ""
        self.closed = False

    def status(self):
        p = self.platform
        try:
            config = p.config()
            if not config:
                return "发现残留登录项" if p.owned() else "未启用"
            if config.root != p.root:
                return "安装位置已改变，请检查并修复"
            if not p.owned() or p.disabled():
                return "登录项失效或被禁用"
            report = p.report(config)
            if not report:
                if self.started is not None and self.clock() - self.started < 6:
                    return "正在等待守护响应"
                return "守护未响应，请检查并修复"
            return PHASES.get(report.phase, "守护版本待核实")
        except (OSError, ValueError):
            return "登记或应用身份待核实"

    def enable(self, approved):
        p = self.platform
        if p.config() or p.occupied():
            raise ValueError("检测到已有登记，请先关闭联动或清理旧登记。")
        if approved != self.client.approve(approved.cli):
            raise ValueError("应用身份已发生变化，请重新核准。")
        new = Registration(uuid.uuid4().hex, p.root, approved.package, approved.cli, approved.digest)
        p.ensure_bundle()
        p.save(new)
        try:
            p.register()
            if not p.owned() or p.disabled():
                raise ValueError("登录项未生效，请在 Windows 启动应用中核对。")
            self.write(new, "manual", "-")
            p.start()
            self.started = self.clock()
        except Exception:
            self.disable()
            raise

    def disable(self):
        p = self.platform
        old = p.config()
        if old and old.root != p.root:
            raise ValueError("登记来自另一安装位置，请在原版本移除。")
        self.cycle = ""
        self.started = None
        if old:
            p.stop(old)
            p.forget(old)
        if p.owned():
            p.unregister()
        if p.owned():
            raise ValueError("未能移除专属登录项，请在设置中重试。")
        if old and p.occupied():
            raise ValueError("已停止联动。登录项被其他程序修改，已保留供本人核对。")

    def replacement(self):
        p=self.platform
        old=p.config()
        if not old:
            return None
        try:
            approved=self.client.approve(old.cli)
        except (OSError,ValueError):
            if not old.cli:
                raise
            candidates=self.client.cli_candidates()
            if len(candidates)!=1:
                raise ValueError("原 CLI 已失效，请关闭联动后重新选择。")
            approved=self.client.approve(candidates[0])
        if (old.root!=p.root or old.package!=approved.package or old.digest!=approved.digest
                or old.cli!=approved.cli):
            return old,approved

    def replace(self,previous,approved):
        p=self.platform
        p.ensure_bundle()
        if p.disabled() or self.replacement()!=(previous,approved):
            raise ValueError("登记或客户端身份变化，请重新检测。")
        p.release_previous(previous)
        self.cycle=""
        self.started=None
        self.enable(approved)

    def repair(self):
        p = self.platform
        old = p.config()
        if not old or old.root != p.root:
            raise ValueError("未找到本目录的有效登记。")
        approved = self.client.approve(old.cli)
        if old.package != approved.package or old.digest != approved.digest:
            raise ValueError("应用版本或路径已变，请先关闭联动，再重新核准。")
        p.ensure_bundle()
        if p.disabled():
            raise ValueError("请先在 Windows 启动应用中恢复此登录项。")
        if not p.occupied():
            p.register()
        if not p.owned():
            raise ValueError("同名登录项不属于本程序，未覆盖。")
        self.takeover()
        if not p.report(old):
            p.start()
            self.started = self.clock()

    def write(self, config, mode, cycle):
        key = (config.generation, cycle, mode)
        if key != self.last:
            self.platform.announce(*key)
            self.last = key

    def join(self, args):
        """仅接受当前守护在有效周期内发出的启动请求。普通启动总是手动归属。"""
        try:
            config = self.platform.config()
            if not config or config.root != self.platform.root:
                return not args
            if args:
                if len(args)!=3 or args[0]!="--follow" or args[1]!=config.generation:
                    return False
                r = self.platform.report(config)
                if not r or r.phase not in ("launch","starting","linked") or r.cycle!=args[2]:
                    return False
                self.cycle=r.cycle
            self.write(config, "auto" if self.cycle else "manual", self.cycle or "-")
            return True
        except (ValueError,OSError):
            return not args

    def takeover(self):
        self.cycle = ""
        config = self.platform.config()
        if config and config.root==self.platform.root:
            self.write(config, "manual", "-")

    def tick(self, busy):
        if not self.cycle or self.closed:
            return False
        config = self.platform.config()
        if not config or config.root!=self.platform.root:
            self.cycle = ""
            return False
        r = self.platform.report(config)
        if not r or r.cycle!=self.cycle:
            return False
        self.write(config, "busy" if busy else "auto", self.cycle)
        return not busy and r.phase=="release" and r.count==0

    def leave(self, explicit=True):
        if self.closed:
            return
        config = self.platform.config()
        if config and config.root==self.platform.root:
            r = self.platform.report(config)
            cycle = r.cycle if r else self.cycle or "-"
            self.write(config, "quit" if explicit else "done", cycle)
        self.closed = True
