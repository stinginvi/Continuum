from pathlib import Path
import os
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from continuum_m1.dialogs import ImportSheet, Review, Annotation, Permissions
from continuum_m1.window import Window
from continuum_m1.widgets import STYLE
from main import acquire
import pytest


@pytest.fixture(autouse=True)
def no_screen(monkeypatch):
    from continuum_m1.widgets import Sheet
    init = Sheet.__init__
    def hidden(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(Sheet, "__init__", hidden)


def show(qtbot, store):
    app = QApplication.instance()
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    win = Window(store)
    win.setAttribute(Qt.WA_DontShowOnScreen)
    qtbot.addWidget(win)
    win.show()
    app.processEvents()
    return win


def shot(w, name):
    if os.environ.get("CONTINUUM_UI_SHOTS"):
        path = Path(".build") / (name + ".png")
        QApplication.processEvents()
        assert w.grab().save(str(path))


def test_startup_and_lock(qtbot, store, tmp_path):
    w = show(qtbot, store)
    assert w.empty.isVisible() and not w.import_btn.isEnabled()
    assert not w.permissions.isEnabled()
    shot(w, "empty")
    first = acquire(tmp_path)
    assert first and not acquire(tmp_path)
    first.unlock()
    assert acquire(tmp_path)


def test_import_cancel_reject(qtbot, store, pid):
    w = show(qtbot, store)
    sheet = ImportSheet(w, store, pid)
    sheet.title.setText("虚构来源")
    sheet.body.setPlainText("待核实资料")
    def reject_preview():
        current = QApplication.activeModalWidget()
        assert isinstance(current, Review)
        current.table.cellWidget(0, 1).setCurrentIndex(0)
        assert current.plan.entries[0].role == "user"
        current.reject()
    QTimer.singleShot(5, reject_preview)
    sheet.review()
    sheet.reject()
    assert not store.sessions(pid)


def test_import_locate_authorize(qtbot, store, pid, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    topic = store.add(pid, "topic", "采集设置")
    rid = store.add(pid, "recipient", "内部编程助手")
    w = show(qtbot, store)
    sheet = ImportSheet(w, store, pid)
    sheet.title.setText("需求评审 · 第一轮")
    raw = "## M07 用户\r\n保持本地存储 🌙\r\n支持手动导入，自动采集另行授权。\r\n## M08 助手\r\n已记录这项约束。\r\n## M09 用户\r\n下一步核对采集范围。"
    sheet.body.setPlainText(raw)
    sheet.original = raw
    def save():
        modal = QApplication.activeModalWidget()
        assert isinstance(modal, Review)
        shot(modal, "review")
        modal.apply.click()
    QTimer.singleShot(15, save)
    sheet.review()
    assert sheet.saved and sheet.count == 3
    w.refresh_filters(sheet.saved)
    assert w.active["ref"] == "M07"
    assert "\r\n" in w.active["body"]
    assert w.body.find("支持手动导入")
    def annotate():
        modal = QApplication.activeModalWidget()
        assert isinstance(modal, Annotation)
        modal.topics.item(0).setCheckState(Qt.Checked)
        modal.local.setChecked(True)
        modal.apply.click()
    QTimer.singleShot(10, annotate)
    w.annotate()
    assert w.body.textCursor().selectedText() == "支持手动导入"
    assert len(w.spans) == 3 and w.spans[1]["topic"] == {topic}
    assert w.spans[1]["mode"] == "local"
    shot(w, "archive")
    w.topics.setCurrentIndex(1)
    assert len(w.visible) == 1
    w.search.setText("M09")
    w.filter()
    assert w.active is None
    w.reset()
    assert len(w.visible) == 3
    perm = Permissions(w, store, pid)
    perm.show()
    perm.sources.item(0).setCheckState(Qt.Checked)
    perm.categories.item(0).setCheckState(Qt.Checked)
    perm.enabled.setChecked(True)
    shot(perm, "scope")
    perm.save()
    assert len(store.eligible(pid, rid, "copy")) == 4
    assert not store.eligible(pid, rid, "auto")
    second = store.create_project("另一个项目")
    w.refresh_projects(second)
    assert not w.sources and w.active is None and not w.body.toPlainText()
    assert w.empty.isVisible()


def test_switch_with_records(qtbot, store, pid):
    from continuum_m1.parser import parse
    other = store.create_project("其他独立项目")
    for project in (pid, other):
        store.commit(store.preview(project, "", "Codex", "同名来源", parse("用户：" + project), ""))
    w = show(qtbot, store)
    for idx in (1, 0, 1, 0):
        w.hist.setChecked(True)
        w.projects.setCurrentIndex(idx)
        assert w.body.toPlainText() == (other if idx else pid)
        assert w.active["session"] in w.sources
        assert not w.hist.isChecked()
