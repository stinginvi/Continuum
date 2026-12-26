"""快速接入和历史会话选择。项目发现仅由用户点击启动。"""
from datetime import datetime
import time
from pathlib import Path
from PySide6.QtCore import QTimer, QEvent, QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import (QWidget, QStackedWidget, QCheckBox, QPlainTextEdit,
    QTableWidget, QHeaderView, QTableWidgetItem, QLineEdit, QFileDialog,
    QListWidget, QListWidgetItem, QProgressBar, QTabBar, QStyledItemDelegate)
from .capture import ERRORS
from .widgets import BLUE, Sheet, box, row, panel, label, button, combo, fill
from .discovery import Candidate, locate_project, history, invalid_bindings
from .workbench import confirm


class Signals(QObject):
    done=Signal(object,str)


class Scan(QRunnable):
    def __init__(self,read):
        super().__init__()
        self.read=read
        self.events=Signals()

    def run(self):
        try:
            self.events.done.emit(self.read(),"")
        except Exception as e:
            self.events.done.emit(None,str(e) if isinstance(e,ValueError) and str(e)
                                  else "无法识别会话库，请重新检测或在高级设置中选择。")


def stamp(t):
    try:
        return datetime.fromtimestamp(t).strftime("%Y-%m-%d  %H:%M") if t else "手动添加"
    except (ValueError,OSError,OverflowError):
        return "时间未知"


class CheckRow(QStyledItemDelegate):
    """让名称的点击区与勾选框一致，键盘仍交给 Qt。"""
    def editorEvent(self,event,model,option,index):
        if event.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonDblClick,QEvent.MouseButtonRelease):
            if event.button()==Qt.LeftButton and index.flags() & Qt.ItemIsEnabled:
                if event.type()==QEvent.MouseButtonRelease:
                    checked=Qt.CheckState(index.data(Qt.CheckStateRole))==Qt.Checked
                    model.setData(index,Qt.Unchecked if checked else Qt.Checked,Qt.CheckStateRole)
                return True
        return super().editorEvent(event,model,option,index)


class Wizard(Sheet):
    def __init__(self,owner,retire=None):
        super().__init__(owner.window,"重新定位项目" if retire else "快速接入",840,610)
        self.retire=retire
        self.owner=owner
        self.setup=owner.setup
        self.agent=self.setup.discovery.profile.title
        self.stage=label("",14,BLUE,True)
        self.area.addWidget(self.stage)
        self.pages=QStackedWidget()
        self.area.addWidget(self.pages,1)
        self.entries=[]
        self.drafts={}
        self.single=None
        self.job=None
        self.plan=None
        self.source=""
        self.screens=[]
        for _ in range(4):
            page=QWidget()
            self.pages.addWidget(page)
            self.screens.append(box(page,2,12))
        start,projects,access,finish=self.screens
        card=panel()
        details=box(card,18,12)
        details.addWidget(label(self.agent,19,"#172946",True))
        self.client=label("",14,wrap=True)
        details.addWidget(self.client)
        self.location=label("",14,BLUE,True,True)
        details.addWidget(self.location)
        start.addWidget(card)
        start.addWidget(label("点击「发现项目和会话」后，在本机读取标题索引、会话头、文件时间与目录标识。不会导入旧对话，也不会开启分享。",14,wrap=True))
        self.advanced=QCheckBox("高级设置 · 查看或更换会话库")
        start.addLayout(row(self.advanced,None,button("重新检测",self.detect)))
        self.source_box=QWidget()
        self.homes=combo({})
        self.homes.currentIndexChanged.connect(self.show_home)
        box(self.source_box).addLayout(row((self.homes,1),button("手动选择",self.pick_home)))
        self.advanced.toggled.connect(self.source_box.setVisible)
        self.source_box.hide()
        start.addWidget(self.source_box)
        self.hint=label("",13,wrap=True)
        start.addWidget(self.hint)
        start.addStretch()
        self.progress=QProgressBar()
        self.progress.setRange(0,0)
        self.progress.hide()
        start.addWidget(self.progress)
        self.tabs=QTabBar()
        self.tabs.setStyleSheet("""
            QTabBar::tab {background:#e6ecf7;color:#415675;padding:8px 12px;border-radius:6px}
            QTabBar::tab:selected {background:#dbe6ff;color:#234dcb;font-weight:600}
        """)
        self.tabs.addTab("按项目")
        self.tabs.addTab("按会话 · 含未归项目")
        self.tabs.currentChanged.connect(self.list_mode)
        self.tabs.setVisible(not retire)
        projects.addWidget(self.tabs)
        self.find=QLineEdit()
        self.find.setPlaceholderText("搜索项目名称")
        self.find.textChanged.connect(self.filter)
        self.summary=label("",13,BLUE,True)
        self.manual=button("手动添加",self.add)
        self.no_folder=QCheckBox("仅看无可用目录")
        self.no_folder.toggled.connect(self.filter)
        projects.addLayout(row((self.find,1),self.manual,self.no_folder,self.summary))
        self.table=QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["项目","最近活动","会话","归档到"])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        for i,size in enumerate((140,55,210),1):
            self.table.setColumnWidth(i,size)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setItemDelegateForColumn(0,CheckRow(self.table))
        self.table.cellClicked.connect(self.click_info)
        self.table.setVerticalScrollMode(QTableWidget.ScrollPerPixel)
        self.table.itemChanged.connect(self.count)
        projects.addWidget(self.table,1)
        self.message=label("",13,wrap=True)
        projects.addWidget(self.message)
        self.quick_history=button("补录已选会话",self.backfill_selection)
        projects.addWidget(self.quick_history)
        self.future=QCheckBox("也自动归档所选目录下未来出现的新 Git 仓库，仅本地，不授权分享")
        projects.addWidget(self.future)
        self.headline=label("",16,"#152947",True,True)
        access.addWidget(self.headline)
        self.include_history=QCheckBox("同时采集历史对话")
        self.history_hint=label("",13,wrap=True)
        access.addWidget(self.include_history)
        access.addWidget(self.history_hint)
        self.include_history.toggled.connect(self.preview)
        self.inject=QCheckBox("为尚未连接的项目开启首句自动带入")
        self.inject.setEnabled(bool(self.setup.auto and self.setup.auto.alive))
        access.addWidget(self.inject)
        self.hook_hint=label("只带入授权后的工作摘要，原句默认关闭。将写入两项项目钩子，需本人在客户端审查。",13,wrap=True)
        access.addWidget(self.hook_hint)
        self.follow=QCheckBox("随 "+self.agent+" 桌面端启停 · 登记当前用户登录项并立即启动守护")
        access.addWidget(self.follow)
        self.review=QPlainTextEdit()
        self.review.setReadOnly(True)
        access.addWidget(self.review,1)
        for w in (self.inject,self.follow):
            w.toggled.connect(self.preview)
        finish.addWidget(label("接入结果",18,"#152947",True))
        self.live=label("",14,BLUE,True,True)
        finish.addWidget(self.live)
        self.monitor=QTimer(self)
        self.monitor.timeout.connect(self.refresh_status)
        self.finished.connect(lambda *_:self.monitor.stop())
        self.result=QPlainTextEdit()
        self.result.setReadOnly(True)
        finish.addWidget(self.result,1)
        self.import_info=label("",13,BLUE,True,True)
        self.import_bar=QProgressBar()
        self.import_bar.hide()
        self.import_info.hide()
        finish.addWidget(self.import_info)
        finish.addWidget(self.import_bar)
        self.batch=HistoryBatch(self,owner,self.import_info,self.import_bar)
        self.batch.busy.connect(self.busy)
        self.open_target=combo({})
        self.open_btn=button("打开项目",self.open_project)
        self.history_btn=button("按时间范围补录",self.open_history)
        self.stop_btn=button("停止补录",self.batch.stop)
        self.stop_btn.hide()
        finish.addLayout(row((self.open_target,1),self.open_btn,self.history_btn,self.stop_btn))
        self.previous=button("上一步",self.back)
        self.cancel=button("取消",self.reject)
        self.next=button("发现项目",self.advance,role="primary")
        self.area.addLayout(row(self.previous,None,self.cancel,self.next))
        if retire:
            self.future.hide()
            self.inject.hide()
            self.follow.hide()
        self.detect()
        self.show_page(0)

    def detect(self):
        names=self.setup.sources()
        fill(self.homes,{x:x for x in names})
        self.show_home()
        life=self.setup.life
        desktop=cli=False
        if life:
            try:
                desktop=len(life.client.installed())==1
                cli=bool(life.client.cli_candidates())
            except (AttributeError,OSError,ValueError):
                pass
        self.client.setText(("桌面端已识别" if desktop else "桌面端待识别")+"     ·     "+
            ("发现独立 CLI" if cli else "未发现独立 CLI")+"     ·     仅采集无需选择程序")
        try:
            can_follow=desktop and self.owner.window.desktop.available() and not (
                life.platform.config() or life.platform.occupied())
        except (OSError,ValueError):
            can_follow=False
        self.follow.setChecked(False)
        self.follow.setEnabled(can_follow)
        lost=invalid_bindings(self.setup.capture)
        self.hint.setText(("有 "+str(len(lost))+" 个原绑定需核对。请到「项目绑定」选择失效项，再点「重新定位」。" if lost else
            "没有项目目录的对话，可在下一步选择「按会话」。"))
        if self.retire:
            name=self.owner.window.store.projects()[self.retire["project"]]
            self.hint.setText("为「"+name+"」选择一个新位置。确认后解除旧绑定并撤销该来源许可，保留原有档案。")
        if not names or len(names)>1:
            self.advanced.setChecked(True)

    def show_home(self,*_):
        value=self.homes.currentData()
        self.location.setText("已找到本机会话库" if value else "未发现会话库，请先完成一次本地对话或手动选择")
        self.next.setEnabled(bool(value))

    def pick_home(self):
        path=QFileDialog.getExistingDirectory(self,"选择含 sessions 的会话库")
        if path:
            self.homes.addItem(path,path)
            self.homes.setCurrentIndex(self.homes.count()-1)

    def show_page(self,index):
        self.pages.setCurrentIndex(index)
        self.stage.setText(["01    确认客户端","02    选择接入范围","03    确认范围和授权","设置已保存"][index])
        self.previous.setVisible(index in (1,2))
        self.cancel.setVisible(index!=3)
        self.next.setText(["发现项目和会话","下一步","确认并启用","完成"][index])
        self.next.setEnabled(True)
        if index==0:
            self.show_home()
        if index==1:
            self.include_history.blockSignals(True)
            self.include_history.setChecked(False)
            self.include_history.blockSignals(False)
            self.count()
        if index==2:
            self.preview()

    def advance(self):
        index=self.pages.currentIndex()
        if index==0:
            self.source=self.homes.currentData()
            self.job=Scan(self.setup.scan(self.source))
            self.job.events.done.connect(self.populate,Qt.QueuedConnection)
            self.pages.currentWidget().setDisabled(True)
            self.next.setEnabled(False)
            self.progress.show()
            self.next.setText("正在发现…")
            QThreadPool.globalInstance().start(self.job)
        elif index==1:
            if self.count():
                self.show_page(2)
        elif index==2:
            if self.plan:
                results=self.setup.apply(self.plan)
                self.owner.history_result=""
                self.owner.reset()
                w=self.owner.window
                fill(w.projects,({"":"请选择已归档项目"} if not w.pid else {})|w.store.projects(),w.pid or "")
                if not w.pid:
                    w.reload()
                if w.controls:
                    w.controls.refresh()
                names=w.store.projects()
                if self.plan.threads:
                    targets=self.setup.thread_targets(self.source)
                    ids=[targets.get(x.thread) or pid for x,pid in self.plan.threads]
                else:
                    targets=self.setup.targets(self.source)
                    ids=[targets[x.root] for x,_ in self.plan.choices]
                fill(self.open_target,{p:names[p] for p in ids})
                if self.plan.history:
                    results.append(f"本次同时采集 {len(self.plan.history)} 个会话的全部历史，重复内容会自动跳过。")
                else:
                    results.append("本次未请求补录历史。")
                self.result.setPlainText("\n\n".join(results))
                self.show_page(3)
                self.refresh_status()
                self.monitor.start(400)
                if self.plan.history:
                    selected=[src for src,_ in self.plan.history]
                    targets={src.thread:ids[i] for src,i in self.plan.history}
                    self.batch.start(selected,targets,0,self.owner.service.clock()+1)
        elif self.batch.work is None:
            self.accept()

    def busy(self,running):
        self.import_info.show()
        self.stage.setText("设置已保存 · 正在采集历史对话" if running else "设置已保存")
        self.next.setEnabled(not running)
        self.open_btn.setEnabled(not running)
        self.history_btn.setVisible(not running)
        self.stop_btn.setVisible(running)
        self.refresh_status()

    def refresh_status(self):
        text=self.owner.summary()
        if self.owner.importing:
            text="新轮次将在历史补录结束后自动核对。"
        elif self.owner.service.due:
            text="正在核对接入后的新轮次…"
        self.live.setText(text)

    def backfill_selection(self):
        threads=[(c.stream,self.table.cellWidget(i,3).currentData()) for i,c in enumerate(self.entries)
                 if self.table.item(i,0).checkState()==Qt.Checked and self.covered(c)]
        if threads:
            History(self.owner,threads=threads).exec()

    def open_history(self):
        History(self.owner,self.open_target.currentData(),self.plan.threads).exec()

    def open_project(self):
        self.owner.window.refresh_projects(self.open_target.currentData())
        self.accept()

    def back(self):
        self.show_page(self.pages.currentIndex()-1)

    @Slot(object,str)
    def populate(self,catalog,error):
        self.job=None
        self.pages.widget(0).setEnabled(True)
        self.progress.hide()
        self.show_page(0)
        if error:
            self.hint.setText(error)
            return
        self.catalog=catalog
        self.targets=self.setup.targets(self.source)
        self.saved_roots,self.singles=self.setup.saved(self.source)
        self.drafts={}
        self.single=None
        self.entries=[]
        self.manual_items=[]
        present={item.root for item in catalog.items}
        for root in self.saved_roots.keys()-present:
            try:
                self.manual_items.append(Candidate(locate_project(root,self.source,self.saved_roots),0,()))
            except (OSError,ValueError):
                continue
        self.picked=set(self.setup.capture.config.get("picked_sessions",[]))
        self.names=self.owner.window.store.projects()
        self.tabs.setTabText(0,f"按项目  {len(catalog.items)+len(self.manual_items)}")
        self.tabs.setTabText(1,f"按会话  {len(catalog.sessions)}  ·  含未归项目")
        self.tabs.blockSignals(True)
        prefer_sessions=bool((self.singles or self.saved_roots and self.picked) and self.setup.capture.config.get("last_mode")=="sessions")
        self.tabs.setCurrentIndex(1 if not self.retire and (not (catalog.items or self.manual_items) or prefer_sessions) and catalog.sessions else 0)
        self.tabs.blockSignals(False)
        self.list_mode()
        self.show_page(1)

    def covered(self,candidate):
        return self.singles.get(candidate.stream.thread) or self.saved_roots.get(candidate.root)

    def list_mode(self,*_):
        if self.single is not None:
            self.drafts[self.single]=[(self.table.item(i,0).checkState(),self.table.cellWidget(i,3).currentData())
                                      for i in range(len(self.entries))]
        single=self.tabs.currentIndex()==1
        self.single=single
        self.entries=[]
        self.find.clear()
        self.find.setPlaceholderText("搜索会话标题、编号或目录名" if single else "搜索项目名称")
        self.manual.setVisible(not single)
        self.no_folder.setVisible(single)
        self.no_folder.setChecked(False)
        self.no_folder.setText(f"仅看无可用目录 ({sum(not x.root for x in self.catalog.sessions)})")
        self.future.setChecked(False)
        self.future.setVisible(not single and not self.retire)
        self.headline.setText("采集所选会话的新轮次，归入「工作」" if single else "采集所选项目的新轮次，归入「工作」")
        for widget in (self.inject,self.hook_hint,self.follow):
            widget.setVisible(not single and not self.retire)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setHorizontalHeaderLabels(["会话","最近活动","状态","归档到"] if single else
                                             ["项目","最近活动","会话","归档到"])
        self.table.setColumnWidth(2,74 if single else 55)
        if single:
            for item in self.catalog.sessions:
                self.insert_session(item)
            hint="单独接入的会话已勾选。随项目采集的会话也可点选补录。取消勾选不会解绑。"
            if not self.entries:
                hint="暂未发现可识别的本地会话。"
        else:
            for item in (*self.catalog.items,*self.manual_items):
                self.insert(item)
            hint=("已恢复原项目的勾选。取消勾选只影响本次操作，停止采集请到「项目绑定」解绑。" if self.saved_roots else
                  "点击项目名称即可勾选。没有项目的对话请切换到「按会话」。" if self.entries else "暂未找到项目，请手动添加或按会话接入。")
        for i,(state,pid) in enumerate(self.drafts.get(single,())):
            self.table.item(i,0).setCheckState(state)
            option=self.table.cellWidget(i,3)
            option.setCurrentIndex(option.findData(pid))
        self.table.blockSignals(False)
        self.table.scrollToTop()
        if self.retire:
            hint="请选择一个新位置，归入原来的项目。不会迁移原目录的分享授权。"
        self.message.setText(hint+(f" 略过 {self.catalog.skipped} 条重复或无法核实的记录。" if self.catalog.skipped else ""))
        self.count()

    def insert_session(self,candidate):
        src=candidate.stream
        i=len(self.entries)
        self.entries.append(candidate)
        self.table.insertRow(i)
        title=QTableWidgetItem(candidate.name)
        title.setToolTip(candidate.name+"\n"+src.thread+"\n"+(src.directory or "无工作目录"))
        restored=src.thread in self.singles or (src.thread in self.picked and self.covered(candidate))
        title.setCheckState(Qt.Checked if restored else Qt.Unchecked)
        self.table.setItem(i,0,title)
        self.table.setItem(i,1,QTableWidgetItem(stamp(candidate.updated)))
        existing=self.covered(candidate)
        status=("已接入" if src.thread in self.singles else "随项目") if existing else ("已归档" if src.archived else "本地")
        self.table.setItem(i,2,QTableWidgetItem(status))
        options=combo({"":"新建独立项目",**self.names})
        if existing:
            options.setCurrentIndex(options.findData(existing))
            options.setEnabled(False)
            options.setToolTip("沿用已有归属。点击左侧会话名称可选中或取消。")
        self.table.setCellWidget(i,3,options)
        options.activated.connect(lambda *_:title.setCheckState(Qt.Checked))

    def insert(self,candidate,selected=False):
        root=candidate.root
        if any(root==x.root for x in self.entries):
            return
        i=len(self.entries)
        self.entries.append(candidate)
        self.table.insertRow(i)
        label_text=root.name+"   ·   "+root.parent.name
        item=QTableWidgetItem(label_text)
        item.setToolTip(str(root))
        item.setCheckState(Qt.Checked if selected or (not self.retire and root in self.saved_roots) else Qt.Unchecked)
        self.table.setItem(i,0,item)
        self.table.setItem(i,1,QTableWidgetItem(stamp(candidate.updated)))
        self.table.setItem(i,2,QTableWidgetItem(str(len(candidate.sessions))))
        existing=self.targets.get(root)
        options=combo({"":"新建独立项目",**self.names})
        if self.retire:
            options.setCurrentIndex(options.findData(self.retire["project"]))
            options.setEnabled(False)
            if existing and existing!=self.retire["project"]:
                item.setFlags(Qt.NoItemFlags)
        elif existing:
            options.setCurrentIndex(options.findData(existing))
            options.setEnabled(False)
        elif root.name.casefold() in {name.casefold() for name in self.names.values()}:
            options.setItemText(0,"同名 · 新建独立项目")
        self.table.setCellWidget(i,3,options)
        options.activated.connect(lambda *_:item.setCheckState(Qt.Checked))

    def click_info(self,i,column):
        if column in (1,2):
            item=self.table.item(i,0)
            if item.flags() & Qt.ItemIsEnabled:
                item.setCheckState(Qt.Unchecked if item.checkState()==Qt.Checked else Qt.Checked)

    def count(self,*_):
        total=sum(self.table.item(i,0).checkState()==Qt.Checked for i in range(len(self.entries)))
        self.summary.setText(f"已选 {total} 项")
        bound=sum(bool(self.covered(c)) and self.table.item(i,0).checkState()==Qt.Checked
                  for i,c in enumerate(self.entries)) if self.single else 0
        self.quick_history.setVisible(bool(bound and self.setup.capture.config["enabled"]))
        self.quick_history.setText(f"直接补录所选的 {bound} 个已接入会话")
        ready=total==1 if self.retire else bool(total)
        self.future.setEnabled(bool(total))
        if not total:
            self.future.setChecked(False)
        self.next.setText("下一步" if ready else ("请只选一项" if total else "请先勾选一项"))
        self.next.setEnabled(ready)
        return ready

    def filter(self,*_):
        for i,c in enumerate(self.entries):
            value=c.root.name if c.root else "未归项目"
            if self.single:
                value+=" "+c.name+" "+c.stream.thread
            self.table.setRowHidden(i,(self.single and self.no_folder.isChecked() and c.root is not None)
                                    or self.find.text().casefold() not in value.casefold())

    def add(self):
        path=QFileDialog.getExistingDirectory(self,"添加项目")
        if path:
            self.find.clear()
            loc=locate_project(path,self.source,self.targets)
            if all(x.root!=loc.root for x in self.entries):
                self.manual_items.append(Candidate(loc,0,()))
                self.insert(self.manual_items[-1],True)
            i=next(i for i,c in enumerate(self.entries) if c.root==loc.root)
            self.table.item(i,0).setCheckState(Qt.Checked)
            self.table.scrollToItem(self.table.item(i,0))

    def history_option(self,plan):
        expanded=self.setup.with_history(plan,self.catalog)
        count=len(expanded.history)
        self.include_history.setEnabled(count>0)
        self.include_history.setText(f"同时采集历史对话（{count} 个会话）")
        include=count>0 and self.include_history.isChecked()
        self.next.setText("确认接入并采集历史" if include else "确认并启用")
        self.history_hint.setText(
            "本次选择中没有可补录的历史会话。" if not count else
            "确认后自动补录所选范围的全部历史，跳过重复内容。保留已有授权，不新增分享权限。" if include else
            "不勾选时只采集新轮次。勾选后自动补录本次所选会话的全部历史，无需再次选择。")
        return expanded if include else plan

    def preview(self,*_):
        self.plan=None
        self.next.setEnabled(False)
        if self.single:
            choices=[(c.stream,self.table.cellWidget(i,3).currentData()) for i,c in enumerate(self.entries)
                     if self.table.item(i,0).checkState()==Qt.Checked]
            lines=["只接入以下会话，不增加目录或分享权限。"]
            try:
                self.plan=self.history_option(self.setup.prepare_threads(self.source,choices))
                if self.setup.capture.config["paused"] and Path(self.source)==Path(self.setup.capture.config["home"]):
                    lines.append("将同时恢复原有采集范围，暂停期间不补采。")
                titles={c.stream.thread:c.name for c in self.entries}
                retained={c.stream.thread for c in self.entries if self.covered(c)}
                for src,pid in choices:
                    lines.append(("沿用 · " if src.thread in retained else "新增 · ")+titles[src.thread]+"  →  "+(self.names[pid] if pid else "新建独立项目"))
                self.next.setEnabled(True)
            except ValueError as e:
                lines.append(str(e))
            self.review.setPlainText("\n".join(lines))
            return
        choices=[(c.location,self.table.cellWidget(i,3).currentData()) for i,c in enumerate(self.entries)
                 if self.table.item(i,0).checkState()==Qt.Checked]
        lines=[f"{loc.root.name}  →  "+(self.names[pid] if pid else "新建项目")+
               ("   ·   Git 工作树" if loc.common else "   ·   文件夹")+"\n"+str(loc.root) for loc,pid in choices]
        try:
            plan=self.setup.prepare(self.source,choices,self.inject.isChecked(),self.follow.isChecked(),self.future.isChecked(),self.retire)
            if self.setup.capture.config["paused"] and Path(self.source)==Path(self.setup.capture.config["home"]):
                lines.insert(0,"将同时恢复原有采集范围，暂停期间不补采。")
            if self.retire:
                lines.insert(0,"移除旧绑定及对应来源许可，保留档案。旧位置  "+self.retire["root"])
            if plan.auto:
                lines.append("允许自动归档所选目录下的新 Git 仓库。")
            if self.inject.isChecked():
                lines.append("已连接目录沿用原许可。新增连接 "+str(len(plan.hooks))+" 个。")
            for _,hook in plan.hooks:
                lines.append("新增 SessionStart、UserPromptSubmit  ·  "+hook["path"])
            if plan.hooks:
                lines.append("钩子命令包含本机程序路径，可能随项目入库。")
            if plan.follow:
                lines.extend([plan.follow.desktop,self.setup.life.platform.command])
            self.plan=self.history_option(plan)
            self.next.setEnabled(True)
        except (ValueError,OSError) as e:
            lines.append(str(e) if isinstance(e,ValueError) else "位置已改变，请重新检测。")
        self.review.setPlainText("\n".join(lines))


class History(Sheet):
    def __init__(self,owner,preferred=None,threads=()):
        super().__init__(owner.window,"补录历史会话",720,525)
        self.owner=owner
        self.service=owner.service
        self.rows=history(self.service)
        names=owner.window.store.projects()
        self.pick=combo({"":"全部已绑定项目",**{p:names[p] for _,p,_ in self.rows}})
        self.area.addLayout(row(label("所属项目"),(self.pick,1)))
        self.area.addWidget(label("选择记录后按完整轮次补录。时间是文件最近活动时间，内容在确认后才读取。",13,wrap=True))
        self.list=QListWidget()
        self.list.setItemDelegate(CheckRow(self.list))
        self.area.addWidget(self.list,1)
        selected={(src.thread,src.identity,src.directory) for src,_ in threads}
        for ts,p,s in self.rows:
            item=QListWidgetItem(f"{names[p]}    ·    {stamp(ts)}    ·    "+
                ("已归档" if s.archived else "本地")+"    ·    "+s.thread[-8:],self.list)
            item.setToolTip(s.path)
            item.setCheckState(Qt.Checked if (s.thread,s.identity,s.directory) in selected else Qt.Unchecked)
        self.pick.currentIndexChanged.connect(self.filter)
        self.pick.setCurrentIndex(0 if selected else max(0,self.pick.findData(preferred or "")))
        self.all_time=QCheckBox("补录所选会话的全部历史")
        self.all_time.setChecked(True)
        self.area.addWidget(self.all_time)
        from PySide6.QtCore import QDateTime
        from PySide6.QtWidgets import QDateTimeEdit
        self.start=QDateTimeEdit(QDateTime.currentDateTime().addDays(-7))
        self.end=QDateTimeEdit(QDateTime.currentDateTime())
        for w in (self.start,self.end):
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd HH:mm")
            w.setEnabled(False)
            self.all_time.toggled.connect(w.setDisabled)
        self.area.addLayout(row((self.start,1),label("至"),(self.end,1)))
        self.info=label("" if self.rows else "暂无可补录的会话，请先确认项目绑定。",13,BLUE,wrap=True)
        self.area.addWidget(self.info)
        self.progress=QProgressBar()
        self.progress.hide()
        self.area.addWidget(self.progress)
        self.batch=HistoryBatch(self,owner,self.info,self.progress)
        self.batch.busy.connect(self.busy)
        self.apply=button("补录所选",lambda:self.save(True),role="primary")
        self.done_btn=button("关闭",self.reject)
        self.area.addLayout(row(None,self.done_btn,self.apply))
        self.apply.setEnabled(bool(self.rows))

    def filter(self,*_):
        pid=self.pick.currentData()
        for i,(_,p,_) in enumerate(self.rows):
            self.list.item(i).setHidden(bool(pid and pid!=p))

    def save(self,interactive=False):
        if self.batch.work is not None:
            return
        selected=[s for i,(_,p,s) in enumerate(self.rows)
                  if not self.list.item(i).isHidden() and self.list.item(i).checkState()==Qt.Checked]
        if not selected:
            raise ValueError("请勾选要补录的会话。")
        if not confirm(self,"补录历史",f"确认补录所选 {len(selected)} 个会话？只写入原绑定项目，沿用已有授权。"):
            return
        start,end=(0,self.service.clock()+1) if self.all_time.isChecked() else (
            self.start.dateTime().toSecsSinceEpoch(),self.end.dateTime().toSecsSinceEpoch()+1)
        if start>=end:
            raise ValueError("请检查补录的起止时间。")
        self.batch.start(selected,{src.thread:p for _,p,src in self.rows},start,end,interactive)

    def busy(self,running):
        self.done_btn.setText("停止并关闭" if running else "完成并关闭")
        for widget in (self.pick,self.all_time,self.list,self.apply):
            widget.setEnabled(not running)
        for widget in (self.start,self.end):
            widget.setEnabled(not running and not self.all_time.isChecked())


class HistoryBatch(QObject):
    """接入和手动补录共享同一套分步执行、进度和中止逻辑。"""
    busy=Signal(bool)

    def __init__(self,parent,owner,info,progress):
        super().__init__(parent)
        self.owner,self.service=owner,owner.service
        self.info,self.progress=info,progress
        self.runner=QTimer(self)
        self.runner.setSingleShot(True)
        self.runner.timeout.connect(self.step)
        self.work=None
        parent.finished.connect(self.stop)

    def start(self,selected,targets,start,end,interactive=True):
        if self.owner.importing:
            raise ValueError("已有补录正在进行。")
        self.targets=targets
        self.selected=selected
        self.before=self.service.saved_turns(selected)
        self.completed=0
        self.failed=[]
        self.owner.importing=True
        self.owner.reset()
        self.work=self.import_rows(start,end)
        self.busy.emit(True)
        self.progress.setRange(0,len(selected))
        self.progress.setValue(0)
        self.progress.show()
        self.info.setText(f"正在补录 0 / {len(selected)} 个会话…")
        if interactive:
            self.runner.start(0)
        else:
            while self.work is not None:
                self.step()

    def import_rows(self,start,end):
        index=self.service.history_index()
        for i,s in enumerate(self.selected,1):
            self.info.setText(f"正在补录第 {i} / {len(self.selected)} 个会话 · {s.thread[-8:]}")
            try:
                yield from self.service.backfill_steps(s.path,start,end,expected=s,project=self.targets[s.thread],index=index)
                self.completed+=1
            except ERRORS as e:
                reason=str(e) if isinstance(e,ValueError) else "来源或档案暂时不可用"
                self.failed.append(s.thread[-8:]+" · "+reason)
            self.progress.setValue(i)
            yield

    def step(self):
        if self.work is None:
            return
        until=time.monotonic()+.025
        try:
            while time.monotonic()<until:
                next(self.work)
        except StopIteration:
            self.finish("部分未完成" if self.failed else "完成")
        except Exception:
            self.finish("中断，请核对来源")
        else:
            self.runner.start(1)

    def stop(self,*_):
        if self.work is not None:
            self.finish("已停止")

    def finish(self,state):
        self.runner.stop()
        work,self.work=self.work,None
        try:
            work.close()
            added=max(0,self.service.saved_turns(self.selected)-self.before)
            result=f"历史补录{state} · 核对成功 {self.completed} / {len(self.selected)} 个会话 · 净新增 {added} 轮"
            if self.failed:
                result+=" · "+self.failed[0]
            elif not added:
                result+="（无新增内容，重复记录已跳过）"
            self.info.setToolTip("\n".join(self.failed))
            self.owner.history_result=result
            self.info.setText(result)
        finally:
            self.owner.importing=False
            self.owner.reset()
            self.busy.emit(False)
