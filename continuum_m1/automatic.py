"""自动交接应用用例。所有对主库的操作和最终管道写出均在同一个事件队列上运行。"""
from dataclasses import replace
from .expansion import Expansion
import os
import re
import time
import uuid
from .contracts import Outcome
from .selection import Snapshot
from .parser import SECRET


def token():
    return uuid.uuid4().hex


class AutoInjectService:
    def __init__(self,links,workspace,adapters,gate,host=None):
        self.links,self.work,self.gate = links,workspace,gate
        self.adapters={a.profile.key:a for a in adapters if "first_prompt" in a.profile.capabilities}
        self.cache={}
        self.armed={}
        self.alive=False
        self.on_change=lambda:None
        self.connections=links.links()
        self.expansion=Expansion(self,host)
        self.rotate(links.state()["enabled"])
        self.links.prune()

    def rotate(self,enabled,expected=None):
        current=self.links.state()
        if expected is not None and current["revision"]!=expected:
            raise ValueError("开关状态已过期，请刷新。")
        self.gate.reset(token(),False)
        self.expansion.clear()
        self.armed.clear()
        self.cache.clear()
        state=self.links.set_state(enabled,current["revision"])
        self.gate.reset(state["generation"],enabled)
        self.on_change()
        return state

    def close(self):
        self.alive=False
        self.gate.pause()
        self.expansion.clear()
        self.armed.clear()
        self.cache.clear()

    def control(self,verb,expected=None):
        if verb not in ("status","on","off","toggle"):
            raise ValueError("未知的开关命令。")
        state=self.links.state()
        active=any(x["phase"]=="active" for x in self.connections.values())
        if verb!="status":
            if type(expected) is not int or expected!=state["revision"]:
                raise ValueError("开关版本已变化，请重试。")
            want=not state["enabled"] if verb=="toggle" else verb=="on"
            if want and not active:
                raise ValueError("请先在主窗口连接项目。")
            if want!=bool(state["enabled"]) or want and not self.gate.valid(state["generation"]):
                state=self.rotate(want,expected)
        return {"enabled":bool(state["enabled"]),"revision":state["revision"],
                "connected":active,"available":self.alive and self.gate.valid(state["generation"])}

    def connect(self,pid,branch,adapter_key,plan,scope,expected):
        if not self.alive:
            raise ValueError("连接服务未就绪。")
        adapter=self.adapters[adapter_key]
        if branch!=self.work.branch(pid) or not scope.enabled or not (scope.sessions or scope.binding) or not scope.categories:
            raise ValueError("请确认当前分支、来源和分类。")
        if any(os.path.normcase(x["manifest"]["root"])==os.path.normcase(plan["root"])
               for x in self.connections.values()):
            raise ValueError("此目录已绑定，请先解除原连接。")
        if adapter.inspect(plan["root"],plan["id"])!=plan:
            raise ValueError("安装文件或目录已变化，请重新预览。")
        staged=self.links.stage(pid,branch,adapter.profile,plan,scope,expected)
        self.connections=self.links.links()
        link=self.connections[plan["id"]]
        try:
            adapter.install(plan)
            if not adapter.verify(plan):
                raise ValueError("接入回读未通过。")
            self.links.grant(link,scope,staged)
            self.connections=self.links.links()
            self.rotate(True)
        except Exception:
            self.disconnect(link["id"])
            raise
        self.warm()
        return link["id"]

    def update(self,cid,scope,expected):
        link=self.connections[cid]
        if link["phase"]!="active" or not scope.enabled or not (scope.sessions or scope.binding) or not scope.categories:
            raise ValueError("请选择授权来源和分类，或直接断开。")
        self.links.grant(link,scope,expected)
        self.expansion.clear(link["project"])
        self.expansion.uninstall(link)
        self.rotate(self.links.state()["enabled"])
        self.warm()

    def disconnect(self,cid):
        link=self.connections[cid]
        self.gate.pause()
        self.cache.pop(cid,None)
        self.links.revoke(link)
        self.connections=self.links.links()
        remain=any(x["phase"]=="active" for x in self.connections.values())
        self.rotate(remain and self.links.state()["enabled"])
        try:
            self.expansion.uninstall(link)
            self.adapters[link["adapter"]].remove(link["manifest"])
        except Exception as exc:
            raise ValueError("已撤销许可，项目配置仍需核对。保留清单供重试。") from exc
        self.links.forget(link)
        self.connections=self.links.links()
        self.on_change()

    def version(self,link):
        pid=link["project"]
        return (*self.links.version(pid),self.work.branch(pid),self.work.clock().isoformat())

    def warm(self):
        if not self.links.state()["enabled"]:
            self.cache.clear()
            return
        for cid,link in self.connections.items():
            pid=link["project"]
            current=self.version(link)
            if link["phase"]!="active" or link["branch"]!=current[2]:
                self.cache.pop(cid,None)
                continue
            if self.cache.get(cid,(None,))[0]==current:
                continue
            self.cache.pop(cid,None)
            try:
                items=self.work.permitted_items(pid,link["recipient"],"",action="auto")
                rows,states=self.work.snapshot(pid)
                # 自动模式不猜本次任务是否符合特定条件。
                conditional={r["slot"] for r in rows.values() if r["condition_key"]}
                items=[x for x in items if rows[x.id]["slot"] not in conditional]
                blocked=self.links.guard(pid,link["recipient"])
                snapshot=Snapshot(items)
                self.cache[cid]=(self.version(link),snapshot,blocked)
            except (ValueError,OSError):
                continue

    def status(self,pid,root=None):
        links=[x for x in self.connections.values() if x["project"]==pid]
        if not self.connections:
            return "未连接"
        state=self.links.state()
        if not state["enabled"]:
            return "已暂停"
        if not self.alive or not self.gate.valid(state["generation"]):
            return "已开 · 服务不可用"
        if not links:
            return "已开 · 本项目未授权"
        def reason(link):
            cid=link["id"]
            if link["phase"]!="active":
                return "需清理"
            adapter=self.adapters.get(link["adapter"])
            if not adapter or not adapter.verify(link["manifest"]):
                return "配置已变化"
            if link["branch"]!=self.work.branch(pid):
                return "分支不匹配"
            if not link["verified"]:
                return "待信任或验证"
            if cid not in self.cache or self.cache[cid][0]!=self.version(link):
                return "等待整理"
            return "就绪" if self.cache[cid][1].facts else "等待可用记忆"
        reasons={reason(x) for x in links if root is None or x["id"]==root}
        return "已开 · "+(next(iter(reasons)) if len(reasons)==1 else "查看各连接")

    def allowed(self,link,cwd,epoch):
        cid=link["id"]
        adapter=self.adapters.get(link["adapter"])
        st=self.links.state()
        if not (self.alive and st["enabled"] and st["generation"]==epoch and self.gate.valid(epoch)):
            return False
        if link["phase"]!="active" or not adapter or not adapter.contains(link["manifest"],cwd):
            return False
        if not adapter.verify(link["manifest"]):
            if link["verified"]:
                self.links.mark(cid,False)
                link["verified"]=0
            return False
        # 嵌套目录只认最长且明确的绑定，不允许回退到父项目。
        matches=[x for x in self.connections.values() if x["adapter"]==link["adapter"]
                 and adapter.contains(x["manifest"],cwd)]
        return bool(matches and max(matches,key=lambda x:len(x["manifest"]["root"]))["id"]==cid
                    and link["branch"]==self.work.branch(link["project"]))

    def fresh(self,link,req):
        check=self.work.freshness
        if not check:
            return True
        try:
            check.check(link["project"],req,self.gate)
            return True
        except (ValueError,OSError):
            return False

    def handle(self,req,respond):
        """respond 在主线程作一次非阻塞写，禁止排队传出未经再验证的摘要。"""
        start=time.monotonic()
        if req.get("v")!=1 or not start<req.get("until",0)<=start+2:
            return respond({})
        link=self.connections.get(req.get("connection"))
        sid=req.get("sid","")
        if not link or not re.fullmatch("[0-9a-f]{64}",sid):
            return respond({})
        cid=link["id"]
        epoch,cwd=req.get("epoch"),req.get("cwd","")
        key=cid,sid
        if req["kind"]=="ack":
            return respond({"ok":self.expansion.ack(req["receipt"],cid,sid,epoch)})
        if req["kind"]=="start":
            self.armed={k:v for k,v in self.armed.items() if v[3]>start}
            if self.allowed(link,cwd,epoch):
                self.armed.setdefault(key,(epoch,self.version(link),os.path.normcase(cwd),start+86400))
                return respond({"ok":True})
            return respond({})
        ticket=self.armed.pop(key,None)
        if not ticket or req["kind"]!="submit":
            return respond({})
        version=self.version(link)
        prompt=req.get("prompt","")
        result=Outcome("changed")
        if (ticket[:3]==(epoch,version,os.path.normcase(cwd)) and start<ticket[3]
                and self.allowed(link,cwd,epoch)):
            if not link["verified"]:
                self.links.mark(cid,True)
                link["verified"]=1
            ready=self.cache.get(cid)
            if not ready or ready[0]!=version:
                result=Outcome("warming")
            elif not req.get("turn") or not isinstance(prompt,str) or not 0<len(prompt)<=4096:
                result=Outcome("invalid")
            elif SECRET.search(prompt) or self.links.sensitive(link["project"],prompt,ready[2]):
                result=Outcome("excluded")
            else:
                result=ready[1].choose(prompt)
                if result.text and not self.fresh(link,req):
                    result=Outcome("source_gap")
                if result.text and self.work.freshness:
                    note=self.work.freshness.note(link["project"])
                    if note:
                        text=note+"\n"+result.text
                        result=(replace(result,text=text) if len(text)<=800 and
                                len(text.encode())<=2000 else Outcome("too_long"))
        if time.monotonic()>=req["until"]:
            result=Outcome("timeout")
        ticket=None
        if result.text:
            try:
                result,ticket=self.expansion.prepare(link,req,result)
            except Exception:
                # 原文链路异常时仍可带入原摘要。
                pass
        receipt=self.links.record(link,sid,result,int((time.monotonic()-start)*1000))
        if result.text and self.allowed(link,cwd,epoch) and self.fresh(link,req) and self.version(link)==version and time.monotonic()<req["until"]:
            if ticket:
                self.expansion.register(ticket,receipt)
            try:
                return respond({"text":result.text,"receipt":receipt,"epoch":epoch})
            except Exception:
                self.expansion.stop(receipt)
                raise
        return respond({})

    def numbered(self,pid,record):
        available={i.id:i for i in self.evidence(pid,record)}
        return [(n,available[key]) for n,(key,path) in enumerate(self.links.numbered(pid,record),1)
                if key in available and all(k in available for k in path)]

    def evidence(self,pid,record):
        cid,ids=self.links.references(pid,record)
        link=self.connections.get(cid)
        cache=self.cache.get(cid)
        if not link or not cache or self.version(link)!=cache[0]:
            return []
        available={k for fact in cache[1].facts.values() for k in fact.ids}
        return [i for i in self.work.local(pid,True) if i.id in ids and i.id in available]
