"""后台设置和托盘入口。进程判断和档案写入由各自的服务负责。"""
from pathlib import Path
import time
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication,QCheckBox,QFileDialog,QLineEdit,QMenu,
    QMessageBox,QSystemTrayIcon,QTabWidget,QWidget)

from .widgets import label, button, row, box, Sheet, safe, BLUE, combo, fill
from .workbench import confirm
from .maintenance import Maintenance
from .windows_lifecycle import read_lines,write_lines


class Settings(Sheet):
    def __init__(self,desktop):
        super().__init__(desktop.window,"后台与本地设置",740,570)
        self.desktop=desktop
        self.life=desktop.life
        self.tools=desktop.tools
        self.tabs=QTabWidget()
        self.area.addWidget(self.tabs,1)
        background=QWidget()
        self.tabs.addTab(background,"后台与托盘")
        page=box(background,16,10)
        self.tray=QCheckBox("关闭主窗口时收进系统托盘")
        self.tray.setChecked(desktop.resident)
        self.tray.setEnabled(desktop.available())
        self.tray.clicked.connect(safe(self,self.set_resident))
        page.addWidget(self.tray)
        page.addWidget(label("托盘不可用时保留正常窗口。选择「退出 Continuum」才会停止本轮后台服务。",13,wrap=True))
        page.addWidget(label("随 Codex 启停",16,"#152947",True))
        self.status=label("",14,BLUE,True,True)
        page.addWidget(self.status)
        page.addWidget(label("单独开启后，在当前 Windows 账户登记轻量守护。每 2 秒核对桌面应用身份和安装路径。最后一个实例退出 45 秒后，仅自动关闭尚未手动接管的后台实例。不会同时开启采集或授权分享。",13,wrap=True))
        self.detected=label("",13,BLUE,True,True)
        self.redetect=button("重新检测",self.detect)
        page.addLayout(row((self.detected,1),self.redetect))
        self.include=QCheckBox("同时跟随独立 CLI")
        self.options=combo({})
        self.options.currentIndexChanged.connect(self.use_candidate)
        self.include.toggled.connect(self.use_candidate)
        self.advanced=QCheckBox("高级设置 · 程序位置")
        page.addLayout(row(self.include,(self.options,1),self.advanced))
        self.extra=QWidget()
        self.extra.hide()
        self.advanced.toggled.connect(self.extra.setVisible)
        self.cli=QLineEdit()
        self.cli.setReadOnly(True)
        self.cli.setPlaceholderText("默认只跟随桌面应用。CLI 需要单独选择程序")
        self.choose=button("选择 CLI",self.pick)
        self.clear=button("清除",self.cli.clear)
        box(self.extra).addLayout(row((self.cli,1),self.choose,self.clear))
        page.addWidget(self.extra)
        self.clear.clicked.connect(lambda:self.include.setChecked(False))
        self.toggle=button("",self.change,role="primary")
        self.repair=button("检查并修复",self.fix)
        page.addLayout(row(self.repair,None,self.toggle))
        self.note=label("",13,wrap=True)
        page.addWidget(self.note)
        page.addStretch()
        diagnostics=QWidget()
        self.tabs.addTab(diagnostics,"本地诊断与断开")
        page=box(diagnostics,16,12)
        self.stats=label("",14,wrap=True)
        page.addWidget(self.stats)
        page.addWidget(label("规则模式  ·  当前账户本机保护。诊断文件只含版本、计数和开关状态，无原文、路径或查询内容。",13,wrap=True))
        page.addLayout(row(button("检查资料库",self.check),button("导出诊断",self.export),None))
        self.result=label("",13,BLUE,True,True)
        page.addWidget(self.result)
        page.addStretch()
        page.addWidget(label("卸载前完全断开",15,"#152947",True))
        page.addWidget(label("关闭首句带入和采集，解除采集绑定及自动授权，移除本应用的项目钩子和登录项。保留档案。已发出的上下文无法收回。",13,wrap=True))
        page.addLayout(row(button("完全断开…",self.disconnect),None))
        self.area.addLayout(row(button("退出 Continuum",self.exit_app),None,button("完成",self.accept,role="primary")))
        self.detect()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(1000)
        self.finished.connect(lambda *_:self.timer.stop())

    def detect(self):
        client=self.life.client
        try:
            desktops=client.installed()
            choices=client.cli_candidates()
        except (OSError,ValueError,AttributeError):
            desktops,choices=[],[]
        message="桌面端已识别" if len(desktops)==1 else "桌面端待核对"
        self.detected.setText(message+"  ·  "+(f"发现 {len(choices)} 个 CLI 候选" if choices else "无需选择 CLI"))
        self.detected.setToolTip("\n".join(x.desktop for x in desktops))
        fill(self.options,{"":"仅桌面端",**{x:f"CLI {i} · "+Path(x).parent.name for i,x in enumerate(choices,1)}})
        for i,x in enumerate(choices,1):
            self.options.setItemData(i,x,Qt.ToolTipRole)
        self.refresh()

    def use_candidate(self,*_):
        if self.include.isChecked() and self.options.count()==2 and self.options.currentIndex()==0:
            self.options.setCurrentIndex(1)
        self.options.setEnabled(self.include.isChecked() and not self.enabled)
        self.cli.setText((self.options.currentData() or "") if self.include.isChecked() else "")
        if self.include.isChecked() and not self.cli.text():
            self.advanced.setChecked(True)

    def sync(self):
        self.status.setText(self.life.status())

    def refresh(self):
        self.sync()
        try:
            c=self.life.platform.config()
            enabled=bool(c or self.life.platform.owned())
            self.cli.setText(c.cli if c else "")
            self.note.setText("当前登记的应用包   "+c.package if c else "停止联动保留档案和当前窗口。更新后请重新核准发生变化的客户端。")
        except (OSError,ValueError):
            self.note.setText("无法读取原登记，请核对安装目录。")
            enabled=True
        self.enabled=enabled
        path=self.cli.text()
        self.include.blockSignals(True)
        self.include.setChecked(bool(path))
        self.include.blockSignals(False)
        self.include.setEnabled(not enabled)
        self.options.blockSignals(True)
        self.options.setCurrentIndex(max(0,self.options.findData(path)))
        self.options.setItemText(0,("已核准 CLI" if path else "仅桌面端"))
        self.options.blockSignals(False)
        self.options.setEnabled(False)
        self.toggle.setText("关闭联动" if enabled else "核准并开启…")
        self.toggle.setEnabled(enabled or self.desktop.available())
        self.repair.setEnabled(enabled)
        self.choose.setEnabled(not enabled)
        self.clear.setEnabled(not enabled)
        s=self.tools.summary()
        self.stats.setText(f"Continuum v0.2.0    ·    资料库版本 {s['schema']}    ·    "+("只读" if s["readonly"] else "本机存储")+
            f"\n\n项目 {s['project']}    来源 {s['session']}    消息 {s['message']}    记忆 {s.get('memory',0)}"+
            f"\n\n自动连接 {s.get('agent_link',0)}    采集缺口 {s['gaps']}    已返回 {s.get('returned',0)}    未确认 {s.get('unconfirmed',0)}")

    def pick(self):
        path,_=QFileDialog.getOpenFileName(self,"选择独立 CLI 程序","","Codex (codex.exe)")
        if path:
            self.include.setChecked(True)
            self.options.setCurrentIndex(0)
            self.options.setItemText(0,"手动指定 CLI")
            self.cli.setText(path)

    def set_resident(self):
        try:
            self.desktop.set_resident(self.tray.isChecked())
        finally:
            self.tray.setChecked(self.desktop.resident)

    def change(self):
        try:
            if self.enabled:
                self.life.disable()
            else:
                if self.include.isChecked() and not self.cli.text():
                    raise ValueError("请选择识别出的 CLI，或取消勾选以仅跟随桌面端。")
                client=self.life.client.approve(self.cli.text())
                question=("登记当前用户登录项并立即启动守护？\n\n桌面程序\n"+client.desktop+
                          ("\n\n同时跟随已选 CLI\n"+client.cli if client.cli else "")+
                          "\n\n登录项命令\n"+self.life.platform.command+
                          "\n\n仅管理启动和安全退出。首次带入可能早于后台就绪而跳过。")
                if confirm(self,"确认随 Codex 启停",question):
                    self.life.enable(client)
        finally:
            self.refresh()

    def fix(self):
        try:
            change=self.life.replacement()
            if change:
                old,client=change
                question=("原安装位置或应用身份有变化。是否停止原守护并重新登记？"
                          "\n\n原安装目录\n"+str(old.root)+"\n\n新登录项\n"+self.life.platform.command+
                          "\n\n桌面端\n"+client.desktop+("\n\nCLI\n"+client.cli if client.cli else "")+
                          "\n\n重新登记失败时保持停止，可手动开启。")
                if confirm(self,"重新核准联动",question):
                    self.life.replace(old,client)
            else:
                self.life.repair()
        finally:
            self.refresh()

    def check(self):
        self.result.setText("本地完整性检查通过。" if self.tools.integrity() else "资料库检查未通过，请保留原文件及升级副本。")

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,"导出诊断到新文件","Continuum-diagnostics.json","JSON (*.json)")
        if path:
            self.tools.export(path)
            self.result.setText("已保存不含原文的诊断文件。")

    def disconnect(self):
        if not confirm(self,"完全断开","断开所有项目的自动接入并停止守护？保留档案，已解绑来源的分享许可将撤销。"):
            return
        errors=self.tools.disconnect()
        if self.desktop.window.capture_ui:
            self.desktop.window.capture_ui.reset()
        self.refresh()
        self.result.setText("以下项目待核对，可修复后重试  " + "、".join(errors) if errors else "所有项目的自动接入已移除。档案已保留。")

    def exit_app(self):
        self.accept()
        QTimer.singleShot(0,self.desktop.exit)


class Desktop:
    def __init__(self,window,life,wake,tray_type=QSystemTrayIcon):
        self.window=window
        self.life=life
        self.wake=wake
        self.tools=Maintenance(window.store,window.automation,life)
        self.pref=life.platform.base/"resident.v1"
        try:
            values=read_lines(self.pref)
        except (ValueError,OSError):
            values=[]
        self.resident=values[:1]==["on"]
        self.hinted=values[1:]==["hinted"]
        self.quitting=False
        self.pending=False
        self.last_state=None
        self.tray=tray_type(window.windowIcon(),window)
        self.menu=QMenu(window)
        self.menu.addAction("打开 Continuum",self.reveal)
        self.toggle=self.menu.addAction("首句带入",safe(window,self.switch))
        self.recent=self.menu.addAction("最近带入",safe(window,self.activity))
        self.menu.addSeparator()
        self.menu.addAction("后台与本地设置",safe(window,self.settings))
        self.menu.addAction("退出 Continuum",self.exit)
        self.menu.aboutToShow.connect(self.sync)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.activate)
        self.window.desktop=self
        self.window.desktop_button.show()
        self.timer=QTimer(window)
        self.timer.timeout.connect(self.tick)
        self.timer.start(120)
        self.sync()

    def available(self):
        return self.tray.isSystemTrayAvailable()

    def start(self):
        if self.available():
            self.tray.show()
        if not self.life.cycle or not self.tray.isVisible():
            self.reveal()

    def set_resident(self,enabled):
        write_lines(self.pref,["on" if enabled else "off","hinted" if self.hinted else "new"])
        self.resident=enabled

    def activate(self,reason):
        if reason in (QSystemTrayIcon.Trigger,QSystemTrayIcon.DoubleClick):
            self.reveal()

    def reveal(self):
        try:
            self.life.takeover()
        except (ValueError,OSError):
            self.life.cycle=""
        visible=QApplication.activeModalWidget() or self.window
        visible.showNormal() if visible.isMinimized() else visible.show()
        visible.raise_()
        visible.activateWindow()

    def settings(self):
        if QApplication.activeModalWidget():
            self.reveal()
            return
        self.reveal()
        Settings(self).exec()

    def activity(self):
        if QApplication.activeModalWidget():
            self.reveal()
            return
        self.reveal()
        self.window.controls.activity()

    def sync(self):
        auto=self.window.automation
        state=auto.control("status") if auto else None
        self.last_state=state
        self.recent.setEnabled(bool(self.window.pid and self.window.controls))
        self.toggle.setEnabled(bool(state and state["connected"]))
        self.toggle.setText(("暂停首句上文" if state["enabled"] else "恢复首句上文")
                            if state and state["connected"] else "首句上文未连接")
        self.tray.setToolTip("Continuum  ·  "+self.toggle.text().replace("暂停首句上文","首句上文已开").replace("恢复首句上文","首句上文已暂停"))

    def switch(self):
        if self.last_state:
            try:
                self.window.automation.control("toggle",self.last_state["revision"])
            finally:
                self.sync()

    def busy(self):
        capture=self.window.capture_ui
        return bool(self.window.store.db.in_transaction or (capture and capture.job)
                    or QApplication.activeModalWidget() or self.menu.isVisible())

    def tick(self):
        try:
            if self.wake and self.wake.received():
                self.reveal()
            if self.available():
                if not self.tray.isVisible():
                    self.tray.show()
            elif not self.window.isVisible():
                self.reveal()
            auto=self.window.automation
            if auto and (not self.last_state or self.last_state["revision"]!=auto.links.state()["revision"]):
                self.sync()
            busy=self.busy()
            release=self.life.tick(busy)
            if not busy and (self.pending or release):
                self.finish(self.pending)
        except (ValueError,OSError):
            if not self.window.isVisible():
                self.reveal()

    def closing(self):
        if self.quitting:
            return True
        if self.resident and self.available() and self.tray.isVisible():
            self.window.hide()
            if not self.hinted:
                self.tray.showMessage("Continuum 已收进托盘","后台服务继续运行。可在托盘菜单选择退出。")
                self.hinted=True
                try:
                    self.set_resident(True)
                except OSError:
                    pass
            return False
        self.exit()
        return self.quitting

    def exit(self):
        if QApplication.activeModalWidget():
            self.reveal()
            return
        if self.busy():
            self.pending=True
            self.tray.showMessage("等待安全退出","当前操作完成后退出。")
            return
        self.finish(True)

    def finish(self,manual):
        try:
            self.life.leave(manual)
        except (ValueError,OSError):
            if not manual:
                return
        self.quitting=True
        self.timer.stop()
        self.tray.hide()
        QTimer.singleShot(0,QApplication.instance().quit)
