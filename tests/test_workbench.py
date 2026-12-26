"""使用隐藏 Qt 控件和临时库进行 M2 桌面联测。"""
from pathlib import Path
import os

from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QApplication,QFileDialog,QMessageBox
from continuum_m1.window import Window
from continuum_m1.widgets import Sheet,STYLE
from continuum_m1.workbench import Handoff,Memories,EditDecision
from continuum_m1.parser import parse
from continuum_m1.archive import Scope


def capture(dialog,name):
    QApplication.processEvents()
    if os.environ.get("CONTINUUM_UI_SHOTS"):
        assert dialog.grab().save(str(Path(".build")/(name+".png")))


def test_workbench(store,pid,qtbot,tmp_path,monkeypatch):
    app = QApplication.instance()
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    init = Sheet.__init__
    def hidden(self,*args,**kwargs):
        init(self,*args,**kwargs)
        self.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(Sheet,"__init__",hidden)
    monkeypatch.setattr(QMessageBox,"warning",lambda *args:pytest_error(args[-1]))
    raw = "## M07 用户\r\n第一轮 🌙。\r\n主线采用 SQLite。\r\n## M08 助手\r\n建议使用云同步。\r\n## M09 用户\r\n已完成导入预览。必须保留本地证据。"
    work = next(iter(store.labels(pid,"category")))
    sid = store.commit(store.preview(pid,"","Codex","架构讨论",parse(raw),work))
    recipient = store.add(pid,"recipient","内部开发助手")
    store.authorize(pid,recipient,"copy",Scope({sid},{work},True,True),store.version(pid))
    window = Window(store)
    window.setAttribute(Qt.WA_DontShowOnScreen)
    qtbot.addWidget(window)
    window.show()
    capture(window,"m2-archive")

    def jump():
        modal = app.activeModalWidget()
        assert isinstance(modal,Memories)
        modal.search.setText("SQLite")
        assert modal.item
        modal.go.click()
    QTimer.singleShot(20,jump)
    window.open_sheet(Memories)
    assert window.body.textCursor().selectedText()=="主线采用 SQLite"
    m = Memories(window)
    m.show()
    capture(m,"m2-memory")
    m.close()
    handoff=Handoff(window)
    handoff.show()
    handoff.task.setPlainText("继续完善主线、核对导入进度")
    handoff.generate()
    assert handoff.copy.isEnabled() and "SQLite" in handoff.body.toPlainText()
    assert "云同步" not in handoff.body.toPlainText()
    capture(handoff,"m2-handoff")
    handoff.task.setPlainText("主线")
    assert handoff.preview is None and not handoff.export.isEnabled()
    handoff.generate()
    path = tmp_path/"交接.txt"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *args:(str(path),""))
    shown=handoff.body.toPlainText()
    handoff.export.click()
    assert path.read_text(encoding="utf-8")==shown
    handoff.close()
    edit = EditDecision(window,window,selection=window.selected_text())
    edit.key.setText("主线")
    edit.value.setText("新版数据库")
    edit.save()
    assert window.work.local(pid)[-1].claim.value=="新版数据库"


def pytest_error(text):
    raise AssertionError(text)
