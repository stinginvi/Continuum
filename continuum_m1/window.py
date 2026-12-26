from PySide6.QtCore import Qt, QTimer, QSize, QSignalBlocker
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QMainWindow, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QCheckBox, QSplitter, QWidget)
from .workbench import Memories, Handoff, EditDecision, erase, confirm
from .widgets import Sheet
from .dialogs import Annotation, ImportSheet, Permissions
from .parser import NAMES, normalize
from .widgets import (label, row, box, panel, button, combo, ask, fill, safe, icon, BLUE)

INK = "#152947"
MODES = {"local": "仅本地", "summary": "按许可", "isolated": "已隔离"}


def qt_offset(raw, index):
    return len(normalize(raw[:index]).encode("utf-16-le")) // 2


def cp_offset(raw, position):
    """Qt 采用 UTF-16 单元且合并 CRLF，持久化偏移使用原始码点。"""
    i, units = 0, 0
    while i < len(raw) and units < position:
        units += 2 if ord(raw[i]) > 65535 else 1
        i += 2 if raw.startswith("\r\n", i) else 1
    if units != position:
        raise ValueError("选择落在字符中间，请重新框选。")
    return i


class Window(QMainWindow):
    def __init__(self, store, automation=None):
        super().__init__()
        self.store, self.pid, self.active = store, None, None
        self.automation = automation
        self.controls = None
        self.capture_ui = None
        self.work = store.workspace
        self.setWindowTitle("Continuum  ·  本地档案")
        self.setWindowIcon(icon("brand", size=36))
        self.resize(1220, 790)
        self.setMinimumSize(960, 640)
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = box(root, gap=0, horizontal=True)
        rail = panel("rail")
        rail.setFixedWidth(220)
        root_layout.addWidget(rail)
        nav = box(rail, 16, 7)
        logo = label("")
        logo.setPixmap(icon("brand", size=36).pixmap(36, 36))
        nav.addLayout(row(logo, label("Continuum", 21, INK, True), None))
        nav.addSpacing(10)
        nav.addLayout(row(label("当前项目", 13, bold=True), None, button("新建", self.create_project, "plus")))
        self.projects = combo({})
        self.projects.currentIndexChanged.connect(safe(self, self.switch))
        nav.addWidget(self.projects)
        self.branches = combo({})
        self.branches.currentIndexChanged.connect(safe(self,self.switch_branch))
        nav.addWidget(self.branches)
        nav.addSpacing(6)
        home = button("  来源与历史", self.reset, "history", "nav")
        home.setCheckable(True)
        home.setChecked(True)
        nav.addWidget(home)
        self.memories = button("  项目记忆", lambda: self.open_sheet(Memories), "branch", "nav")
        nav.addWidget(self.memories)
        self.permissions = button("  接收方与范围", self.scope, "share", "nav")
        nav.addWidget(self.permissions)
        nav.addSpacing(6)
        nav.addWidget(label("档案筛选", 13, bold=True))
        self.sessions, self.topics = combo({}), combo({})
        for w in (self.sessions, self.topics):
            nav.addWidget(w)
            w.currentIndexChanged.connect(safe(self, self.reload))
        self.hist = QCheckBox("显示历史修订")
        self.hist.toggled.connect(safe(self, self.reload))
        nav.addWidget(self.hist)
        self.new_topic = button("  新建话题", lambda: self.create_label("topic"), "branch", "nav")
        self.new_category = button("  新建分类", lambda: self.create_label("category"), "plus", "nav")
        nav.addWidget(self.new_topic)
        nav.addWidget(self.new_category)
        self.restore_btn = button("  导入阻断记录", self.restore, "shield", "nav")
        nav.addWidget(self.restore_btn)
        nav.addStretch()
        self.desktop=None
        self.desktop_button=button("  后台与本地设置",lambda:self.desktop.settings(),"clock","nav")
        self.desktop_button.hide()
        nav.addWidget(self.desktop_button)
        nav.addWidget(label("只读模式" if store.readonly else "本机保护已开启", 13, "#177653", True))
        nav.addWidget(label("v0.2.0    ·    本机档案", 12))
        content = box(pad=24, gap=15)
        root_layout.addLayout(content, 1)
        self.title = label("来源与历史", 24, INK, True)
        self.import_btn = button("  导入对话", self.import_data, "upload", "primary")
        self.handoff = button("  手动交接",lambda: self.open_sheet(Handoff),"share","primary")
        self.import_btn.setObjectName("")
        self.import_btn.setIcon(icon("upload",BLUE))
        content.addLayout(row(self.title, None, self.import_btn,self.handoff))
        self.connection_area=box()
        content.addLayout(self.connection_area)
        self.status = label("")
        content.addWidget(self.status)
        if store.readonly:
            content.addWidget(label("升级未完成，旧档案只读。请先核对迁移副本，再使用原版本。", 14, "#95480c", wrap=True))
        self.empty = panel()
        center = box(self.empty, 40, 16)
        center.addStretch()
        emblem = label("")
        emblem.setPixmap(icon("brand", size=72).pixmap(72, 72))
        self.welcome = label("", 24, INK, True)
        self.guide = label("", 15, wrap=True)
        self.guide.setFixedWidth(435)
        self.guide.setAlignment(Qt.AlignCenter)
        self.guide.setMinimumHeight(44)
        self.start = button("新建项目", self.first_action, "plus", "primary")
        for w in (emblem, self.welcome, self.guide, self.start):
            center.addWidget(w, 0, Qt.AlignHCenter)
        center.addStretch()
        self.quick_start=button("发现项目和会话",lambda:self.capture_ui.discover(),"plus","primary")
        self.quick_start.hide()
        center.insertWidget(4,self.quick_start,0,Qt.AlignHCenter)
        content.addWidget(self.empty, 1)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(14)
        content.addWidget(self.split, 1)
        left, right = panel(), panel()
        self.split.addWidget(left)
        self.split.addWidget(right)
        self.split.setSizes([335, 595])
        listing = box(left, 14)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索原文、来源号或会话")
        self.search.setClearButtonEnabled(True)
        self.timer = QTimer(self, singleShot=True, interval=180)
        self.timer.timeout.connect(safe(self, self.filter))
        self.search.textChanged.connect(lambda: self.timer.start())
        listing.addWidget(self.search)
        self.count = label("", 13)
        listing.addWidget(self.count)
        self.items = QListWidget()
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.ElideRight)
        self.items.currentRowChanged.connect(self.select)
        self.items.setStyleSheet("QListWidget {border:0;padding:0}")
        listing.addWidget(self.items, 1)
        detail = box(right, 18)
        self.heading = label("", 18, INK, True, True)
        self.meta = label("", 12, wrap=True)
        detail.addWidget(self.heading)
        detail.addWidget(self.meta)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setPlaceholderText("选择左侧记录查看本地原文")
        detail.addWidget(self.body, 2)
        self.annotate_btn = button("标注选区", self.annotate, "edit")
        self.actions_btn = button("更多操作",self.more)
        self.body.selectionChanged.connect(self.selection)
        detail.addLayout(row(label("原文片段", 14, INK, True), None, self.annotate_btn,self.actions_btn))
        self.parts = QListWidget()
        self.parts.setMaximumHeight(146)
        self.parts.currentRowChanged.connect(self.locate)
        self.parts.itemClicked.connect(lambda _: self.locate(self.parts.currentRow()))
        detail.addWidget(self.parts, 1)
        detail.addWidget(label("点片段定位原文，或直接选择文字调整分类和话题。", 12, wrap=True))
        self.records = []
        self.refresh_projects()
        if getattr(self.work,"freshness",None):
            from .capture_ui import CaptureControls
            self.capture_ui=CaptureControls(self,self.work.freshness,self.connection_area)
        if automation:
            from .connection_ui import Controls
            self.controls=Controls(self,automation,self.connection_area)

    def closeEvent(self,event):
        if self.desktop and not self.desktop.closing():
            event.ignore()
            return
        self.timer.stop()
        if self.capture_ui:
            self.capture_ui.timer.stop()
        if self.controls:
            self.controls.timer.stop()
            self.automation.on_change=lambda:None
        super().closeEvent(event)

    def refresh_projects(self, preferred=None):
        fill(self.projects, self.store.projects(), preferred)
        self.switch()

    def switch(self):
        self.timer.stop()
        self.select(-1)
        self.records = self.visible = []
        with QSignalBlocker(self.items):
            self.items.clear()
        self.work.latest = None
        self.pid = self.projects.currentData()
        self.search.clear()
        with QSignalBlocker(self.hist):
            self.hist.setChecked(False)
        self.refresh_filters()

    def reset(self):
        self.refresh_projects(self.pid)

    def refresh_filters(self, session=None, topic=None):
        pid = self.pid
        live = pid and not self.store.readonly
        choices = self.work.repo.branches(pid) if live else {}
        fill(self.branches,choices,self.work.branch(pid) if live else None)
        for w in (self.memories,self.handoff,self.branches,self.restore_btn):
            w.setEnabled(bool(live))
        self.sources = self.store.sessions(pid) if pid else {}
        if self.controls:
            self.controls.refresh()
        self.topic_names = self.store.labels(pid, "topic") if pid else {}
        self.category_names = self.store.labels(pid, "category") if pid else {}
        fill(self.sessions, {"": "全部来源", **self.sources}, session)
        fill(self.topics, {"": "全部话题", **self.topic_names}, topic)
        self.reload()

    def reload(self, preferred=None):
        self.timer.stop()
        ready = bool(self.pid)
        for w in (self.import_btn, self.handoff, self.permissions, self.sessions, self.topics,
                  self.new_topic, self.new_category, self.hist):
            w.setEnabled(ready)
        self.empty.setVisible(not self.sources)
        self.split.setVisible(bool(self.sources))
        self.welcome.setText("导入第一段对话" if ready else "建立你的第一个项目")
        self.guide.setText("粘贴文字或选择文件，确认角色和范围后再保存。" if ready else
                           "每个项目独立保存来源、话题与分享范围。")
        self.start.setText("导入对话" if ready else "新建项目")
        if self.capture_ui and self.capture_ui.setup:
            self.capture_ui.wizard.setVisible(bool(ready))
            self.quick_start.setVisible(not ready)
            if not ready:
                has_projects=bool(self.store.projects())
                self.welcome.setText("在左侧选择已接入的项目" if has_projects else "从你的本地项目开始")
                self.guide.setText("可继续接入其他项目或独立会话。" if has_projects else "自动发现项目和独立会话，或手动新建本地档案。")
            self.start.setObjectName("primary" if ready else "")
            self.start.setIcon(icon("plus","#ffffff" if ready else BLUE))
            self.start.style().unpolish(self.start)
            self.start.style().polish(self.start)
        branch_name = self.branches.currentText()
        if ready and not self.store.readonly and self.work.repo.changed(self.pid,self.work.branch(self.pid)):
            branch_name += "（父分支有变化）"
        self.status.setText(f"{branch_name}    /    {len(self.sources)} 个来源    ·    {len(self.topic_names)} 个话题    ·    "
                            f"{len(self.category_names)} 个分类" if ready else "本地工作区    /    尚未创建项目")
        if not ready and self.projects.count()>1:
            self.status.setText("本地工作区    /    等待选择项目")
        self.records = list(self.store.messages(self.pid, self.sessions.currentData(),
                            self.hist.isChecked(), self.topics.currentData())) if ready else []
        self.filter(preferred)

    def filter(self, preferred=None):
        query = self.search.text().strip().casefold()
        with QSignalBlocker(self.items):
            self.items.clear()
        self.visible = []
        index = 0
        for m in self.records:
            if query and not any(query in s.casefold() for s in (m["body"], m["ref"], self.sources[m["session"]])):
                continue
            if m["id"] == preferred:
                index = len(self.visible)
            self.visible.append(m)
            text = " ".join(m["body"][:100].split())
            state = "历史" if not m["current"] else "待辨认" if m["pending"] else f"v{m['rev']}"
            item = QListWidgetItem(f"{m['ref']}    {NAMES[m['role']]}    ·    {state}\n{text}", self.items)
            item.setSizeHint(QSize(135, 64))
            item.setToolTip(self.sources[m["session"]])
        self.count.setText(f"{len(self.visible)} 条记录" if self.visible else "未找到记录，请更换筛选条件")
        with QSignalBlocker(self.items):
            self.items.setCurrentRow(index if self.visible else -1)
        self.select(self.items.currentRow())

    def select(self, i):
        self.active = None
        self.parts.clear()
        self.body.clear()
        self.meta.clear()
        self.heading.clear()
        self.actions_btn.setEnabled(False)
        self.annotate_btn.setEnabled(False)
        if i < 0:
            return
        m = self.active = self.visible[i]
        self.heading.setText(f"{m['ref']}   {NAMES[m['role']]}   ·   第 {m['rev']} 版")
        info = f"{self.sources[m['session']]}    /    归档于 {m['imported'][:19].replace('T', ' ')} UTC"
        if m["missing"]:
            info += f"    ·    {m['missing']} 个附件未归档"
        if not m["current"]:
            info += "    ·    已被修订，仅供回看"
        if m["pending"]:
            info += "    ·    重叠待辨认，仅保存在本机"
        self.meta.setText(info)
        self.body.setPlainText(normalize(m["body"]))
        self.actions_btn.setEnabled(not self.store.readonly)
        self.annotate_btn.setEnabled(bool(m["current"]) and not self.store.readonly)
        self.selection()
        self.spans = self.store.spans(self.pid, m["id"])
        for sp in self.spans:
            cats = " + ".join(sorted(self.category_names[k] for k in sp["category"])) or "未分类"
            topics = "、".join(sorted(self.topic_names[k] for k in sp["topic"]))
            self.parts.addItem(f"{sp['start_cp']+1}–{sp['end_cp']}    {cats}    ·    {MODES[sp['mode']]}    {topics}")
        if self.search.text().strip():
            self.body.find(self.search.text().strip())

    def selection(self):
        self.annotate_btn.setText("标注选区" if self.body.textCursor().hasSelection() else "标注整条")

    def locate(self, i):
        if not self.active or i < 0:
            return
        sp = self.spans[i]
        raw = self.active["body"]
        cur = self.body.textCursor()
        cur.setPosition(qt_offset(raw, sp["start_cp"]))
        cur.setPosition(qt_offset(raw, sp["end_cp"]), QTextCursor.KeepAnchor)
        self.body.setTextCursor(cur)
        self.body.setFocus()
        self.body.ensureCursorVisible()

    def annotate(self):
        m, cursor = self.active, self.body.textCursor()
        raw = m["body"]
        start, end = (cp_offset(raw, cursor.selectionStart()), cp_offset(raw, cursor.selectionEnd())) if cursor.hasSelection() else (0, len(raw))
        if Annotation(self, self.store, self.pid, m, start, end).exec():
            self.reload(m["id"])
            if self.active and self.active["id"] == m["id"]:
                self.parts.setCurrentRow(next(i for i, sp in enumerate(self.spans) if sp["start_cp"] == start))

    def create_project(self):
        name = ask(self, "新建项目", "例如  产品设计")
        if name:
            self.refresh_projects(self.store.create_project(name))

    def create_label(self, kind):
        name = ask(self, "新建话题" if kind == "topic" else "新建分类", "输入名称")
        if name:
            self.store.add(self.pid, kind, name)
            self.refresh_filters(self.sessions.currentData(), self.topics.currentData())

    def scope(self):
        if Permissions(self, self.store, self.pid).exec():
            self.status.setText("授权范围已保存    ·    原交接预览已失效")

    def first_action(self):
        self.import_data() if self.pid else self.create_project()

    def import_data(self):
        sheet = ImportSheet(self, self.store, self.pid, self.sessions.currentData())
        if sheet.exec():
            self.search.clear()
            self.refresh_filters(sheet.saved)
            self.status.setText(f"已归档 {sheet.count} 条记录    ·    可从左侧选择其他来源")

    def switch_branch(self):
        self.work.switch(self.pid,self.branches.currentData())
        self.refresh_filters()

    def open_sheet(self,cls):
        sheet = cls(self)
        sheet.exec()
        if sheet.jump:
            mid,start,end = sheet.jump
            self.search.clear()
            self.hist.setChecked(True)
            self.refresh_filters()
            self.filter(mid)
            if not self.active or self.active["id"]!=mid:
                raise ValueError("未找到原始记录。")
            raw = self.active["body"]
            cur = self.body.textCursor()
            cur.setPosition(qt_offset(raw,start))
            cur.setPosition(qt_offset(raw,end),QTextCursor.KeepAnchor)
            self.body.setTextCursor(cur)
            self.body.setFocus()
            self.body.ensureCursorVisible()

    def selected_text(self):
        m,cur = self.active,self.body.textCursor()
        a,b = 0,len(m["body"])
        if cur.hasSelection():
            a,b = cp_offset(m["body"],cur.selectionStart()),cp_offset(m["body"],cur.selectionEnd())
        return m["id"],a,b

    def more(self):
        sheet = Sheet(self,"原文操作",430,345)
        m = self.active
        def action(fn):
            sheet.accept()
            fn()
        def decide():
            if EditDecision(self,self,selection=self.selected_text()).exec():
                self.refresh_filters()
        def fork():
            name = ask(self,"从这里分叉","新分支名称")
            if name:
                self.work.fork(self.pid,name,m["id"])
                self.refresh_filters()
        if m["current"]:
            sheet.area.addWidget(button("将选区或整条作为决定依据",lambda:action(decide),"edit"))
            sheet.area.addWidget(button("从这里创建分支",lambda:action(fork),"branch"))
        sheet.area.addWidget(label("删除将影响本项目所有分支，下一步会显示影响范围。",13,wrap=True))
        sheet.area.addWidget(button("删除这条消息及修订",lambda:action(lambda:erase(self,self,"message",m["id"]))))
        sheet.area.addWidget(button("删除整个来源会话",lambda:action(lambda:erase(self,self,"session",m["session"]))))
        sheet.area.addWidget(button("返回",sheet.reject))
        sheet.exec()

    def restore(self):
        sheet = Sheet(self,"导入阻断记录",540,240)
        records = self.store.erasure.blocks(self.pid)
        kinds = {"memory":"忘记记忆","message":"删除消息","session":"删除会话"}
        options = {r[0]:f"{r[2]}   {kinds[r[1]]}   ·   {r[0][:6]}" for r in records}
        control = combo(options)
        sheet.area.addWidget(control)
        sheet.area.addWidget(label("解除后仍需重新提供材料，不恢复已删除的正文。" if options else "本项目暂无阻断记录。",wrap=True))
        version = self.store.version(self.pid)
        def restore():
            if confirm(sheet,"解除阻断","允许再次导入选定来源或内容？"):
                self.store.erasure.restore(self.pid,control.currentData(),version)
                sheet.accept()
        sheet.actions("解除选定阻断",restore)
        sheet.apply.setEnabled(bool(options))
        sheet.exec()
