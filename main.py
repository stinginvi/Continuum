"""Continuum v0.2 Windows 正式入口。"""
from pathlib import Path
import os
import sys
import tempfile

if not getattr(sys, "frozen", False):
    import site
    runtime = Path(__file__).resolve().parent / ".build" / "runtime"
    if runtime.is_dir():
        site.addsitedir(str(runtime))
    import pywin32_bootstrap  # 外部依赖目录通过 PYTHONPATH 引入时也要加载配套 DLL。

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from continuum_m1.archive import Archive
from continuum_m1.window import Window
from continuum_m1.widgets import STYLE


def acquire(folder):
    folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / "app.lock"))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(0) else None


def run(folder, smoke, life=None, wake=None, follow=()):
    lock = acquire(folder)
    if not lock:
        if not smoke and not follow and wake and wake.existing:
            wake.send()
            return 0
        if not smoke and not follow:
            QMessageBox.information(None, "Continuum", "工作区未能锁定。请检查已运行的旧版本或目录权限。")
        return 2
    path = folder / "archive.sqlite"
    try:
        if life and not life.join(follow):
            return 8
        store = Archive(path)
        runtime=desktop=None
        try:
            if not smoke and not store.readonly:
                from continuum_m1.capture import Capture
                from continuum_m1.capture_store import CaptureStore
                from continuum_m1.agents.rollout import Rollout
                source = Rollout()
                Capture(CaptureStore(store,source.profile),source)
            if not smoke and not store.readonly and getattr(sys,"frozen",False):
                from continuum_m1.runtime import Runtime
                runtime=Runtime(store)
            window = Window(store,runtime.service if runtime else None)
            if runtime:
                poll=QTimer(window)
                poll.timeout.connect(runtime.poll)
                poll.start(12)
            if life:
                from continuum_m1.desktop_ui import Desktop
                desktop=Desktop(window,life,wake)
                if window.capture_ui:
                    from continuum_m1.agents.codex_discovery import CodexDiscovery
                    from continuum_m1.onboarding import install
                    install(window,CodexDiscovery(source))
                QApplication.instance().setQuitOnLastWindowClosed(False)
                desktop.start()
            else:
                window.show()
            if not smoke:
                return QApplication.instance().exec()
            from continuum_m1.desktop_ui import Desktop,Settings
            from continuum_m1.windows_lifecycle import WindowsLifecycle
            from continuum_m1.lifecycle import Lifecycle
            from continuum_m1.agents.codex_process import CodexProcess
            isolated=WindowsLifecycle(folder/"lifecycle")
            if getattr(sys,'frozen',False):
                isolated.ensure_bundle()
            if isolated.config() or not Lifecycle(isolated,CodexProcess()).join(()):
                return 9
            QApplication.processEvents()
            if store.projects() or not window.empty.isVisible() or acquire(folder):
                return 3
            from continuum_m1.parser import parse
            from continuum_m1.archive import Scope
            pid = store.create_project("离线自检")
            work = next(iter(store.labels(pid,"category")))
            sid = store.commit(store.preview(pid,"","Codex","合成资料",parse("用户：主线采用 SQLite"),work))
            target = store.add(pid,"recipient","本机测试")
            store.authorize(pid,target,"copy",Scope({sid},{work},False,True),store.version(pid))
            window.close()
        finally:
            if desktop:
                desktop.timer.stop()
                desktop.tray.hide()
            if runtime:
                runtime.close()
            store.close()
        store = Archive(path)
        try:
            if list(store.projects().values()) != ["离线自检"]:
                return 4
            preview = store.workspace.generate(pid,target,"继续主线")
            if preview.blocked or "SQLite" not in preview.body:
                return 5
            from continuum_m1.outputs import save_new
            target_file = folder/"self-check.txt"
            store.workspace.release(preview,"file",save_new(target_file))
            if target_file.read_text(encoding="utf-8")!=preview.body:
                return 6
            from continuum_m1.acceptance import smoke_capture
            return 0 if smoke_capture(store,pid,folder,with_ui=True) else 7
        finally:
            store.close()
    finally:
        lock.unlock()


def main():
    if sys.argv[1:]==["--lab"] and getattr(sys,"frozen",False):
        from continuum_m1.acceptance import lab
        return lab()
    smoke = sys.argv[1:] == ["--smoke-test"]
    if smoke:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setApplicationName("Continuum")
    try:
        if smoke:
            with tempfile.TemporaryDirectory(prefix="continuum-check-") as temp:
                return run(Path(temp), True)
        from continuum_m1.windows_lifecycle import WindowsLifecycle,Wake
        from continuum_m1.agents.codex_process import CodexProcess
        from continuum_m1.lifecycle import Lifecycle
        root=Path(os.environ["LOCALAPPDATA"]) / "Continuum"
        life=Lifecycle(WindowsLifecycle(root/"lifecycle"),CodexProcess())
        wake=Wake()
        try:
            return run(root/"data",False,life,wake,sys.argv[1:])
        finally:
            wake.close()
    except Exception as exc:
        if not smoke and not sys.argv[1:]:
            detail = str(exc) if isinstance(exc, ValueError) else "请检查当前 Windows 账户的加密服务、存储位置及运行环境。"
            QMessageBox.critical(None, "无法打开本地档案", detail + "\n不会改用明文或覆盖现有资料。")
        if sys.stderr:
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())
