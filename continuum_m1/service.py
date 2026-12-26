"""记忆用例与交付复核。仓储和输出端均由启动侧提供。"""
from dataclasses import replace
from datetime import date
from threading import RLock

from .domain import Claim, RISK, extract, resolve, trace, valid_day, canonical
from .parser import SECRET
from .retrieval import Item, Preview, compose


class Workspace:
    def __init__(self, repo, clock=date.today, search=None):
        self.freshness = None
        self.search = search
        self.repo, self.clock = repo, clock
        self.selected = {}
        self.branch_epoch = {}
        self.lock = RLock()
        self.latest = None

    def branch(self,pid):
        return self.selected.get(pid) or self.repo.main(pid)

    def switch(self,pid,branch):
        if branch not in self.repo.branches(pid):
            raise ValueError("分支不属于当前项目。")
        if branch!=self.branch(pid):
            self.branch_epoch[pid]=self.branch_epoch.get(pid,0)+1
        self.selected[pid] = branch
        self.latest = None

    def imported(self,pid,sid,batch,organize,branch=None):
        branch = branch or self.branch(pid)
        rows = self.repo.batch_messages(pid,batch)
        if not self.repo.readable(pid,sid):
            raise ValueError("本人操作是独立来源，请另建会话。")
        if any(r["ordinal"]==1 and not r["prior"] for r in rows):
            self.repo.bind(pid,sid,branch)
        if self.repo.route(pid,sid) != branch:
            raise ValueError("该来源属于其他分支，请新建会话或切回来源分支。")
        for r in rows:
            self.repo.screen_message(pid,r["id"])
            if r["prior"]:
                self.repo.supersede_source(pid,r["prior"])
        if organize:
            for origin,pending in self.repo.queued(pid):
                self._process(pid,origin,pending)
        self.latest = None

    def _process(self,pid,sid,batch):
        branch = self.repo.route(pid,sid)
        for r in self.repo.batch_messages(pid,batch):
            if not r["current"] or r["pending"] or r["role"] not in ("user","assistant"):
                continue
            body = self.repo.body(r)
            if (SECRET.search(body) or "项目背景资料，仅用于理解现状" in body or
                    "本次任务" in body and "可核实的项目背景" in body):
                continue
            prior = self.repo.adjacent(pid,sid,r["ordinal"])
            for claim in extract(body,r["role"],prior):
                if not self.repo.blocked_claim(pid,r["id"],claim):
                    self.repo.insert(pid,branch,r["id"],claim)
        self.repo.finish(pid,batch)

    def recover(self,pid):
        if self.repo.readonly():
            raise ValueError("资料库只读，整理和交接暂不可用。")
        pending = self.repo.queued(pid)
        missing = self.repo.unscreened(pid)
        if pending or missing:
            with self.repo.write(pid):
                for mid in missing:
                    self.repo.screen_message(pid,mid)
                for sid,batch in pending:
                    self._process(pid,sid,batch)

    def snapshot(self,pid):
        self.recover(pid)
        rows = self.repo.rows(pid,self.branch(pid))
        states,_ = resolve(rows.values(),self.clock().isoformat())
        for key,r in rows.items():
            if states[key] == "active" and not trace(rows,key):
                states[key] = "missing"
        return rows,states

    def local(self,pid,include_hidden=False):
        rows,states = self.snapshot(pid)
        result = []
        for key,row in rows.items():
            if row["payload"] is None or (row["hidden"] and not include_hidden):
                continue
            result.append(Item(key,self.repo.claim(row),states[key],self.repo.ref(row),trace(rows,key)))
        return result

    def locate(self,pid,key):
        row = self.repo.rows(pid,self.branch(pid)).get(key)
        if not row or not row["message"] or not row["payload"]:
            raise ValueError("原始依据已不可用。")
        return row["message"],row["start_cp"],row["end_cp"]

    def fork(self,pid,name,mid):
        rows,states = self.snapshot(pid)
        anchor = self.repo.source(pid,mid)
        if not anchor["current"] or (self.repo.route(pid,anchor["session"])!=self.branch(pid)
                and not any(r["message"]==mid for r in rows.values())):
            raise ValueError("请在当前分支选择有效的分叉点。")
        # 按分叉时的原始记录位置截取基线，同批内不带入分叉点后的新决定。
        base = [r for r in rows.values() if r["created_revision"]<anchor["created_revision"]
                or (r["created_revision"]==anchor["created_revision"] and
                    r["session"]==anchor["session"] and r["ordinal"]<=anchor["ordinal"])]
        effective,_ = resolve(base,self.clock().isoformat())
        members = set()
        for r in base:
            if effective[r["id"]] in ("active","disputed","pending"):
                members.update(trace(rows,r["id"]))
        with self.repo.write(pid):
            branch = self.repo.fork(pid,self.branch(pid),name,mid,members)
        self.switch(pid,branch)
        return branch

    def decide(self,pid,key,value,*,target="",message="",start=0,end=0,condition="",
               starts="",ends="",op="correct",expected=None):
        rows,states = self.snapshot(pid)
        if op not in ("correct","revoke","undo"):
            raise ValueError("不支持此操作。")
        key = canonical(key)
        value,condition = value.strip(),condition.strip()
        formats = [key,value,condition]
        if any(SECRET.search(v) or RISK.search(v) or "\n" in v for v in formats):
            raise ValueError("请移除敏感内容或指令。")
        if not key or (not value and op=="correct") or len(key)>60 or len(value)>220 or len(condition)>60:
            raise ValueError("请填写对象和简明的值。对象及条件最多 60 字，值最多 220 字。")
        starts,ends = valid_day(starts),valid_day(ends)
        if starts and ends and ends < starts:
            raise ValueError("结束日期不能早于开始日期。")
        if target:
            if target not in rows or rows[target]["removed"] or not rows[target]["payload"]:
                raise ValueError("选中的记录已失效。")
            prior = self.repo.claim(rows[target])
            if op=="undo" and (prior.op!="correct" or states[target]=="undone"
                              or rows[target]["branch"]!=self.branch(pid)):
                raise ValueError("只能撤销当前分支尚未撤销的本人纠正。")
            if op in ("revoke","undo"):
                key,condition = prior.key,prior.condition
                value = "撤销纠正" if op=="undo" else ""
        elif op!="correct":
            raise ValueError("请选择一条已有记录。")
        with self.repo.write(pid,expected):
            dependency = target if op=="correct" else ""
            if message:
                row = self.repo.source(pid,message)
                body = self.repo.body(row)
                if not row["current"] or not 0 <= start < end <= len(body) or self.repo.route(pid,row["session"])!=self.branch(pid):
                    raise ValueError("请在当前分支重新选择原文。")
                quote = Claim("依据","选区","question",start=start,end=end)
                dependency = self.repo.insert(pid,self.branch(pid),message,quote)
            claim = Claim(key,value,"undo" if op=="undo" else "decision",op,condition,
                          starts=starts,ends=ends,dependency=dependency,target=target)
            new = self.repo.record_action(pid,self.branch(pid),claim)
            self.repo.screen_message(pid,self.repo.rows(pid,self.branch(pid))[new]["message"])
        self.latest = None
        return new

    def hide(self,pid,key,flag):
        if key not in self.repo.rows(pid,self.branch(pid)):
            raise ValueError("记忆不在当前分支。")
        with self.repo.write(pid):
            self.repo.hidden(pid,key,flag)

    def permitted_items(self,pid,recipient,task,topic="",action="copy"):
        """先归约全局匿名状态，再筛选每项依赖的全部片段，最后才解开入选载荷。"""
        rows,states = self.snapshot(pid)
        allowed = self.repo.allowed(pid,recipient,action)
        if SECRET.search(task) or RISK.search(task) or self.repo.unsafe_task(pid,task,allowed):
            raise ValueError("任务可能包含私密内容或敏感指令，请删改后再生成。")
        spans = self.repo.spans(pid)
        chosen = self.repo.topic_members(pid,topic) if topic else set()
        from .policy import covered
        def access(row):
            return covered(row,spans,allowed)
        items, special, unknown = [],{},set()
        for key,r in rows.items():
            if states[key] not in ("active","superseded","revoked","expired") or r["removed"]:
                if r["condition_key"] and states[key] in ("disputed","missing","removed"):
                    unknown.add(r["slot"])
                continue
            path = trace(rows,key)
            if not path or not all(access(rows[x]) for x in path):
                if r["condition_key"] and states[key]=="active":
                    unknown.add(r["slot"])
                continue
            claim = self.repo.claim(r)
            if claim.condition:
                if claim.condition not in task:
                    continue
                if states[key]=="active":
                    special.setdefault(r["slot"],set()).add(r["variant"])
            items.append(Item(key,claim,states[key],self.repo.ref(r),path,bool(access(r) & chosen)))
        return [i for i in items if rows[i.id]["slot"] not in unknown and
                (rows[i.id]["slot"] not in special or
                 (i.claim.condition and len(special[rows[i.id]["slot"]])==1))]

    def generate(self,pid,recipient,task,limit=800,topic="",excluded=()):
        self.latest = None
        if self.freshness:
            self.freshness.check(pid)
        task = task.strip()
        if not task or len(task)>1600 or limit not in (800,1600):
            raise ValueError("请输入 1 到 1,600 字的任务，并选择交接长度。")
        items = self.permitted_items(pid,recipient,task,topic)
        body,entries,gaps,blocked = compose(task,items,limit,excluded,self.search,ordered=True)
        ids=tuple(i.primary for i in entries)
        if self.freshness:
            note=self.freshness.note(pid)
            if note:
                body=note+"\n"+body
                if len(body)>limit:
                    blocked=True
        self.latest = Preview(pid,self.branch(pid),recipient,self.repo.version(pid),task,limit,topic,
                              self.clock().isoformat(),body,ids,gaps,blocked,tuple(excluded),entries)
        return self.latest

    def release(self,preview,method,sink):
        with self.lock:
            if method not in ("copy","file") or self.latest is not preview or preview.blocked:
                raise ValueError("请先生成一份可交付的最新预览。")
            pid = preview.project
            if (preview.version!=self.repo.version(pid) or preview.day!=self.clock().isoformat()
                or preview.branch!=self.branch(pid) or self.repo.queued(pid)):
                self.latest = None
                raise ValueError("内容、时间或权限已变化，原预览失效。")
            with self.repo.write():
                current = self.generate(pid,preview.recipient,preview.task,preview.limit,preview.topic,preview.excluded)
                if current!=preview:
                    raise ValueError("依据或权限发生变化，请重新生成。")
                self.latest = None
                token = self.repo.delivered(preview,method)
                sink(preview.body)
                return token

    def evidence(self,pid,mid):
        row = self.repo.source(pid,mid)
        return self.repo.body(row), {"user":"用户","assistant":"助手"}.get(row["role"],"其他")

    def sources(self,pid):
        return {sid:title for sid,title in self.repo.sessions(pid).items()
                if self.repo.route(pid,sid)==self.branch(pid) and self.repo.readable(pid,sid)}
