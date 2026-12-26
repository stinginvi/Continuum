"""接入状态、可点击性和采集反馈。所有来源均为临时合成数据。"""
from PySide6.QtCore import Qt
from continuum_m1.setup_ui import Wizard, History
from continuum_m1.capture_ui import CaptureSheet
from continuum_m1.capture import Capture
from continuum_m1.onboarding import Setup
from test_setup import gui, lab_setup, show, choose
from test_unassigned import loose
from test_m4 import turn, append, event, bodies


def wizard_for(w,app,home):
    wizard=Wizard(w.capture_ui)
    wizard.source=str(home)
    wizard.populate(app.scan(home)(),"")
    show(wizard,"reopen")
    return wizard


def click(qtbot,table,i):
    item=table.item(i,0)
    qtbot.mouseClick(table.viewport(),Qt.LeftButton,pos=table.visualItemRect(item).center())
    return item.checkState()


def test_restore_and_switch(gui,qtbot,store):
    w,app,root,home=gui
    loose(home)
    app.apply(choose(app,home))
    wiz=wizard_for(w,app,home)
    assert wiz.table.item(0,0).checkState()==Qt.Checked
    assert wiz.next.isEnabled()
    wiz.tabs.setCurrentIndex(1)
    i=next(i for i,c in enumerate(wiz.entries) if c.root is None)
    assert click(qtbot,wiz.table,i)==Qt.Checked
    wiz.table.cellWidget(i,3).setCurrentIndex(1)
    wiz.tabs.setCurrentIndex(0)
    assert wiz.table.item(0,0).checkState()==Qt.Checked
    wiz.tabs.setCurrentIndex(1)
    assert wiz.table.item(i,0).checkState()==Qt.Checked
    assert wiz.table.cellWidget(i,3).currentIndex()==1
    wiz.advance()
    wiz.advance()
    wiz.close()
    assert len(store.projects())==1
    links=app.capture.repo.bindings()
    wiz=wizard_for(w,app,home)
    assert wiz.single and wiz.quick_history.isVisible()
    assert wiz.table.item(i,0).checkState()==Qt.Checked
    assert click(qtbot,wiz.table,i)==Qt.Unchecked
    assert click(qtbot,wiz.table,i)==Qt.Checked
    assert click(qtbot,wiz.table,1-i)==Qt.Checked
    show(wiz,"restored")
    wiz.advance()
    wiz.advance()
    assert wiz.pages.currentIndex()==3 and app.capture.repo.bindings()==links
    wiz.close()


def test_reuse_does_not_reset_baseline(lab_setup,pid,store):
    app,root,first,home=lab_setup
    f=loose(home)
    selected=next(c.stream for c in app.scan(home)().sessions if c.root is None)
    app.apply(app.prepare_threads(home,[(selected,pid)]))
    app.capture.scan()
    append(f,turn(3))
    fresh=Capture(app.capture.repo,app.capture.adapter,lambda:300)
    setup=Setup(fresh,app.discovery)
    assert setup.saved(home)==({},{"free-01":pid})
    setup.apply(setup.prepare_threads(home,[(selected,pid)]))
    fresh.scan()
    assert len(bodies(store,pid))==2 and fresh.archived_count==1


def test_covered_session_can_backfill(gui,qtbot,store,monkeypatch):
    w,app,root,home=gui
    app.apply(choose(app,home))
    wiz=wizard_for(w,app,home)
    wiz.tabs.setCurrentIndex(1)
    assert click(qtbot,wiz.table,0)==Qt.Checked
    chosen=[]
    monkeypatch.setattr(History,"exec",lambda h:chosen.append(h.list.item(0).checkState()))
    qtbot.mouseClick(wiz.quick_history,Qt.LeftButton)
    assert chosen==[Qt.Checked]
    assert not app.capture.thread_links(home)
    wiz.close()


def test_status_across_projects_and_gaps(gui,qtbot):
    w,app,root,home=gui
    app.apply(choose(app,home))
    s=app.capture
    owner=w.capture_ui
    assert not w.pid
    s.scan()
    assert "等待新轮次" in owner.summary()
    assert s.checked_count==1 and not s.archived_count
    file=home/"sessions"/"a.jsonl"
    append(file,turn(2))
    s.scan()
    assert "增量采集已完成" in owner.summary()
    assert s.archived_count==1
    sheet=CaptureSheet(owner)
    assert "累计入库 1 轮" in sheet.totals.text()
    show(sheet,"synced")
    sheet.close()
    append(file,event(125,"turn_started",turn_id="slow"))
    s.scan()
    assert "等待" in owner.summary() and "完成" not in owner.summary()
    file.rename(file.with_suffix(".missing"))
    s.scan()
    assert "缺口" in owner.summary()
    s.pause()
    assert "暂停" in owner.summary()


def test_history_reports_results(gui,qtbot,monkeypatch):
    w,app,root,home=gui
    f=loose(home)
    streams=app.scan(home)().sessions
    app.apply(app.prepare_threads(home,[(c.stream,"") for c in streams]))
    monkeypatch.setattr("continuum_m1.setup_ui.confirm",lambda *a:True)
    owner=w.capture_ui
    h=History(owner)
    show(h,"history-rows")
    for i in range(h.list.count()):
        item=h.list.item(i)
        qtbot.mouseClick(h.list.viewport(),Qt.LeftButton,pos=h.list.visualItemRect(item).center())
        assert item.checkState()==Qt.Checked
    qtbot.mouseClick(h.apply,Qt.LeftButton)
    qtbot.waitUntil(lambda:not owner.importing)
    assert h.progress.value()==2
    assert "核对成功 2 / 2" in h.info.text() and "净新增 2 轮" in h.info.text()
    show(h,"imported")
    h.save()
    assert "净新增 0 轮" in h.info.text()
    f.rename(f.with_suffix(".missing"))
    h.save()
    assert "部分未完成" in owner.history_result and "1 / 2" in owner.history_result
    h.close()
    app.capture.scan()
    assert "未完成" in owner.summary()
