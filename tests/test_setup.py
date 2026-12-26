"""仅使用临时目录中的虚构项目和模拟客户端。"""
from pathlib import Path
from dataclasses import replace
import os

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from continuum_m1.agents.codex_discovery import CodexDiscovery,cli_candidates
from continuum_m1.agents.rollout import Rollout
from continuum_m1.agents.codex import ProjectHooks
from continuum_m1.automatic import AutoInjectService
from continuum_m1.link_store import LinkStore
from continuum_m1.gate import Gate
from continuum_m1.discovery import catalog,available_bindings,invalid_bindings,history
from continuum_m1.onboarding import Setup
from continuum_m1.setup_ui import Wizard,History
from continuum_m1.window import Window
from continuum_m1.connection_ui import Connection
from continuum_m1.capture_ui import CaptureSheet
from continuum_m1.widgets import STYLE
from test_m4 import head,turn,make,append,bodies


@pytest.fixture
def lab_setup(store,tmp_path,monkeypatch):
    home=tmp_path/"虚构会话"
    sessions=home/"sessions"
    sessions.mkdir(parents=True)
    root=tmp_path/"文档"/"星桥"
    root.mkdir(parents=True)
    first=sessions/"a.jsonl"
    first.write_bytes(head(root,"first-01")+turn(0,t=90))
    monkeypatch.setenv("CODEX_HOME",str(home))
    monkeypatch.setattr(Path,"home",classmethod(lambda cls:tmp_path/"user"))
    s=make(store,lambda:100)
    adapter=CodexDiscovery(s.adapter)
    return Setup(s,adapter),root,first,home


def choose(app,home,pid=None,**kwargs):
    return app.prepare(home,[(c.location,pid) for c in app.scan(home)().items],**kwargs)


def test_discovery_no_side_effects(lab_setup,store,monkeypatch):
    app,root,first,home=lab_setup
    assert app.sources()==(str(home),)
    monkeypatch.setattr(Rollout,"open",lambda *a:pytest.fail("discovery read body"))
    plan=choose(app,home)
    assert plan.choices[0][0].root==root
    assert not plan.hooks and not plan.follow
    assert not app.capture.config["enabled"] and not store.projects()
    assert not (root/".codex").exists()


def test_group_git_and_skip_duplicate(lab_setup):
    app,root,first,home=lab_setup
    (root/".git").mkdir()
    child=root/"app"
    child.mkdir()
    (first.parent/"b.jsonl").write_bytes(head(child,"second"))
    assert len(app.scan(home)().items[0].sessions)==2
    (first.parent/"c.jsonl").write_bytes(head(child,"second"))
    (first.parent/"d.jsonl").write_bytes(b"bad\n")
    cat=app.scan(home)()
    assert len(cat.items)==1 and len(cat.items[0].sessions)==1 and cat.skipped==3


def test_two_same_names_are_not_merged(lab_setup,store):
    app,root,first,home=lab_setup
    other=root.parent.parent/"另一项目"/root.name
    other.mkdir(parents=True)
    (first.parent/"b.jsonl").write_bytes(head(other,"second"))
    app.apply(choose(app,home))
    assert len(set(store.projects().values()))==2
    assert set(available_bindings(app.capture))=={root,other}
    assert not store.one("SELECT count(*) FROM permission")[0]


def test_preserve_cursor_and_ignore_history(lab_setup,pid,store):
    app,root,first,home=lab_setup
    app.apply(choose(app,home,pid))
    s=app.capture
    s.scan()
    assert not bodies(store,pid)
    append(first,turn(2))
    other=root.parent/"青屿"
    other.mkdir()
    second=first.parent/"b.jsonl"
    second.write_bytes(head(other,"second")+turn(3,t=105))
    app.apply(choose(app,home,pid))
    s.scan()
    assert "KEY2" in str(bodies(store,pid)) and "KEY3" not in str(bodies(store,pid))
    assert not s.config["auto"]
    nested=root/"child"
    (nested/".git").mkdir(parents=True)
    (first.parent/"nested.jsonl").write_bytes(head(nested,"third")+turn(5))
    s.scan()
    assert len(store.projects())==1 and len(history(s))==2


def test_revalidate_and_rollback(lab_setup,store):
    app,root,first,home=lab_setup
    plan=choose(app,home)
    (root/".git").mkdir()
    with pytest.raises(ValueError):
        app.apply(plan)
    assert not store.projects() and not app.capture.config["enabled"]
    plan=choose(app,home)
    with pytest.raises(ValueError):
        app.apply(replace(plan,choices=((plan.choices[0][0],"unknown"),)))
    assert not app.capture.repo.bindings()
    app.apply(plan)
    with pytest.raises(ValueError):
        app.apply(plan)
    root.rename(root.with_name("已移动"))
    assert invalid_bindings(app.capture) and not available_bindings(app.capture)


def test_history_identity(lab_setup,pid,store):
    app,root,first,home=lab_setup
    app.apply(choose(app,home,pid))
    s=app.capture
    src=history(s)[0][2]
    first.write_bytes(head(root,"different")+turn(3,t=90))
    with pytest.raises(ValueError):
        s.backfill(first,0,100,expected=src)
    assert not bodies(store,pid)


def test_cli_no_execution(tmp_path):
    file=tmp_path/"codex.exe"
    file.write_bytes(b"not executable")
    assert cli_candidates([str(tmp_path),str(tmp_path),"."],"")== (str(file),)


@pytest.fixture
def gui(qtbot,lab_setup,tmp_path,store):
    app,root,first,home=lab_setup
    exe=tmp_path/"continuum-hook.exe"
    exe.write_bytes(b"fixture")
    auto=AutoInjectService(LinkStore(store),store.workspace,[ProjectHooks(exe)],Gate(tmp_path/"gate"))
    auto.alive=True
    app.auto=auto
    QApplication.instance().setStyle("Fusion")
    QApplication.instance().setStyleSheet(STYLE)
    w=Window(store,auto)
    w.capture_ui.setup=app
    w.capture_ui.timer.stop()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    qtbot.addWidget(w)
    yield w,app,root,home
    auto.close()
    w.close()


def show(w,name):
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    QApplication.processEvents()
    if os.environ.get("UX_SHOTS"):
        assert w.grab().save(".build/ux-"+name+".png")


def test_wizard_local_and_reuse(gui,qtbot,store,monkeypatch):
    w,app,root,home=gui
    wizard=Wizard(w.capture_ui)
    show(wizard,"start")
    wizard.advance()
    qtbot.waitUntil(lambda:wizard.pages.currentIndex()==1,timeout=5000)
    wizard.table.item(0,0).setCheckState(Qt.Checked)
    show(wizard,"projects")
    wizard.advance()
    assert not wizard.inject.isChecked() and wizard.plan
    show(wizard,"review")
    wizard.advance()
    assert wizard.pages.currentIndex()==3
    assert not app.auto.connections and not (root/".codex").exists()
    pid=next(iter(store.projects()))
    assert not w.pid
    wizard.open_project()
    assert w.pid==pid
    sheet=Connection(w)
    assert Path(sheet.directory.text())==root and not sheet.bound.isChecked()
    sheet.reject()
    c=CaptureSheet(w.capture_ui)
    show(c,"capture")
    c.close()
    h=History(w.capture_ui)
    show(h,"history")
    assert h.list.count()==1
    h.list.item(0).setCheckState(Qt.Checked)
    monkeypatch.setattr("continuum_m1.setup_ui.confirm",lambda *a:True)
    h.save()
    h.save()
    assert len(bodies(store,pid))==2
    h.close()


def test_explicit_injection_only(gui,store):
    w,app,root,home=gui
    plan=choose(app,home,inject=True)
    assert not (root/".codex").exists()
    app.apply(plan)
    assert (root/".codex"/"hooks.json").is_file()
    cid=next(iter(app.auto.connections))
    b=app.auto.connections[cid]
    scope=store.scope(b["project"],b["recipient"],"auto")
    assert scope.binding and not scope.sessions and len(scope.categories)==1
    assert not choose(app,home,b["project"],inject=True).hooks
    app.auto.disconnect(cid)


def test_no_write_on_cancel(gui,store):
    w,app,root,home=gui
    wizard=Wizard(w.capture_ui)
    wizard.source=str(home)
    wizard.populate(app.scan(home)(),"")
    wizard.table.item(0,0).setCheckState(Qt.Checked)
    wizard.advance()
    wizard.inject.setChecked(True)
    assert wizard.plan.hooks
    wizard.reject()
    assert not store.projects() and not (root/".codex").exists()


def test_relocate_scoped(lab_setup,store,pid):
    app,root,first,home=lab_setup
    app.apply(choose(app,home,pid))
    s=app.capture
    append(first,turn(2))
    s.scan()
    new=root.with_name("迁移后的项目")
    root.rename(new)
    stale=invalid_bindings(s)[0]
    newfile=first.parent/"after.jsonl"
    newfile.write_bytes(head(new,"new")+turn(3,t=95))
    plan=choose(app,home,pid,retire=stale)
    app.apply(plan)
    assert available_bindings(s)[new]["project"]==pid
    assert s.bindings[stale["id"]]["state"]=="ignored"
    append(newfile,turn(4))
    s.scan()
    assert len(bodies(store,pid))==4
    assert not store.one("SELECT count(*) FROM permission")[0]


def test_preview_changed_home(lab_setup,store,pid):
    app,root,first,home=lab_setup
    app.apply(choose(app,home,pid))
    other=home.with_name("第二个会话库")
    (other/"sessions").mkdir(parents=True)
    with pytest.raises(ValueError):
        app.prepare(other,[(next(iter(app.scan(home)().items)).location,pid)])
    assert app.capture.config["home"]==str(home)


def test_project_discovery_adapter_contract(lab_setup,store):
    from continuum_m1.contracts import Agent
    app,root,first,home=lab_setup

    class Other:
        profile=Agent("other","试验平台",frozenset({"capture"}))
        def homes(self,previous=""):
            return (str(home),)
        def streams(self,source):
            return app.discovery.streams(source)

    assert catalog(Other(),home).items[0].root==root
    assert not store.projects()


def test_unselected_non_git_child_not_captured(lab_setup,store,pid):
    app,root,first,home=lab_setup
    child=root/"私人项目"
    child.mkdir()
    other=first.parent/"private.jsonl"
    other.write_bytes(head(child,"new-child"))
    loc=next(x.location for x in app.scan(home)().items if x.root==root)
    app.apply(app.prepare(home,[(loc,pid)]))
    append(other,turn(7))
    app.capture.scan()
    assert not bodies(store,pid)
    assert len(history(app.capture))==1
    assert len(app.scan(home)().items)==2


def test_reapprove_after_upgrade(tmp_path):
    from test_m5 import Platform,Clients,CLIENT
    from continuum_m1.lifecycle import Lifecycle
    from continuum_m1.windows_lifecycle import RUN
    p=Platform(tmp_path)
    app=Lifecycle(p,Clients())
    app.enable(CLIENT)
    old=p.config()
    p.root=tmp_path/"upgrade"
    p.program=p.root/"continuum-watch.exe"
    p.command=f'"{p.program}" --watch'
    assert app.replacement()==(old,CLIENT)
    ours=p.startup.values[RUN]
    p.startup.values[RUN]=("other",ours[1])
    with pytest.raises(ValueError):
        app.replace(old,CLIENT)
    assert p.config()==old and p.startup.values[RUN][0]=="other"
    p.startup.values[RUN]=ours
    app.replace(old,CLIENT)
    assert p.owned() and p.config().root==p.root and p.starts==2


def test_start_and_timer_ownership(gui,qtbot,store):
    from continuum_m1.onboarding import install
    w,app,root,home=gui
    install(w,app.discovery)
    show(w,"welcome")
    assert w.quick_start.isVisible() and not w.capture_ui.wizard.isVisible()
    assert w.capture_ui.delay.parent() is w.capture_ui.progress
    w.capture_ui.delay.start(1)
    w.capture_ui.reset()
    qtbot.wait(10)
    assert not w.capture_ui.progress.isVisible()


def test_partial_setup_no_implicit_external_change(gui,store):
    w,app,root,home=gui
    plan=choose(app,home,inject=True)
    config=root/".codex"/"hooks.json"
    config.parent.mkdir()
    config.write_text('{"hooks":{}}')
    result=app.apply(plan)
    assert "未完成" in result[-1]
    assert config.read_text()=='{"hooks":{}}' and not app.auto.connections
    assert app.capture.config["enabled"] and len(store.projects())==1


def test_cli_and_desktop_detection(gui,qtbot,tmp_path,monkeypatch):
    from test_m5 import Platform,Clients,CLIENT,Tray
    from continuum_m1.desktop_ui import Desktop,Settings
    from continuum_m1.lifecycle import Lifecycle
    from continuum_m1.onboarding import install
    w,app,root,home=gui
    cli=tmp_path/"codex.exe"
    cli.write_bytes(b"mock cli")
    class Client(Clients):
        def installed(self):
            return [CLIENT]
        def cli_candidates(self):
            return (str(cli),)
    life=Lifecycle(Platform(tmp_path),Client())
    d=Desktop(w,life,None,Tray)
    install(w,app.discovery)
    d.start()
    try:
        settings=Settings(d)
        show(settings,"desktop")
        assert not settings.cli.isVisible() and not settings.include.isChecked()
        settings.include.setChecked(True)
        assert settings.cli.text()==str(cli)
        settings.include.setChecked(False)
        assert not settings.cli.text()
        settings.close()
        wizard=Wizard(w.capture_ui)
        show(wizard,"clients")
        assert wizard.follow.isEnabled() and not wizard.follow.isChecked()
        wizard.source=str(home)
        wizard.populate(app.scan(home)(),"")
        wizard.table.item(0,0).setCheckState(Qt.Checked)
        wizard.advance()
        wizard.follow.setChecked(True)
        assert not life.platform.startup.values
        wizard.advance()
        assert life.platform.starts==1 and not app.auto.connections
        wizard.close()
        life.disable()
    finally:
        d.timer.stop()
        d.quitting=True


def test_relocate_via_wizard(gui,store):
    w,app,root,home=gui
    app.apply(choose(app,home))
    pid=next(iter(store.projects()))
    new=root.with_name("新星桥")
    root.rename(new)
    (home/"sessions"/"moved.jsonl").write_bytes(head(new,"moved"))
    stale=invalid_bindings(app.capture)[0]
    wiz=Wizard(w.capture_ui,stale)
    wiz.source=str(home)
    wiz.populate(app.scan(home)(),"")
    wiz.table.item(0,0).setCheckState(Qt.Checked)
    wiz.advance()
    assert wiz.plan and wiz.plan.retire==stale and not wiz.plan.hooks
    wiz.advance()
    assert available_bindings(app.capture)[new]["project"]==pid
    wiz.close()
