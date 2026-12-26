"""采集控制、活动监视与带回结果。这里不解析来源格式，也不直接操作数据库。"""
from datetime import datetime
from pathlib import Path
import time

from PySide6.QtCore import QDateTime, QFileSystemWatcher, QTimer, Qt
from PySide6.QtWidgets import (QCheckBox, QDateTimeEdit, QFileDialog, QLineEdit, QListWidget,
    QListWidgetItem, QProgressBar, QPlainTextEdit, QTabWidget, QWidget, QTableWidget, QTableWidgetItem, QHeaderView)
from .widgets import Sheet, label, button, combo, fill, row, box, BLUE, safe
from .workbench import confirm
from .returns import save_return, deliveries


def moment(t):
    return datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S") if t else "—"


def summary(delta):
    return "   ".join(f"{k} {v}" for k,v in delta.items())


class ReturnSheet(Sheet):
    def __init__(self,window):
        super().__init__(window,"带回新结果",710,540)
        self.window=window
        self.pid=window.pid
        store=window.store
        self.saved=None
        history=deliveries(store,self.pid,window.work.branch(self.pid))
        options={"":"独立来源或按交接原文精确匹配"}
        for n,r in enumerate(history):
            options[r[0]]=("最近  ·  " if n==0 else "")+r[3]+"  /  "+r[2]+"  /  "+r[0][:6]
        self.delivery=combo(options)
        self.category=combo(store.labels(self.pid,"category"))
        self.area.addWidget(label("关联交接与新增来源的分类",13,bold=True))
        self.area.addLayout(row((self.delivery,2),(self.category,1)))
        self.area.addWidget(label("粘贴回复，未标注的内容按助手处理。只有本人明确说过的话才标「用户：」。旧交接引用会先核对，建议保持未决。",13,wrap=True))
        self.text=QPlainTextEdit()
        self.text.setPlaceholderText("助手：建议继续优化界面。\n用户：每包上限改为 9 条。")
        self.area.addWidget(self.text,1)
        self.result=label("",14,BLUE,wrap=True)
        self.area.addWidget(self.result)
        self.save_btn=button("保存并查看变化",self.save,role="primary")
        self.area.addLayout(row(button("关闭",self.reject),None,self.save_btn))

    def save(self):
        self.saved,delta=save_return(self.window.store,self.pid,self.text.toPlainText(),
                                     self.category.currentData(),self.delivery.currentData())
        self.result.setText(summary(delta))
        self.save_btn.setEnabled(False)
        self.text.setReadOnly(True)
        self.category.setEnabled(False)
        self.delivery.setEnabled(False)


class CaptureSheet(Sheet):
    def __init__(self,owner):
        super().__init__(owner.window,"本地采集",805,605)
        self.owner=owner
        self.service=owner.service
        self.projects=owner.window.store.projects
        c=self.service.config
        self.state=label("",13,BLUE,True,True)
        self.area.addWidget(self.state)
        tabs=QTabWidget()
        self.area.addWidget(tabs,1)
        def page(title):
            w=QWidget()
            tabs.addTab(w,title)
            return box(w,15,10)
        setup=page("范围与开关")
        setup.addLayout(row((label("选择项目即可接入。已有项目保留原来的归属和采集进度。",14,wrap=True),1),
                            button("发现项目和会话",self.discover,role="primary")))
        self.scope=label("",14,BLUE,True,True)
        setup.addWidget(self.scope)
        self.warning=label("",13,"#965411",wrap=True)
        setup.addWidget(self.warning)
        self.overview=QWidget()
        overview=box(self.overview,0,7)
        self.totals=label("",15,"#172946",True,True)
        self.detail=label("",13,wrap=True)
        self.last_import=label("",13,BLUE,True,True)
        overview.addWidget(self.totals)
        overview.addWidget(self.detail)
        overview.addWidget(self.last_import)
        self.history_btn=button("选择历史会话补录",self.history)
        overview.addLayout(row((label("接入时可勾选「同时采集历史对话」。遗漏的记录也可以在这里补录。",13,wrap=True),1),self.history_btn))
        setup.addWidget(self.overview)
        self.advanced=QCheckBox("高级设置 · 手动指定会话库和允许目录")
        setup.addWidget(self.advanced)
        manual=QWidget()
        setup.addWidget(manual,1)
        self.advanced.toggled.connect(manual.setVisible)
        self.advanced.toggled.connect(self.overview.setHidden)
        manual.hide()
        outer=setup
        setup=box(manual,0,5)
        setup.addWidget(label("来源目录    ·    "+self.service.adapter.profile.title,14,bold=True))
        self.home=QLineEdit(c["home"] or self.service.adapter.default_home())
        self.home.setCursorPosition(0)
        self.home.setToolTip(self.home.text())
        self.browse=button("选择来源",self.choose_home)
        setup.addLayout(row((self.home,1),self.browse))
        setup.addWidget(label("允许归档的开发目录    ·    每行一个，单独接入的会话另计",14,bold=True))
        self.roots=QPlainTextEdit()
        self.roots.setPlainText("\n".join(c["roots"]))
        self.roots.setPlaceholderText("添加存放项目的目录，或只允许一个仓库")
        setup.addWidget(self.roots,1)
        self.add=button("添加允许目录",self.choose_root)
        self.auto=QCheckBox("自动绑定可识别的 Git 仓库，归入「工作」")
        self.auto.setChecked(c["auto"])
        setup.addLayout(row(self.auto,None,self.add))
        self.roots.setMaximumHeight(85)
        setup=outer
        setup.addStretch()
        setup.addWidget(label("只归档用户发言和最终答复。暂停期间不补采，退出期间按有效授权续读。修改目录前请暂停。",13,wrap=True))
        self.toggle=button("",self.switch,role="primary")
        setup.addLayout(row(None,self.toggle))
        bindings=page("项目绑定")
        self.list=QListWidget()
        bindings.addWidget(self.list,1)
        self.target=combo({})
        bindings.addLayout(row(label("归入"),(self.target,1),button("选择目录绑定",self.bind_path)))
        bindings.addLayout(row(button("重新定位",self.repair),button("解除绑定",self.unbind),None,button("忽略此目录",lambda:self.resolve(True)),
                               button("确认归属",lambda:self.resolve(False),role="primary")))
        bindings.addWidget(label("同名或身份冲突的目录需确认。解绑会撤销这个来源的分享许可，保留本地档案，并禁止自动重绑。",13,wrap=True))
        activity=page("轮次与补录")
        self.table=QTableWidget(0,5)
        self.table.setHorizontalHeaderLabels(["来源","已发现","已归档","已整理","结果"])
        self.table.horizontalHeader().setSectionResizeMode(4,QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for n in range(4):
            self.table.setColumnWidth(n,113 if n else 100)
        activity.addWidget(self.table,1)
        self.info=label("",13,wrap=True)
        activity.addWidget(self.info)
        activity.addLayout(row(button("选择历史会话",self.history,role="primary"),None))
        self.from_time=QDateTimeEdit(QDateTime.currentDateTime().addDays(-1))
        self.to_time=QDateTimeEdit(QDateTime.currentDateTime())
        for w in (self.from_time,self.to_time):
            w.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            w.setCalendarPopup(True)
        advanced_history=QCheckBox("高级设置 · 手动选择记录文件")
        activity.addWidget(advanced_history)
        files=QWidget()
        files.hide()
        advanced_history.toggled.connect(files.setVisible)
        activity.addWidget(files)
        activity=box(files)
        activity.addLayout(row(label("起始"),(self.from_time,1),label("截至"),(self.to_time,1),
                               button("选择线程补录",self.backfill)))
        activity.addWidget(label("只补录选定 JSONL 中在此时间段开始的完整轮次。已删除内容保持阻断。",13,wrap=True))
        self.area.addLayout(row(button("立即核对",self.check_now),None,button("关闭",self.accept,role="primary")))
        owner.sheet=self
        self.finished.connect(lambda *_:setattr(owner,"sheet",None))
        self.refresh()

    def check_now(self):
        self.owner.request()
        self.state.setText(self.owner.summary())

    def discover(self):
        self.accept()
        self.owner.discover()

    def repair(self):
        from .discovery import invalid_bindings
        old=self.current()
        if old not in invalid_bindings(self.service):
            raise ValueError("请先选择位置失效的绑定。")
        self.accept()
        self.owner.discover(old)

    def history(self):
        from .setup_ui import History
        History(self.owner).exec()

    def choose_home(self):
        value=QFileDialog.getExistingDirectory(self,"选择来源主目录")
        if value:
            self.home.setText(value)

    def choose_root(self):
        value=QFileDialog.getExistingDirectory(self,"允许归档此目录中的项目")
        if value:
            self.roots.appendPlainText(value)

    def switch(self):
        if self.service.config["enabled"]:
            self.service.pause()
        elif not self.advanced.isChecked() and not self.service.has_range():
            self.discover()
            return
        elif not self.advanced.isChecked():
            c=self.service.config
            self.service.enable(c["home"],c["roots"],c["auto"],auto_roots=c.get("auto_roots"))
        else:
            roots=[s.strip() for s in self.roots.toPlainText().splitlines() if s.strip()]
            self.service.enable(self.home.text().strip(),roots,self.auto.isChecked())
        self.owner.reset()
        self.refresh()

    def bind_path(self):
        value=QFileDialog.getExistingDirectory(self,"绑定允许范围中的项目目录")
        if value:
            self.service.choose(value,self.target.currentData())
            self.owner.request()
            self.refresh()

    def current(self):
        item=self.list.currentItem()
        if not item:
            raise ValueError("请先选择一项绑定。")
        return self.service.bindings[item.data(Qt.UserRole)]

    def resolve(self,ignore):
        b=self.current()
        if b["state"]=="bound":
            raise ValueError("请先解除当前绑定。")
        if b.get("thread"):
            raise ValueError("请在快速接入中重新选择该会话。")
        self.service.choose(b["root"],self.target.currentData(),ignore)
        self.owner.request()
        self.refresh()

    def unbind(self):
        b=self.current()
        if b["state"]=="bound" and confirm(self,"解除绑定","停止读取此来源并撤销对应来源的分享许可？档案将保留。"):
            self.service.unbind(b["id"])
            self.owner.reset()
            self.refresh()

    def backfill(self):
        c=self.service.config
        if not c["enabled"]:
            raise ValueError("请先启用采集。")
        path,_=QFileDialog.getOpenFileName(self,"选择要补录的线程",c["home"],"JSONL (*.jsonl)")
        if path and confirm(self,"补录历史","只补录选定线程和指定时间段，沿用当前绑定，不扩大分享范围。"):
            self.service.backfill(path,self.from_time.dateTime().toSecsSinceEpoch(),self.to_time.dateTime().toSecsSinceEpoch()+1)
            self.owner.reset()
            self.refresh()

    def refresh(self):
        s=self.service
        enabled=s.config["enabled"]
        self.state.setText(self.owner.summary())
        self.history_btn.setEnabled(enabled)
        self.totals.setText(f"最近一次核对  ·  {moment(s.checked_at)}     已检查 {s.checked_count} 个会话     累计入库 {s.archived_count} 轮"
                            if s.checked_at else "尚未完成本次范围核对")
        notes=[]
        if s.errors:
            notes.append(f"跳过 {s.errors} 条无法识别的来源记录。")
        if s.problem or any(s.issues()):
            notes.append("请在「轮次与补录」或「项目绑定」核对待处理项。")
        elif enabled and s.checked_at:
            notes.append("已入库轮次可在对应项目查看。后台会继续监听新对话。" if s.archived_count else
                         "还没有新轮次入库。发送新消息并等待回复结束，或在下方补录历史。")
        self.detail.setText(" ".join(notes))
        self.last_import.setText(self.owner.history_result)
        self.last_import.setVisible(bool(self.owner.history_result))
        self.toggle.setText("暂停采集" if enabled else ("恢复采集" if s.has_range() else "选择项目或会话"))
        from .discovery import invalid_bindings
        lost=invalid_bindings(s)
        titles_now=self.projects()
        active=[titles_now.get(b["project"],"") for b in s.bindings.values()
                if b["state"]=="bound" and b["home"]==s.config["home"] and b not in lost]
        self.scope.setText("已绑定  ·  "+"、".join(dict.fromkeys(active))[:120] if active else "尚未绑定可用项目")
        self.warning.setText("位置已变动，请在「项目绑定」中选中失效项，点击「重新定位」。" if lost else "")
        self.warning.setVisible(bool(lost))
        for w in (self.auto,self.home,self.roots,self.add,self.browse):
            w.setEnabled(not enabled)
        names=self.projects()
        fill(self.target,{"":"新建项目",**names},self.target.currentData())
        current=self.list.currentItem()
        keep=current.data(Qt.UserRole) if current else None
        self.list.clear()
        titles={"bound":"已绑定","ignored":"已忽略","pending":"待确认"}
        for k,b in s.bindings.items():
            if b["state"] not in titles:
                continue
            state="位置失效" if b in lost else titles[b["state"]]
            source="单个会话 · "+b["thread"][-8:] if b.get("thread") else Path(b["root"]).name
            item=QListWidgetItem(state+"   "+names.get(b["project"],"")+"    "+source)
            item.setToolTip(b.get("thread") or b["root"])
            item.setData(Qt.UserRole,k)
            self.list.addItem(item)
            if keep==k:
                self.list.setCurrentItem(item)
        self.table.setRowCount(0)
        skipped=unknown=0
        for k,(_,d) in s.cursors.items():
            n=self.table.rowCount()
            self.table.insertRow(n)
            skipped+=d.get("dropped",0)
            unknown+=d.get("unknown",0)
            result=d.get("gap") or {"cancelled":"已取消","restricted":"已隔离","rollback":"已回退"}.get(d.get("state")) or summary(d.get("delta",{})) or "等待新轮次"
            for col,t in enumerate([k.hex()[:8],*(moment(d.get(i)) for i in ("discovered","archived","organized")),result]):
                cell=QTableWidgetItem(t)
                cell.setToolTip(d["stream"]["path"]+"\n"+result)
                self.table.setItem(n,col,cell)
        self.info.setText(f"时间为对应轮次结束时间   ·   已略过 {skipped} 项   ·   未知记录 {unknown}   ·   无法识别的文件或目录 {s.errors}")


class CaptureControls:
    def __init__(self,window,service,area):
        self.window,self.service=window,service
        self.sheet=self.job=None
        self.last=None
        self.importing=False
        self.history_result=""
        self.label=label("",13,BLUE,wrap=True)
        self.returns=button("带回结果",self.bring)
        self.setup=None
        self.wizard=button("快速接入",self.discover,"plus","primary")
        self.wizard.hide()
        self.progress=QProgressBar()
        self.progress.setFixedWidth(90)
        self.progress.setToolTip("正在核对本地会话")
        self.progress.setRange(0,0)
        self.progress.setFixedHeight(6)
        self.delay=QTimer(self.progress)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.progress.show)
        self.progress.hide()
        area.addLayout(row((self.label,1),self.progress,self.returns,button("采集设置",self.settings),self.wizard))
        self.watcher=QFileSystemWatcher(window)
        self.watcher.fileChanged.connect(self.changed)
        self.watcher.directoryChanged.connect(self.request)
        self.timer=QTimer(window)
        self.timer.timeout.connect(self.tick)
        self.timer.start(80)
        self.reset()

    def summary(self):
        s=self.service
        if not s.config["enabled"]:
            return "采集已暂停" if s.config["paused"] else "本地采集未开启"
        if self.importing:
            return "正在补录历史会话…"
        if self.job or s.scanning or s.due:
            return "正在核对已接入的会话…"
        pending,gaps,waiting=s.issues()
        if s.problem:
            return "核对未完成 · "+s.problem
        if pending or gaps:
            return f"需处理 · {pending} 个目录待确认 · {gaps} 个采集缺口"
        if waiting:
            return f"等待 {waiting} 个会话的当前轮次结束"
        if not s.checked_at:
            return "等待首次核对"
        if not s.has_range():
            return "尚未选择采集范围"
        if not s.checked_count:
            return "本次已核对 · 暂无可采集的新会话"
        if not s.archived_count:
            return "本次已核对 · 等待新轮次入库"
        return f"增量采集已完成 · 已核对 {s.checked_count} 个会话 · 继续监听中"

    def discover(self,retire=None):
        if not self.setup:
            raise ValueError("请从完整程序打开快速接入。")
        from .setup_ui import Wizard
        wizard=Wizard(self,retire)
        wizard.exec()
        wizard.deleteLater()

    def settings(self):
        CaptureSheet(self).exec()

    def bring(self):
        sheet=ReturnSheet(self.window)
        sheet.exec()
        if sheet.saved:
            self.window.refresh_filters(sheet.saved)

    def changed(self,*_):
        self.next=0

    def request(self,*_):
        self.service.due=True

    def reset(self):
        self.job=None
        self.delay.stop()
        self.progress.hide()
        self.next=0
        self.request()
        self.update()

    def update(self):
        self.label.setText(self.summary())
        self.label.setToolTip("状态覆盖所有已接入的范围。增量核对完成不代表已补录全部历史。")
        self.returns.setEnabled(bool(self.window.pid))
        paths=set(self.watcher.directories()+self.watcher.files())
        expected=self.service.watch if self.service.config["enabled"] else set()
        if paths-expected:
            self.watcher.removePaths(list(paths-expected))
        if expected-paths:
            self.watcher.addPaths(list(expected-paths))
        if self.sheet:
            self.sheet.refresh()

    def tick(self):
        s=self.service
        self.returns.setEnabled(bool(self.window.pid))
        if not s.config["enabled"] or self.importing:
            return
        if self.job is None:
            if not s.due and time.monotonic()<self.next:
                return
            self.job=s.cycle(full=s.due)
            self.delay.start(250)
            if s.due:
                self.label.setText(self.summary())
                if self.sheet:
                    self.sheet.state.setText(self.summary())
        start=time.monotonic()
        try:
            while time.monotonic()-start<.022:
                next(self.job)
        except StopIteration:
            pass
        except Exception:
            s.problem="核对中断，请检查来源与存储后重试。"
        else:
            if self.sheet:
                self.sheet.state.setText(self.summary())
            return
        self.job=None
        self.delay.stop()
        self.progress.hide()
        self.next=time.monotonic()+2
        self.update()
        w=self.window
        if self.last!=(s.progress,len(s.bindings),s.epoch):
            self.last=(s.progress,len(s.bindings),s.epoch)
            names=w.store.projects()
            if not w.pid:
                names={"":"请选择已归档项目",**names}
            fill(w.projects,names,w.pid or "")
            if w.pid:
                w.refresh_filters(w.sessions.currentData(),w.topics.currentData())
