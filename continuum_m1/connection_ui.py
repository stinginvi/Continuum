"""连接、一次性授权及最近带入。界面只使用已登记的能力与应用服务。"""
from collections import Counter
from pathlib import Path
from .discovery import available_bindings
from datetime import datetime
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import (QCheckBox,QListWidget,QFileDialog,QLineEdit,QMessageBox,
                               QTableWidget,QTableWidgetItem,QHeaderView)
from .automatic import token
from .policy import Scope
from .widgets import (Sheet,checks,checked,combo,fill,label,button,panel,row,box,safe,BLUE)
from .workbench import confirm

REASONS={"source_gap":"采集未核对，已跳过","unconfirmed":"已生成，送达未确认","returned":"钩子已输出","changed":"项目、授权或版本变化",
         "unrelated":"未命中明确任务","ambiguous":"多个目标不明确","excluded":"请求排除或隐私限制",
         "warming":"等待索引","invalid":"首句信息不完整","incomplete":"必要约束不完整",
         "too_long":"必要背景超长","timeout":"请求已超时"}


class Connection(Sheet):
    def __init__(self,window):
        super().__init__(window,"连接新会话",760,675)
        self.service=window.automation
        self.window=window
        self.pid=window.pid
        self.store=window.store
        self.plan=None
        self.version=self.store.version(self.pid)
        self.branch=window.work.branch(self.pid)
        self.existing={cid:link for cid,link in self.service.connections.items() if link["project"]==self.pid}
        self.adapter=combo({k:a.profile.title for k,a in self.service.adapters.items()})
        choices={k:v["manifest"]["root"] for k,v in self.existing.items()}
        self.connection=combo({**choices,"":"新建目录连接"})
        self.area.addLayout(row(self.adapter,(self.connection,1)))
        self.directory=QLineEdit()
        self.directory.setReadOnly(True)
        self.directory.setPlaceholderText("选择已知的本机项目目录")
        self.browse=button("手动选择",self.choose)
        self.matched=combo({})
        self.matched.currentIndexChanged.connect(safe(self,self.use_match))
        self.area.addLayout(row((self.matched,1),self.browse))
        self.scope_label=label("",13,BLUE,wrap=True)
        self.switch=button("",self.toggle)
        self.area.addLayout(row((self.scope_label,1),self.switch))
        self.watch=QTimer(self)
        self.watch.timeout.connect(self.sync)
        self.watch.start(100)
        self.finished.connect(lambda *_:self.watch.stop())
        self.area.addLayout(row((label("来源会话  ·  仅所选来源",bold=True),1),
                                (label("允许分类  ·  多标签需全部满足",bold=True),1)))
        self.sources=checks(self.store.sessions(self.pid))
        self.cats=checks(self.store.labels(self.pid,"category"))
        self.area.addLayout(row((self.sources,1),(self.cats,1)))
        self.future=QCheckBox("允许所选会话以后追加的合格摘要，不含新会话或新分类")
        self.area.addWidget(self.future)
        self.bound=QCheckBox("另外允许此绑定目录自授权后采集的工作摘要，含新会话，不含其他目录或分类")
        self.area.addWidget(self.bound)
        self.bound.toggled.connect(safe(self,self.update_scope))
        self.summary=label("",13,BLUE,wrap=True)
        self.area.addWidget(self.summary)
        self.detail=label("",13,wrap=True)
        self.area.addWidget(self.detail)
        self.area.addWidget(label("新会话首句发送匹配摘要，原句默认关闭。修改摘要许可后需重新授权原句。已发送的内容无法收回。"
                                  "请本人在客户端设置 → Hooks 审查两项命令。采集需单独授权。",13,wrap=True))
        self.drop=button("断开此连接",self.disconnect)
        self.apply=button("连接并开启",self.save,role="primary")
        self.capture=button("采集设置",lambda:window.capture_ui.settings()) if getattr(window,"capture_ui",None) else None
        self.raw=button("原句权限",self.configure_raw)
        self.area.addLayout(row(self.drop,self.capture,self.raw,None,button("取消",self.reject),self.apply))
        self.connection.currentIndexChanged.connect(safe(self,self.load))
        for w in (self.sources,self.cats):
            w.itemChanged.connect(safe(self,self.update_scope))
        self.load()

    def configure_raw(self):
        link=self.existing.get(self.connection.currentData())
        if link:
            RawAccess(self.window,link).exec()
            self.version=self.store.version(self.pid)
            self.load()

    def use_match(self):
        if self.matched.currentData():
            self.prepare(self.matched.currentData())
        else:
            self.plan=None
            self.directory.clear()
            self.detail.setText("请选择项目或手动指定目录。")
            self.update_scope()

    def load(self):
        link=self.existing.get(self.connection.currentData())
        self.plan=None
        self.drop.setEnabled(bool(link))
        self.raw.setEnabled(bool(link))
        exp=self.service.expansion
        self.raw.setText("原句权限 · "+("已授权" if link and exp.raw.scope(link).enabled else "关闭"))
        self.browse.setEnabled(not link)
        self.adapter.setEnabled(not link)
        self.directory.setText(link["manifest"]["root"] if link else "")
        self.title_text=self.store.projects()[self.pid]+"   /   "+self.window.work.repo.branches(self.pid)[link["branch"] if link else self.branch]
        self.sync(force=True)
        categories=self.store.labels(self.pid,"category")
        defaults={k for k,v in categories.items() if v=="工作"}
        names=self.store.sessions(self.pid)
        selected=self.window.sessions.currentData()
        preselection={selected} if selected in names else set(names) if len(names)==1 else set()
        auth=(self.store.scope(self.pid,link["recipient"],"auto") if link else Scope(preselection,defaults))
        for w,keys in ((self.sources,auth.sessions),(self.cats,auth.categories)):
            w.blockSignals(True)
            for i in range(w.count()):
                item=w.item(i)
                item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in keys else Qt.Unchecked)
            w.blockSignals(False)
        self.future.setChecked(auth.future)
        self.bound.setChecked(bool(auth.binding))
        self.apply.setText("更新许可" if link else "连接并开启")
        self.detail.setText(("当前项目配置   "+link["manifest"]["path"]) if link else
                            "请选择目录。将合并两条项目钩子，本机可执行文件路径可能随项目入库。")
        used={Path(b["manifest"]["root"]) for b in self.service.connections.values()}
        candidates={str(p):p.name+"   ·   "+p.parent.name for p in
                    available_bindings(self.window.work.freshness,self.pid) if p not in used}
        self.matched.setVisible(not link)
        if not link:
            fill(self.matched,{"":"复用已采集的项目" if candidates else "未发现可用绑定，请手动选择",**candidates})
            for j,path in enumerate(candidates,1):
                self.matched.setItemData(j,path,Qt.ToolTipRole)
            if len(candidates)==1:
                self.matched.setCurrentIndex(1)
        self.update_scope()

    def sync(self,force=False):
        state=self.service.links.state()
        if not force and state["revision"]==self.revision:
            return
        self.revision=state["revision"]
        self.switch.setVisible(bool(self.service.connections))
        self.switch.setText("全部暂停" if state["enabled"] else "全部恢复")
        cid=self.connection.currentData()
        self.scope_label.setText(self.title_text+"   ·   "+(self.service.status(self.pid,cid) if cid else "只绑定此目录"))

    def toggle(self):
        self.service.control("toggle",self.revision)
        self.sync()

    def choose(self):
        path=QFileDialog.getExistingDirectory(self,"选择要连接的项目目录")
        if path:
            self.matched.setCurrentIndex(0)
            self.prepare(path)
            self.matched.setItemText(0,Path(path).name+"   ·   手动选择")

    def prepare(self,path):
        self.plan=None
        self.bound.setChecked(False)
        self.directory.clear()
        self.update_scope()
        adapter=self.service.adapters[self.adapter.currentData()]
        self.plan=adapter.inspect(path,token())
        self.directory.setText(path)
        self.directory.setToolTip(path)
        self.detail.setText(("合并到 " if self.plan["original"] else "新建 ")+self.plan["path"]+
            "\n新增 SessionStart、UserPromptSubmit，调用 "+str(adapter.exe)+"。本机路径可能随项目入库。")
        self.update_scope()

    def update_scope(self):
        sources,categories=checked(self.sources),checked(self.cats)
        counts=self.window.automation.links.counts(self.pid,sources,categories)
        parts="   ".join(f"{name} {counts.get(key,0)}" for key,name in self.store.labels(self.pid,"category").items())
        self.summary.setText(f"已选 {len(sources)} 个来源、{len(categories)} 个分类   ·   合格片段 {counts['all']}   /   "+parts)
        link=self.existing.get(self.connection.currentData())
        bid=self.service.links.binding_at(self.pid,self.directory.text())
        work=any(v=="工作" and k in categories for k,v in self.store.labels(self.pid,"category").items())
        main=self.window.work.repo.main(self.pid)==(link["branch"] if link else self.branch)
        self.bound.setVisible(bool(bid and main))
        self.bound.setEnabled(work)
        self.binding=bid if work and main and self.bound.isChecked() else ""
        self.apply.setEnabled(bool(self.service.alive and (sources or self.binding) and categories and
                                   (self.plan or link and link["phase"]=="active")))

    def save(self):
        scope=Scope(checked(self.sources),checked(self.cats),self.future.isChecked(),True,self.binding)
        cid=self.connection.currentData()
        if cid:
            self.service.update(cid,scope,self.version)
        else:
            self.service.connect(self.pid,self.branch,self.adapter.currentData(),self.plan,scope,self.version)
        self.accept()

    def disconnect(self):
        if confirm(self,"断开连接","撤销此目录的自动许可并移除本程序登记的钩子？档案与手动许可将保留。"):
            self.service.disconnect(self.connection.currentData())
            self.accept()


class RawAccess(Sheet):
    def __init__(self,window,link):
        super().__init__(window,"原句权限",730,520)
        self.link=link
        self.expansion=window.automation.expansion
        pid=link["project"]
        self.version=window.store.version(pid)
        self.area.addWidget(label(window.store.projects()[pid]+" / "+window.work.repo.branches(pid)[link["branch"]]+
                                  "    ·    "+link["adapter"]+"    ·    "+link["manifest"]["root"],14,BLUE,True,True))
        self.allow=QCheckBox("允许本连接按本次摘要编号查看直接原句")
        scope=self.expansion.raw.scope(link)
        supported=self.expansion.supported(link)
        self.allow.setChecked(scope.enabled and supported)
        self.allow.setEnabled(supported)
        self.area.addWidget(self.allow)
        self.area.addWidget(label("仅当前来源及分类，未来追加不继承。24 小时内最多 4 次，合计 2,400 字，单次不超过 1,200 字。原句会交给模型服务，已发出的内容无法撤回。",13,wrap=True))
        if supported:
            self.area.addWidget(label("启用后将在项目 .codex/config.toml 中登记原句工具和本机路径，不覆盖现有文件。仍需在客户端完成审批。",13,wrap=True))
        if not supported:
            self.area.addWidget(label("此客户端尚未通过会话身份验证，原文外发已关闭。可在「最近带入」按编号本地定位。",14,"#92450b",True,True))
        self.area.addLayout(row((label("来源会话"),1),(label("允许分类"),1)))
        self.sources=checks(window.store.sessions(pid),scope.sessions)
        self.cats=checks(window.store.labels(pid,"category"),scope.categories)
        self.area.addLayout(row((self.sources,1),(self.cats,1)))
        for w in (self.sources,self.cats):
            w.setEnabled(self.allow.isChecked())
            self.allow.toggled.connect(w.setEnabled)
        self.actions("保存原句权限" if supported else "撤销已有许可",self.save)
        self.apply.setEnabled(supported or scope.enabled)

    def save(self):
        scope=Scope(checked(self.sources),checked(self.cats),False,True) if self.allow.isChecked() else Scope()
        self.expansion.grant(self.link["id"],scope,self.version)
        self.accept()


class Recent(Sheet):
    def __init__(self,window):
        super().__init__(window,"最近带入",830,560)
        self.window=window
        self.service=window.automation
        self.pid=window.pid
        self.jump=None
        self.area.addWidget(label("最近 200 条，最多保留 90 天。钩子输出不代表模型已阅读。停止查看只能阻止后续请求。",13,wrap=True))
        self.summary=label("",13,BLUE,wrap=True)
        self.area.addWidget(self.summary)
        self.table=QTableWidget(0,7)
        self.table.setHorizontalHeaderLabels(["本机时间","分支","结果","依据","字数","耗时","内容 / 授权版本"])
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        self.table.setColumnWidth(0,144)
        self.table.setColumnWidth(1,85)
        self.table.setColumnWidth(6,132)
        for i in (3,4,5):
            self.table.setColumnWidth(i,70)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.area.addWidget(self.table,1)
        self.refs=label("",13,wrap=True)
        self.area.addWidget(self.refs)
        self.numbers=combo({})
        self.locator=button("本地定位原句",self.locate)
        self.stop=button("停止本次原文查看",self.revoke)
        self.area.addLayout(row((self.numbers,1),self.locator,self.stop))
        self.area.addLayout(row(button("清空本项目记录",self.clear),None,button("刷新",self.reload),
                                button("完成",self.accept,role="primary")))
        self.table.itemSelectionChanged.connect(safe(self,self.show_sources))
        self.reload()

    def reload(self):
        fill(self.numbers,{})
        self.locator.setEnabled(False)
        self.stop.setEnabled(False)
        self.rows=self.service.links.recent(self.pid)
        counts=Counter(REASONS.get(r["reason"],"已跳过") for r in self.rows)
        self.summary.setText(self.window.store.projects()[self.pid]+"   ·   "+str(len(self.rows))+" 条    "+
                             "    ".join(f"{k} {v}" for k,v in counts.items()))
        branches=self.window.work.repo.branches(self.pid)
        self.table.setRowCount(0)
        self.refs.setText("选择记录回查当前仍获准的依据。" if self.rows else "本项目暂无带入记录。")
        for i,r in enumerate(self.rows):
            self.table.insertRow(i)
            values=[datetime.fromtimestamp(r["utc"]).strftime("%m-%d %H:%M:%S"),branches.get(r["branch"],"—"),
                    REASONS.get(r["reason"],"已跳过"),r["count"],r["chars"],str(r["elapsed"])+" ms",
                    f'{r["revision"]} / {r["policy_revision"]}']
            for j,v in enumerate(values):
                self.table.setItem(i,j,QTableWidgetItem(str(v)))

    def show_sources(self):
        i=self.table.currentRow()
        if 0<=i<len(self.rows):
            token=self.rows[i]["id"]
            items=self.service.numbered(self.pid,token)
            fill(self.numbers,{item.id:f"〔{n}〕 {item.ref}  ·  {item.claim.key}" for n,item in items})
            self.locator.setEnabled(bool(items))
            ticket=self.service.expansion.tickets.get(token)
            self.stop.setEnabled(bool(ticket and ticket.digest))
            events=self.service.links.events(self.pid,token)
            titles={"submitted":"已提交","denied":"已拒绝","stopped":"已停止"}
            details="   ".join(f"〔{n or '—'}〕{titles.get(reason,'未知')} {chars} 字" for n,reason,chars in events)
            self.refs.setText(details or ("选择编号可在本机核对原句。尚无原文交付。" if items else "没有当前可核对的编号。"))

    def locate(self):
        key=self.numbers.currentData()
        i=self.table.currentRow()
        if i<0 or not any(item.id==key for _,item in self.service.numbered(self.pid,self.rows[i]["id"])):
            raise ValueError("来源或权限已经变化，请刷新。")
        self.jump=self.window.work.locate(self.pid,key)
        self.accept()

    def revoke(self):
        i=self.table.currentRow()
        if i>=0:
            self.service.expansion.stop(self.rows[i]["id"])
            self.show_sources()

    def clear(self):
        if confirm(self,"清除记录","同时停止本项目所有原文引用并清除本地带入记录，不会重置额度。"):
            self.service.links.clear(self.pid)
            self.reload()


class Controls:
    def __init__(self,window,service,area):
        self.window,self.service=window,service
        self.toggle=button("未连接",self.click,"shield")
        self.settings=button("连接设置",self.connect)
        self.recent=button("最近带入",self.activity)
        self.state=label("",13,BLUE,True)
        area.addLayout(row(self.toggle,self.state,None,self.recent,self.settings))
        self.card=panel()
        box(self.card,pad=12).addLayout(row((label("快速接入可自动找到项目。首句带入需单独授权。",13,wrap=True),1),
                                            button("暂不启用",self.dismiss),button("设置带入",self.connect,role="primary")))
        area.addWidget(self.card)
        self.timer=QTimer(window)
        self.timer.setInterval(900)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        service.on_change=self.refresh
        self.refresh()

    def dismiss(self):
        self.service.links.dismiss()
        self.refresh()

    def click(self):
        if not self.service.connections:
            self.connect()
        else:
            self.service.control("toggle",self.revision)
            self.refresh()

    def connect(self):
        if not self.window.pid and self.window.capture_ui and self.window.capture_ui.setup:
            self.window.capture_ui.discover()
            return
        if not self.window.pid or (not self.window.sources and not self.window.work.freshness and
                not any(x["project"]==self.window.pid for x in self.service.connections.values())):
            QMessageBox.information(self.window,"先准备授权范围","请先创建项目并导入至少一份可授权资料。")
            return
        if Connection(self.window).exec():
            self.dismiss()

    def activity(self):
        self.window.open_sheet(Recent)

    def refresh(self):
        pid=self.window.pid
        state=self.service.links.state()
        self.revision=state["revision"]
        self.toggle.setText(("暂停首句上文" if state["enabled"] else "恢复首句上文") if self.service.connections else "连接首句上文")
        self.state.setText(self.service.status(pid) if self.service.alive else "服务不可用 · 手动交接可用")
        self.recent.setEnabled(bool(pid))
        self.settings.setEnabled(bool(pid))
        self.card.setVisible(bool(pid) and not state["dismissed"] and not self.service.connections)
