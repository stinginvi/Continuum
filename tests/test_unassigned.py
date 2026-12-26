"""快速接入回归。只用临时会话、模拟时间和隔离档案。"""
from pathlib import Path
import pytest
from PySide6.QtCore import Qt, QPoint
from continuum_m1.discovery import available_bindings, invalid_bindings, history
from continuum_m1.setup_ui import Wizard, History
from continuum_m1.capture_ui import CaptureSheet
from continuum_m1.link_store import LinkStore
from test_m4 import append, head, line, turn, bodies
from test_setup import lab_setup, gui, show, choose


def loose(home):
    file=home/"sessions"/"loose.jsonl"
    file.write_bytes(line(80,"session_meta",id="free-01")+turn(8,t=90))
    (home/"session_index.jsonl").write_text('bad\n{"id":"free-01","thread_name":"行程计划"}\n',encoding="utf8")
    return file


def test_unassigned_catalog(lab_setup):
    app,root,first,home=lab_setup
    loose(home)
    Path.home().mkdir()
    archive=home/"archived_sessions"
    archive.mkdir()
    (archive/"old.jsonl").write_bytes(head(Path.home(),"home"))
    (first.parent/"gone.jsonl").write_bytes(head(root/"gone","gone"))
    (first.parent/"bad.jsonl").write_bytes(b"bad\n")
    (first.parent/"agent.jsonl").write_bytes(line(80,"session_meta",id="agent",source="subagent"))
    cat=app.scan(home)()
    assert len(cat.items)==1 and cat.skipped==2
    assert {x.stream.thread for x in cat.sessions if not x.root}=={"home","gone","free-01"}
    assert next(x for x in cat.sessions if x.stream.thread=="free-01").title=="行程计划"


def test_click_next(gui,qtbot):
    w,app,root,home=gui
    wizard=Wizard(w.capture_ui)
    wizard.source=str(home)
    wizard.populate(app.scan(home)(),"")
    show(wizard,"empty-selection")
    assert not wizard.next.isEnabled() and not wizard.future.isEnabled()
    assert "勾选" in wizard.next.text()
    wizard.advance()
    assert wizard.pages.currentIndex()==1
    table=wizard.table
    rect=table.visualItemRect(table.item(0,0))
    for point,ready in ((rect.center(),True),(QPoint(10,rect.center().y()),False),(rect.center(),True)):
        qtbot.mouseClick(table.viewport(),Qt.LeftButton,pos=point)
        assert wizard.next.isEnabled()==ready and wizard.future.isEnabled()==ready
    qtbot.mouseClick(wizard.next,Qt.LeftButton)
    assert wizard.pages.currentIndex()==2 and wizard.plan.choices
    wizard.reject()


def test_click_single_and_history(gui,qtbot,store,monkeypatch):
    w,app,root,home=gui
    file=loose(home)
    wizard=Wizard(w.capture_ui)
    wizard.source=str(home)
    wizard.populate(app.scan(home)(),"")
    show(wizard,"tabs")
    qtbot.mouseClick(wizard.tabs,Qt.LeftButton,pos=wizard.tabs.tabRect(1).center())
    wizard.no_folder.setChecked(True)
    assert sum(not wizard.table.isRowHidden(i) for i in range(wizard.table.rowCount()))==1
    wizard.find.setText("行程")
    table=wizard.table
    visible=[i for i in range(table.rowCount()) if not table.isRowHidden(i)]
    assert len(visible)==1
    qtbot.mouseClick(table.viewport(),Qt.LeftButton,pos=table.visualItemRect(table.item(visible[0],0)).center())
    show(wizard,"single")
    qtbot.mouseClick(wizard.next,Qt.LeftButton)
    assert wizard.plan.threads and not wizard.inject.isVisible() and not wizard.follow.isVisible()
    qtbot.mouseClick(wizard.next,Qt.LeftButton)
    assert wizard.pages.currentIndex()==3
    pid=wizard.open_target.currentData()
    assert pid and not bodies(store,pid)
    s=app.capture
    assert not s.config["roots"] and not app.auto.connections
    assert not available_bindings(s) and not invalid_bindings(s)
    assert not LinkStore(store).binding_at(pid,".")
    dialog=History(w.capture_ui,pid,wizard.plan.threads)
    assert dialog.list.count()==1 and dialog.list.item(0).checkState()==Qt.Checked
    monkeypatch.setattr("continuum_m1.setup_ui.confirm",lambda *args:True)
    dialog.save()
    dialog.save()
    assert len(bodies(store,pid))==2
    dialog.close()
    sheet=CaptureSheet(w.capture_ui)
    assert "单个会话" in sheet.list.item(0).text()
    sheet.switch()
    assert not s.config["enabled"]
    sheet.switch()
    assert s.config["enabled"]
    sheet.close()
    wizard.close()


def test_only_checked_thread(lab_setup,pid,store):
    app,root,first,home=lab_setup
    directory=Path.home()
    directory.mkdir()
    other=first.parent/"other.jsonl"
    first.write_bytes(head(directory,"one")+turn(1,t=95))
    other.write_bytes(head(directory,"two"))
    cat=app.scan(home)()
    assert not cat.items
    selected=next(x.stream for x in cat.sessions if x.stream.thread=="one")
    app.apply(app.prepare_threads(home,[(selected,pid)]))
    s=app.capture
    append(other,turn(2))
    append(first,turn(3))
    s.scan()
    assert len(bodies(store,pid))==2 and len(history(s))==1
    s.check(pid)
    with pytest.raises(ValueError):
        s.backfill(other,0,120)
    assert not store.one("SELECT count(*) FROM permission")[0]
    folder=home/"archived_sessions"
    folder.mkdir()
    moved=first.rename(folder/first.name)
    append(moved,turn(4))
    s.scan()
    assert len(bodies(store,pid))==4
    s.unbind(next(iter(s.bindings)))
    append(moved,turn(5))
    s.scan()
    assert not history(s) and len(bodies(store,pid))==4


@pytest.mark.parametrize("change",["duplicate","modified"])
def test_recheck_identity(lab_setup,pid,store,change):
    app,root,first,home=lab_setup
    file=loose(home)
    selected=next(x.stream for x in app.scan(home)().sessions if not x.root)
    plan=app.prepare_threads(home,[(selected,pid)])
    if change=="duplicate":
        first.write_bytes(file.read_bytes())
    else:
        file.write_bytes(head(root,"free-01"))
    with pytest.raises(ValueError):
        app.apply(plan)
    assert not app.capture.config["enabled"] and not app.capture.bindings


def test_keep_project_and_explicit_session(lab_setup,pid,store):
    app,root,first,home=lab_setup
    file=loose(home)
    app.apply(choose(app,home,pid))
    append(first,turn(9))
    selected=next(x.stream for x in app.scan(home)().sessions if not x.root)
    app.apply(app.prepare_threads(home,[(selected,pid)]))
    append(file,turn(10,cwd=root))
    s=app.capture
    s.scan()
    assert len(bodies(store,pid))==4
    assert app.targets(home)=={root:pid}
    assert len(history(s))==2 and set(available_bindings(s))=={root}
    assert not s.problem
