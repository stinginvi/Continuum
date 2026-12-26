"""本地记忆回查、纠正和手动交接窗口。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QSplitter)
from .domain import KINDS, STATES
from .widgets import Sheet, label, button, combo, row, safe, box, panel, BLUE
from .outputs import clipboard, save_new


def confirm(parent,title,message):
    return QMessageBox.question(parent,title,message,QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No)==QMessageBox.Yes


def erase(parent,window,kind,key):
    service = window.store.erasure
    plan = service.inspect(window.pid,kind,key)
    title = {"message":"删除原始消息","session":"删除来源会话","memory":"忘记这条记忆"}[kind]
    detail = ("保留原对话，移除关联派生项并阻止普通重新提取。" if kind=="memory" else
              "移除本地原文、同源修订及完全相同的副本，并阻止重新导入。")
    message = (f"本项目将影响 {len(plan.messages)} 条消息、{len(plan.memories)} 条记忆及 "
               f"{len(plan.deliveries)} 次交接记录。\n涉及 {len(plan.sessions)} 个待删消息来源。\n\n"
               +detail+"\n所有分支均受影响，无法撤回。不会删除外部文件或清除已经复制的正文。")
    if confirm(parent,title,message):
        service.apply(plan)
        window.work.latest = None
        window.refresh_filters()
        return True
    return False


class EditDecision(Sheet):
    def __init__(self,parent,window,item=None,selection=None):
        super().__init__(parent,"确认或纠正决定" if item else "记录本人决定",590,470)
        self.window,self.item,self.selection = window,item,selection
        self.version = window.store.version(window.pid)
        self.area.addWidget(label("只更新当前分支。本人操作会作为独立来源保存，分享时还须满足原依据的许可。",13,wrap=True))
        c = item.claim if item else None
        self.key = QLineEdit(c.key if c and c.kind=="decision" else "")
        self.key.setPlaceholderText("例如  每包上限")
        self.value = QLineEdit(c.value if c and c.kind=="decision" else "")
        self.value.setPlaceholderText("例如  9 条")
        self.condition = QLineEdit(c.condition if c else "")
        self.condition.setPlaceholderText("留空代表一般情况，例如  外部接收方")
        self.starts,self.ends = QLineEdit(),QLineEdit()
        self.starts.setPlaceholderText("开始日期  YYYY-MM-DD")
        self.ends.setPlaceholderText("结束日期  YYYY-MM-DD")
        if c:
            self.starts.setText(c.starts)
            self.ends.setText(c.ends)
        for title,field in (("对象与属性",self.key),("决定内容",self.value),("适用条件",self.condition)):
            self.area.addWidget(label(title,bold=True))
            self.area.addWidget(field)
        self.area.addWidget(label("生效期  ·  可留空",bold=True))
        self.area.addLayout(row(self.starts,self.ends))
        self.actions("确认决定",self.save)

    def save(self):
        w = self.window
        extra = {}
        if self.selection:
            extra = dict(zip(("message","start","end"),self.selection))
        w.work.decide(w.pid,self.key.text(),self.value.text(),target=self.item.id if self.item else "",
                      condition=self.condition.text(),starts=self.starts.text().strip(),
                      ends=self.ends.text().strip(),expected=self.version,**extra)
        self.accept()


class Memories(Sheet):
    def __init__(self,window):
        super().__init__(window,"项目记忆",915,635)
        self.window = window
        self.pid,self.work = window.pid,window.work
        self.jump = None
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找对象、值或来源号")
        self.view = combo({"all":"全部状态","active":"有效","disputed":"冲突","candidate":"候选","past":"变更历史"})
        self.hidden = QCheckBox("含隐藏")
        self.area.addLayout(row((self.search,1),self.view,self.hidden,button("新增决定",lambda:self.edit(False),"plus")))
        self.notice = label("",13,BLUE,wrap=True)
        self.area.addWidget(self.notice)
        split = QSplitter()
        split.setHandleWidth(12)
        self.listing = QListWidget()
        split.addWidget(self.listing)
        right = panel()
        col = box(right,16)
        self.heading = label("",17,"#152947",True,True)
        self.detail = label("",13,wrap=True)
        self.quote = QPlainTextEdit()
        self.quote.setReadOnly(True)
        col.addWidget(self.heading)
        col.addWidget(self.detail)
        col.addWidget(self.quote,1)
        self.sources = combo({})
        self.go = button("定位原句",self.locate,"history")
        col.addLayout(row((self.sources,1),self.go))
        self.correct = button("确认或纠正",self.edit,"edit","primary")
        self.revoke = button("废止",self.revoke)
        self.undo = button("撤销纠正",self.undo_edit)
        col.addLayout(row(self.correct,self.revoke,self.undo))
        split.addWidget(right)
        split.setSizes([415,430])
        self.area.addWidget(split,1)
        self.hide_btn = button("隐藏",self.toggle_hide)
        self.forget_btn = button("忘记此项",self.forget)
        self.area.addLayout(row(self.hide_btn,self.forget_btn,None,button("返回档案",self.reject)))
        self.listing.currentRowChanged.connect(safe(self,self.update_detail))
        self.search.textChanged.connect(safe(self,self.refresh))
        self.view.currentIndexChanged.connect(safe(self,self.refresh))
        self.hidden.toggled.connect(safe(self,self.refresh))
        self.refresh()

    def refresh(self):
        items = self.work.local(self.pid,self.hidden.isChecked())
        conflicts = sum(x.state=="disputed" for x in items)
        self.notice.setText(f"有效 {sum(x.state=='active' for x in items)} 条    ·    冲突 {conflicts} 条    ·    "
                            + ("冲突项暂停交接。选择一项确认，或暂不处理。" if conflicts else "建议与报告保留来源，需本人确认后才作为决定。"))
        q,view = self.search.text().strip().casefold(),self.view.currentData()
        self.data = [i for i in reversed(items) if q in (i.claim.summary+i.ref).casefold() and
                     (view=="all" or view==i.state or (view=="past" and i.state not in ("active","candidate","disputed")))]
        self.listing.blockSignals(True)
        self.listing.clear()
        for item in self.data:
            c = item.claim
            it = QListWidgetItem(f"{STATES[item.state]}    /    {KINDS[c.kind]}    ·    {item.ref}\n{c.summary}",self.listing)
            it.setToolTip(c.summary)
        self.listing.setCurrentRow(0 if self.data else -1)
        self.listing.blockSignals(False)
        self.update_detail()

    def update_detail(self):
        idx = self.listing.currentRow()
        self.item = self.data[idx] if 0<=idx<len(self.data) else None
        i = self.item
        self.quote.clear()
        self.sources.clear()
        for w in (self.correct,self.go,self.hide_btn,self.forget_btn,self.revoke,self.undo):
            w.setEnabled(bool(i))
        if not i:
            self.heading.setText("暂无符合条件的记忆")
            self.detail.setText("可在档案页选择原文记录本人决定。")
            return
        rows,_ = self.work.snapshot(self.pid)
        r = rows[i.id]
        self.heading.setText(i.claim.summary)
        self.detail.setText("  ·  ".join(filter(None,[STATES[i.state],KINDS[i.claim.kind],
            "从 "+i.claim.starts+" 起" if i.claim.starts else "","截至 "+i.claim.ends if i.claim.ends else "",
            "存在关联版本" if i.claim.target else ""])))
        self.hide_btn.setText("取消隐藏" if r["hidden"] else "隐藏")
        self.undo.setEnabled(i.claim.op=="correct" and i.state!="undone")
        self.revoke.setEnabled(i.claim.kind=="decision" and i.state in ("active","disputed"))
        self.correct.setEnabled(i.claim.kind!="undo" and not r["removed"])
        refs = []
        for n,key in enumerate(i.path or (i.id,),1):
            mid,a,b = self.work.locate(self.pid,key)
            source = self.window.store.sessions(self.pid).get(rows[key]["session"],"")
            body,role = self.work.evidence(self.pid,mid)
            self.sources.addItem(f"依据 {n}  ·  {self.work.repo.ref(rows[key])}",key)
            refs.append(f"{n}   {source}   /   {role}\n{body[a:b]}")
        self.quote.setPlainText("\n\n".join(refs))

    def locate(self):
        self.jump = self.work.locate(self.pid,self.sources.currentData())
        self.accept()

    def edit(self,existing=True):
        if EditDecision(self,self.window,self.item if existing else None).exec():
            self.window.refresh_filters()
            self.refresh()

    def change(self,op):
        if confirm(self,"确认更改","废止后不会恢复历史值。" if op=="revoke" else "撤销后按此前依据重新计算，可能恢复冲突。"):
            self.work.decide(self.pid,self.item.claim.key,"",target=self.item.id,op=op)
            self.window.refresh_filters()
            self.refresh()

    def revoke(self):
        self.change("revoke")

    def undo_edit(self):
        self.change("undo")

    def toggle_hide(self):
        rows,_ = self.work.snapshot(self.pid)
        self.work.hide(self.pid,self.item.id,not rows[self.item.id]["hidden"])
        self.refresh()

    def forget(self):
        if erase(self,self.window,"memory",self.item.id):
            self.refresh()


class Handoff(Sheet):
    def __init__(self,window):
        super().__init__(window,"手动交接",860,680)
        self.window = window
        self.work,self.pid = window.work,window.pid
        self.jump = self.preview = None
        self.excluded = []
        self.recipient = combo(window.store.manual_recipients(self.pid))
        self.length = combo({800:"精简 · 800 字",1600:"详细 · 1,600 字"})
        self.topic = combo({"":"全部话题",**window.topic_names})
        self.area.addLayout(row(label("接收方"),(self.recipient,1),label("优先话题"),(self.topic,1),self.length))
        self.task = QPlainTextEdit()
        self.task.setPlaceholderText("接下来要做什么？这段任务会出现在交接里。")
        self.task.setFixedHeight(92)
        self.area.addWidget(self.task)
        self.note = label("仅交付获准的摘要，原文和本地来源映射留在本机。",13,wrap=True)
        self.area.addLayout(row((self.note,1),button("生成交接",self.generate,"check","primary")))
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setPlaceholderText("先在接收方与范围中授权，再填写任务生成预览。")
        self.area.addWidget(self.body,1)
        self.refs = combo({})
        self.jump_btn = button("查看原文",self.locate)
        self.exclude = button("排除并重算",self.omit)
        self.area.addLayout(row(label("本机依据"),(self.refs,1),self.jump_btn,self.exclude))
        self.copy = button("复制交接",lambda:self.release("copy"),"share","primary")
        self.export = button("导出文本",lambda:self.release("file"),"file")
        self.area.addLayout(row(button("关闭",self.reject),None,self.export,self.copy))
        self.task.textChanged.connect(self.invalidate)
        for w in (self.recipient,self.length,self.topic):
            w.currentIndexChanged.connect(self.invalidate)
        self.invalidate()

    def invalidate(self,*_):
        self.preview = self.work.latest = None
        self.excluded.clear()
        self.body.clear()
        self.refs.clear()
        for w in (self.copy,self.export,self.jump_btn,self.exclude):
            w.setEnabled(False)
        self.note.setText("任务文字会随摘要交付。每次调整后请重新生成。")

    def generate(self):
        if not self.recipient.currentData():
            raise ValueError("请先创建接收方并明确选择许可范围。")
        excluded = list(self.excluded)
        self.invalidate()
        self.excluded = excluded
        p = self.work.generate(self.pid,self.recipient.currentData(),self.task.toPlainText(),
                               self.length.currentData(),self.topic.currentData(),self.excluded)
        self.preview = p
        self.body.setPlainText(p.body)
        hint = "  全文扩展不可用，已改用内存扫描。" if self.work.search and self.work.search.degraded else ""
        self.note.setText(f"{len(p.body)} 字   ·   {len(p.evidence)} 条依据   " + " ".join(p.gaps)[:80]+hint)
        for n,key in enumerate(p.evidence,1):
            self.refs.addItem(f"〔{n}〕 查看对应原句",key)
        for w in (self.copy,self.export,self.jump_btn,self.exclude):
            w.setEnabled(not p.blocked)

    def locate(self):
        self.jump = self.work.locate(self.pid,self.refs.currentData())
        self.accept()

    def omit(self):
        key = self.refs.currentData()
        if key:
            if any(x.id==key and x.claim.kind=="constraint" for x in self.work.local(self.pid,True)):
                raise ValueError("必要约束不能单独排除。")
            self.excluded.append(key)
            self.generate()

    def release(self,method):
        sink = lambda body: clipboard(body,int(self.winId()))
        if method=="file":
            file,_ = QFileDialog.getSaveFileName(self,"导出明文交接","Continuum.txt","文本 (*.txt)")
            if not file:
                return
            sink = save_new(file)
        try:
            self.work.release(self.preview,method,sink)
        finally:
            self.invalidate()
        self.note.setText("已复制本次交接。" if method=="copy" else "已导出本次交接。")

    def done(self,result):
        self.work.latest = None
        super().done(result)
