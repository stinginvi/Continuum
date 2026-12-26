"""真实档案、真实登录项和用户项目均不参与这些测试。"""
import ast
import json
import os
from pathlib import Path
import sys
import time
import winreg

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QSystemTrayIcon

from continuum_m1.agents.codex_process import ApprovedClient
from continuum_m1.agents.codex import ProjectHooks
from continuum_m1.automatic import AutoInjectService,token
from continuum_m1.archive import Scope
from continuum_m1.desktop_ui import Desktop,Settings
from continuum_m1.gate import Gate
from continuum_m1.lifecycle import Lifecycle,Report
from continuum_m1.link_store import LinkStore
from continuum_m1.maintenance import Maintenance
from continuum_m1.parser import parse
from continuum_m1.window import Window
from continuum_m1.windows_lifecycle import (WindowsLifecycle, Wake, RUN, APPROVAL, process_matches,
                                              read_lines,write_lines)
from continuum_m1.widgets import STYLE

CLIENT=ApprovedClient("OpenAI.Codex_0_x64__2p2nqsd0c76g0","mock")


class Clients:
    def approve(self,cli=""):
        return CLIENT


class FakeStartup:
    def __init__(self):
        self.values={}
    def get(self,k):
        return self.values.get(k)
    def install(self,cmd):
        assert RUN not in self.values
        self.values[RUN]=(cmd,winreg.REG_SZ)
    def remove(self,cmd):
        assert self.values[RUN]==(cmd,winreg.REG_SZ)
        del self.values[RUN]


class Platform(WindowsLifecycle):
    def __init__(self,path):
        super().__init__(path/"life",path,FakeStartup())
        self.active=None
        self.starts=0
    def ensure_bundle(self):
        pass
    def report(self,config):
        return self.active
    def start(self):
        self.starts+=1
    def stop(self,config):
        self.active=None


@pytest.fixture
def life(tmp_path):
    return Lifecycle(Platform(tmp_path),Clients())


def linked(life):
    life.enable(CLIENT)
    p=life.platform
    c=p.config()
    p.active=Report(c.generation,"cycle","launch",1)
    assert life.join(["--follow",c.generation,"cycle"])
    return p,c


def test_default_no_external_changes(life):
    p=life.platform
    assert life.join(()) and life.status()=="未启用"
    assert not p.base.exists() and not p.startup.values
    assert not life.join(["--follow","bogus","bogus"])


def test_register_repair_remove(life):
    p,c=linked(life)
    assert p.owned() and p.starts==1
    assert read_lines(p.owner)[-1]=="auto"
    p.active=None
    life.repair()
    assert p.starts==2
    life.disable()
    assert not p.owned() and not p.config()
    assert not life.tick(False)


def test_disabled_registration_rolls_back(life):
    p=life.platform
    p.startup.values[APPROVAL]=(bytes([3]),winreg.REG_BINARY)
    with pytest.raises(ValueError):
        life.enable(CLIENT)
    assert not p.occupied() and not p.config() and not p.starts


def test_preserve_mutated_startup(life):
    p,c=linked(life)
    p.startup.values[RUN]=("third-party",winreg.REG_SZ)
    with pytest.raises(ValueError):
        life.disable()
    assert not p.config() and p.startup.values[RUN][0]=="third-party"
    with pytest.raises(ValueError):
        life.enable(CLIENT)


def test_invalid_profile_and_launch_rollback(life,monkeypatch):
    with pytest.raises(ValueError):
        life.enable(ApprovedClient("wrong","wrong"))
    def error():
        raise OSError("startup")
    monkeypatch.setattr(life.platform,"start",error)
    with pytest.raises(OSError):
        life.enable(CLIENT)
    assert not life.platform.occupied() and not life.platform.config()


def test_bad_generation_and_stale_report(life):
    p,c=linked(life)
    assert not life.join(["--follow",c.generation,"wrong"])
    write_lines(p.state,["life1",c.generation,str(os.getpid()),"cycle","release","0"]+["0"]*7)
    assert WindowsLifecycle.report(p,c) is None
    assert not process_matches(os.getpid(),p.program)


def test_takeover_and_busy(life):
    p,c=linked(life)
    p.active=Report(c.generation,"cycle","release",0)
    assert not life.tick(True) and read_lines(p.owner)[-1]=="busy"
    assert life.tick(False)
    life.takeover()
    assert not life.tick(False) and read_lines(p.owner)[-1]=="manual"
    life.leave()
    assert read_lines(p.owner)[-2:]==["cycle","quit"]


@pytest.mark.parametrize("phase,count",[("release",1),("grace",0),("unknown",-1),("linked",1),("failed",0)])
def test_exit_not_permitted(life,phase,count):
    p,c=linked(life)
    p.active=Report(c.generation,"cycle",phase,count)
    assert not life.tick(False)


def test_wake_is_one_shot(monkeypatch):
    from continuum_m1 import windows_lifecycle as win
    # 隔离命名空间，测试不能唤醒真实实例。
    suffix=token()
    original=win.win32event.CreateEvent
    monkeypatch.setattr(win.win32event,"CreateEvent",lambda sa,m,i,n:original(sa,m,i,n+suffix))
    a,b=Wake(),Wake()
    try:
        assert b.existing
        b.send()
        assert a.received() and not a.received()
    finally:
        a.close()
        b.close()


class Tray:
    available=True
    def __init__(self,icon,parent):
        self.activated=QSystemTrayIcon(parent).activated
        self.visible=False
        self.hints=0
    def isSystemTrayAvailable(self):
        return self.available
    def isVisible(self):
        return self.visible
    def setContextMenu(self,value):
        self.menu=value
    def setToolTip(self,value):
        self.tip=value
    def show(self):
        self.visible=True
    def hide(self):
        self.visible=False
    def showMessage(self,*_):
        self.hints+=1


@pytest.fixture
def desktop(store,pid,tmp_path,life,qtbot):
    exe=tmp_path/"continuum-hook.exe"
    exe.write_bytes(b"fake")
    adapter=ProjectHooks(exe)
    auto=AutoInjectService(LinkStore(store),store.workspace,[adapter],Gate(tmp_path/"gate"))
    auto.alive=True
    root=tmp_path/"isolated"
    root.mkdir()
    work=next(iter(store.labels(pid,"category")))
    sid=store.commit(store.preview(pid,"","Codex","虚构资料",parse("用户：私有标记采用 BODY777。"),work))
    auto.connect(pid,store.workspace.branch(pid),adapter.profile.key,adapter.inspect(root,token()),
                 Scope({sid},{work},False,True),store.version(pid))
    w=Window(store,auto)
    qtbot.addWidget(w)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    d=Desktop(w,life,None,Tray)
    yield d
    d.quitting=True
    d.timer.stop()
    w.close()
    auto.close()


def test_tray_takeover_and_switch(desktop):
    d=desktop
    p,c=linked(d.life)
    d.start()
    assert d.tray.visible and not d.window.isVisible()
    d.switch()
    assert d.life.cycle and not d.window.automation.links.state()["enabled"]
    d.window.controls.toggle.click()
    d.tick()
    assert "暂停" in d.toggle.text()
    d.reveal()
    assert d.window.isVisible() and not d.life.cycle
    d.set_resident(True)
    d.window.close()
    assert d.tray.hints==1 and not d.window.isVisible()
    d.reveal()
    d.window.close()
    assert d.tray.hints==1
    d.tray.available=False
    d.tick()
    assert d.window.isVisible()


def test_tray_unavailable(desktop):
    d=desktop
    linked(d.life)
    d.tray.available=False
    d.start()
    assert d.window.isVisible() and not d.life.cycle


def test_disconnect_no_content_loss(desktop,pid,tmp_path):
    d=desktop
    linked(d.life)
    d.start()
    store=d.window.store
    assert not d.tools.disconnect()
    assert not d.window.automation.links.state()["enabled"] and not d.window.automation.connections
    assert not (tmp_path/"isolated"/".codex"/"hooks.json").exists()
    assert "BODY777" in next(store.messages(pid))["body"]
    assert d.tools.disconnect()==[]


def test_local_settings_and_diagnostics(desktop,tmp_path):
    app=QApplication.instance()
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    desktop.start()
    sheet=Settings(desktop)
    sheet.setAttribute(Qt.WA_DontShowOnScreen)
    sheet.show()
    app.processEvents()
    sheet.check()
    assert "通过" in sheet.result.text()
    if os.environ.get("M5_SHOTS"):
        sheet.grab().save(".build/m5-settings.png")
        sheet.tabs.setCurrentIndex(1)
        app.processEvents()
        sheet.grab().save(".build/m5-diagnostics.png")
        desktop.window.grab().save(".build/m5-home.png")
    sheet.close()
    path=tmp_path/"export.json"
    desktop.tools.export(path)
    text=path.read_text(encoding="utf8")
    assert "BODY777" not in text and "虚构资料" not in text and str(tmp_path) not in text
    assert json.loads(text)["message"]==1
    with pytest.raises(ValueError):
        desktop.tools.export(path)


def test_no_platform_dependency_in_lifecycle():
    src=Path("continuum_m1/lifecycle.py").read_text(encoding="utf8")
    imports=[n.module for n in ast.walk(ast.parse(src)) if isinstance(n,ast.ImportFrom)]
    assert set(imports)<={"dataclasses","typing","pathlib"}
    for file in Path("watch").glob("*.cs"):
        data=file.read_text(encoding="utf8")
        assert not any(term in data for term in ("archive.sqlite","System.Data","TerminateProcess","SetValue(","GetCommandLine"))
