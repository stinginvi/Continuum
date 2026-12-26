"""只用临时档案验证一次确认的历史采集。"""
import pytest
from PySide6.QtCore import Qt, QPoint
from test_setup import gui, lab_setup, show, choose
from test_capture_feedback import wizard_for
from test_unassigned import loose
from test_m4 import head, turn, bodies, append


def choose_history(wiz,qtbot,count):
    wiz.advance()
    assert wiz.plan and not wiz.plan.history
    assert not wiz.include_history.isChecked()
    assert f"{count} 个会话" in wiz.include_history.text()
    qtbot.mouseClick(wiz.include_history,Qt.LeftButton,pos=QPoint(10,12))
    assert len(wiz.plan.history)==count
    show(wiz,"include-history")
    qtbot.mouseClick(wiz.next,Qt.LeftButton)
    assert wiz.pages.currentIndex()==3 and wiz.owner.importing
    assert not wiz.next.isEnabled()
    qtbot.waitUntil(lambda:not wiz.owner.importing,timeout=8000)
    assert wiz.next.isEnabled()


def test_project_history_only_checked_directories(gui,qtbot,store,monkeypatch):
    w,app,root,home=gui
    monkeypatch.setattr("continuum_m1.setup_ui.confirm",lambda *args:pytest.fail("再次要求确认"))
    loose(home)
    other=root.parent/"另一个目录"
    other.mkdir()
    (home/"sessions"/"other.jsonl").write_bytes(head(other,"another")+turn(20,t=91))
    archive=home/"archived_sessions"
    archive.mkdir()
    (archive/"old.jsonl").write_bytes(head(root,"old")+turn(21,t=92))
    pid=store.create_project("共用档案")
    app.apply(choose(app,home,pid))
    wiz=wizard_for(w,app,home)
    for i,c in enumerate(wiz.entries):
        wiz.table.item(i,0).setCheckState(Qt.Checked if c.root==root else Qt.Unchecked)
    choose_history(wiz,qtbot,2)
    assert len(bodies(store,pid))==4 and "净新增 2 轮" in wiz.import_info.text()
    assert wiz.import_bar.value()==2
    show(wiz,"setup-imported")
    wiz.close()
    append(home/"sessions"/"a.jsonl",turn(22,t=109))
    app.capture.scan()
    assert len(bodies(store,pid))==6
    assert not app.auto.connections


def test_single_history_selected_only_and_repeat(gui,qtbot,store):
    w,app,root,home=gui
    loose(home)
    for expected in (1,0):
        wiz=wizard_for(w,app,home)
        wiz.tabs.setCurrentIndex(1)
        for i,c in enumerate(wiz.entries):
            wiz.table.item(i,0).setCheckState(Qt.Checked if not c.root else Qt.Unchecked)
        choose_history(wiz,qtbot,1)
        assert f"净新增 {expected} 轮" in wiz.import_info.text()
        assert len(store.projects())==1
        assert len(bodies(store,wiz.open_target.currentData()))==2
        assert not app.capture.config["roots"]
        wiz.close()


def test_back_resets_history_and_no_read_on_cancel(gui,store):
    w,app,root,home=gui
    wiz=wizard_for(w,app,home)
    wiz.table.item(0,0).setCheckState(Qt.Checked)
    wiz.advance()
    wiz.include_history.setChecked(True)
    assert wiz.plan.history
    wiz.back()
    wiz.advance()
    assert not wiz.plan.history
    wiz.reject()
    assert not store.projects() and not app.capture.config["enabled"]


def test_history_identity_changed_after_review(gui,qtbot,store):
    w,app,root,home=gui
    wiz=wizard_for(w,app,home)
    wiz.table.item(0,0).setCheckState(Qt.Checked)
    wiz.advance()
    wiz.include_history.setChecked(True)
    (home/"sessions"/"a.jsonl").write_bytes(head(root,"substitute")+turn(33,t=90))
    wiz.advance()
    qtbot.waitUntil(lambda:not wiz.owner.importing)
    assert "部分未完成" in wiz.import_info.text()
    assert not bodies(store,wiz.open_target.currentData())
    wiz.close()


def test_bulk_discovery_and_late_replacement(lab_setup,pid,store,monkeypatch):
    app,root,file,home=lab_setup
    for i in range(12):
        (file.parent/f"{i}.jsonl").write_bytes(head(root,f"case{i}")+turn(70+i,t=90))
    app.apply(choose(app,home,pid))
    s=app.capture
    calls=[]
    discover=s.adapter.discover
    def track(home):
        calls.append(home)
        return discover(home)
    monkeypatch.setattr(s.adapter,"discover",track)
    index=s.history_index()
    for path,src in index.items():
        if path!=file:
            list(s.backfill_steps(path,0,100,expected=src,project=pid,index=index))
    assert len(calls)==1 and len(bodies(store,pid))==24
    file.write_bytes(head(root,"replaced")+turn(130,t=91))
    with pytest.raises(ValueError):
        list(s.backfill_steps(file,0,100,expected=index[file],project=pid,index=index))
    assert len(bodies(store,pid))==24


def test_stop_on_result_page_keeps_subscription(gui,store):
    w,app,root,home=gui
    wiz=wizard_for(w,app,home)
    wiz.table.item(0,0).setCheckState(Qt.Checked)
    wiz.advance()
    wiz.include_history.setChecked(True)
    wiz.advance()
    wiz.stop_btn.click()
    assert not wiz.owner.importing and wiz.next.isEnabled()
    assert "已停止" in wiz.import_info.text() and app.capture.config["enabled"]
    assert not bodies(store,wiz.open_target.currentData())
    wiz.close()
