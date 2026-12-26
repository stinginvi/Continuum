"""手动导入、分段标注和接收方授权。"""
from collections import Counter
from dataclasses import replace

from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHeaderView, QLineEdit, QMessageBox,
                               QPlainTextEdit, QTableWidget, QTableWidgetItem)

from .archive import Scope
from .parser import NAMES, PLATFORMS, parse, local_text, normalize
from .widgets import (Sheet, ask, label, button, row, combo, fill, checked, checks, safe, BLUE)


class Review(Sheet):
    def __init__(self, parent, entries):
        super().__init__(parent, "核对导入范围", 800, 530)
        self.entries = list(entries)
        self.page = 0
        self.summary = label("", 14, BLUE, True, True)
        self.area.addWidget(self.summary)
        self.area.addWidget(label("可调整角色。工具、未知身份及疑似凭据会隔离，修订先仅本地保存。", 13, wrap=True))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["来源号", "角色", "处理方式", "原文摘录"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setShowGrid(False)
        self.area.addWidget(self.table, 1)
        self.prev = button("上一页", lambda: self.turn(-1))
        self.nxt = button("下一页", lambda: self.turn(1))
        self.number = label("")
        self.area.addLayout(row(self.prev, self.number, self.nxt, None))
        self.actions("保存到本机", self.save)
        self.turn(0)

    def turn(self, n):
        self.page += n
        start = self.page * 50
        self.table.setRowCount(0)
        for i, entry in enumerate(self.entries[start:start + 50]):
            self.table.insertRow(i)
            self.table.setRowHeight(i, 48)
            self.table.setItem(i, 0, QTableWidgetItem(entry.ref or "—"))
            control = combo(NAMES)
            control.setMinimumContentsLength(3)
            control.setCurrentIndex(control.findData(entry.role))
            if entry.role == "tool":
                control.setEnabled(False)
            control.currentIndexChanged.connect(lambda _, k=i+start, c=control: self.change(k, c.currentData()))
            self.table.setCellWidget(i, 1, control)
            snippet = QTableWidgetItem(" ".join(entry.body[:90].split()))
            snippet.setToolTip(snippet.text())
            self.table.setItem(i, 3, snippet)
        self.prev.setEnabled(self.page > 0)
        self.nxt.setEnabled(start + 50 < len(self.entries))
        self.number.setText(f"{self.page+1} / {(len(self.entries)+49)//50}")
        self.replan()

    def change(self, index, role):
        self.entries[index] = replace(self.entries[index], role=role)
        safe(self, self.replan)()

    def replan(self):
        self.apply.setEnabled(False)
        self.plan = self.parent().make_plan(self.entries)
        c = Counter(self.plan.decisions)
        counts = "    ".join(f"{k} {v}" for k, v in c.items())
        self.summary.setText(f"共 {len(self.entries)} 条    {counts}    未归档附件 {sum(e.missing for e in self.entries)}")
        for i in range(self.table.rowCount()):
            self.table.setItem(i, 2, QTableWidgetItem(self.plan.decisions[self.page * 50 + i]))
        self.apply.setEnabled(bool(self.plan.changes))
        self.apply.setText("保存到本机" if self.plan.changes else "没有新增内容")

    def save(self):
        self.parent().saved = self.parent().store.commit(self.plan)
        self.parent().count = self.plan.changes
        self.accept()


class ImportSheet(Sheet):
    def __init__(self, parent, store, pid, sid=None):
        super().__init__(parent, "导入对话", 740, 590)
        self.store, self.pid, self.saved, self.original = store, pid, None, None
        self.area.addWidget(label("当前项目  /  " + store.projects()[pid]))
        self.session = combo({"": "新建来源会话", **store.workspace.sources(pid)})
        self.platform = combo({x: x for x in PLATFORMS})
        self.title = QLineEdit()
        self.title.setPlaceholderText("给会话取个名字")
        self.area.addLayout(row((self.session, 2), (self.platform, 1), (self.title, 2)))
        self.session.currentIndexChanged.connect(self.toggle)
        if sid and self.session.findData(sid) >= 0:
            self.session.setCurrentIndex(self.session.findData(sid))
        self.toggle()
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("粘贴对话，或打开 UTF-8 文本文件。\n\n用户：…\n助手：…\n\n支持独占一行的编号标题，例如 ## M07 用户。")
        self.body.textChanged.connect(self.edited)
        self.area.addWidget(self.body, 1)
        self.category = combo({**store.labels(pid, "category"), "": "未分类 · 仅本地"})
        self.area.addLayout(row(button("打开文件", self.open_file, "file"), None,
                                label("本批分类"), self.category))
        self.organize = QCheckBox("保存并整理记忆")
        self.organize.setChecked(True)
        self.area.addWidget(self.organize)
        self.area.addWidget(label("仅明确决定自动生效。取消勾选仅归档。附件和外部链接不会被打开。", 13, wrap=True))
        self.actions("预览切分", self.review)

    def toggle(self):
        for w in (self.platform, self.title):
            w.setVisible(not self.session.currentData())

    def edited(self):
        self.original = None

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择对话文件", "", "UTF-8 文本 (*.txt *.md)")
        if path:
            content = local_text(path)
            self.body.setPlainText(content)
            self.original = content
            if not self.title.text():
                from pathlib import Path
                self.title.setText(Path(path).stem[:90])

    def make_plan(self, entries):
        return self.store.preview(self.pid, self.session.currentData(), self.platform.currentData(),
                                  self.title.text(), entries, self.category.currentData(), self.organize.isChecked())

    def review(self):
        entries = parse(self.original if self.original is not None else self.body.toPlainText())
        if Review(self, entries).exec():
            self.accept()


class Permissions(Sheet):
    def __init__(self, parent, store, pid):
        super().__init__(parent, "接收方与范围", 760, 570)
        self.store, self.pid = store, pid
        self.targets = combo(store.manual_recipients(pid))
        self.action = combo({"copy": "手动交接摘要"})
        self.area.addLayout(row((self.targets, 1), button("新建接收方", self.create, "plus"), self.action))
        self.area.addWidget(label("当前项目  /  " + store.projects()[pid] + "    ·    自动分享在连接页另行授权，原文及附件不可分享。", 13, wrap=True))
        self.area.addLayout(row((label("允许的来源会话", bold=True), 1), (label("允许的分类 · 多标签需全部满足", bold=True), 1)))
        self.sources = checks(store.sessions(pid))
        self.categories = checks(store.labels(pid, "category"))
        self.area.addLayout(row((self.sources, 1), (self.categories, 1)))
        self.future = QCheckBox("包含所选会话今后导入的合格内容")
        self.enabled = QCheckBox("允许这个接收方使用上述范围内的摘要")
        self.area.addWidget(self.future)
        self.area.addWidget(self.enabled)
        self.info = label("", 13, BLUE, wrap=True)
        self.area.addWidget(self.info)
        self.area.addWidget(label("仅在手动交接时复制或导出。切换接收方或动作前请保存更改。", 13, wrap=True))
        self.targets.currentIndexChanged.connect(safe(self, self.load))
        self.action.currentIndexChanged.connect(safe(self, self.load))
        self.actions("保存范围", self.save)
        self.load()

    def create(self):
        name = ask(self, "新建接收方", "例如  内部编程助手")
        if name:
            rid = self.store.add(self.pid, "recipient", name)
            fill(self.targets, self.store.manual_recipients(self.pid), rid)
            self.load()

    def load(self):
        rid, action = self.targets.currentData(), self.action.currentData()
        self.version = self.store.version(self.pid)
        self.apply.setEnabled(bool(rid))
        self.original = self.store.scope(self.pid, rid, action) if rid else Scope()
        for w, values in ((self.sources, self.original.sessions), (self.categories, self.original.categories)):
            from PySide6.QtCore import Qt
            for i in range(w.count()):
                item = w.item(i)
                item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in values else Qt.Unchecked)
        self.enabled.setChecked(self.original.enabled)
        self.future.setChecked(self.original.future)
        count = len(self.store.eligible(self.pid, rid, action)) if rid else 0
        self.info.setText(f"已保存范围内有 {count} 个合格片段    ·    策略版本 {self.version[1]}"
                          if rid else "先新建接收方，默认没有任何许可。")

    def save(self):
        scope = Scope(checked(self.sources), checked(self.categories),
                      self.future.isChecked(), self.enabled.isChecked())
        if scope.enabled:
            detail = "包含以后追加的记录" if scope.future else "仅截至当前已归档的记录"
            if QMessageBox.question(self, "确认许可", f"向“{self.targets.currentText()}”授权"
                    f" {len(scope.sessions)} 个来源和 {len(scope.categories)} 个分类的"
                    f"“{self.action.currentText()}”？\n{detail}。") != QMessageBox.Yes:
                return
        self.store.authorize(self.pid, self.targets.currentData(), self.action.currentData(), scope, self.version)
        self.accept()


class Annotation(Sheet):
    def __init__(self, parent, store, pid, message, start, end):
        super().__init__(parent, "标注原文", 650, 475)
        self.store, self.pid, self.mid = store, pid, message["id"]
        self.start, self.end = start, end
        self.version = store.version(pid)
        selected = [s for s in store.spans(pid, self.mid) if s["start_cp"] < end and s["end_cp"] > start]
        self.area.addWidget(label(f"选中 {end-start} 个字符    ·    将覆盖选区内的原有分类和话题", 13))
        self.area.addWidget(label(normalize(message["body"][start:end])[:110], 14, "#213858", wrap=True))
        self.area.addLayout(row((label("分类 · 多选取交集", bold=True), 1), (label("话题 · 可跨会话", bold=True), 1)))
        self.categories = checks(store.labels(pid, "category"), set.union(*(s["category"] for s in selected)))
        self.topics = checks(store.labels(pid, "topic"), set.union(*(s["topic"] for s in selected)))
        self.area.addLayout(row((self.categories, 1), (self.topics, 1)))
        self.local = QCheckBox("仅本地查看")
        self.local.setChecked(any(s["mode"] != "summary" for s in selected))
        self.area.addWidget(self.local)
        self.area.addWidget(label("未分类及隔离片段始终不可分享。移除限制可能扩大授权范围。", 13, wrap=True))
        self.actions("保存标注", self.save)

    def save(self):
        cats = checked(self.categories)
        if cats and not self.local.isChecked():
            if QMessageBox.question(self, "确认范围", "所选片段将按新分类重新计算摘要许可，确认继续？") != QMessageBox.Yes:
                return
        self.store.annotate(self.pid, self.mid, self.start, self.end, cats, checked(self.topics),
                            self.local.isChecked(), self.version)
        self.accept()
