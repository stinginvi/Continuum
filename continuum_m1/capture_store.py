"""采集持久化与归档事务。路径、线程标识、绑定细节和游标均使用本机保护。"""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile

from .parser import match_text
from .storage import uid


class CaptureStore:
    def __init__(self,store,profile):
        self.store,self.db,self.profile=store,store.db,profile
        self.digest=store.digest
        self.work=store.workspace

    def seal(self,obj):
        return self.store.seal(json.dumps(obj,ensure_ascii=False))

    def read(self,blob):
        return json.loads(self.store.text(blob))

    def preferences(self):
        row=self.db.execute("SELECT payload FROM capture_preferences WHERE id=1").fetchone()
        return self.read(row[0]) if row else dict(enabled=False,home="",roots=[],auto=True,since=0,paused=0)

    def configure(self,config):
        with self.store.write():
            self.db.execute("INSERT OR REPLACE INTO capture_preferences VALUES (1,?)",(self.seal(config),))
        self.work.latest=None

    def register(self,config,choices,retire=None,threads=()):
        """归档范围与归属一起提交。此处没有任何外发许可。"""
        home=config["home"]
        result=[]
        with self.store.write():
            if retire:
                if self.bindings().get(retire["id"])!=retire:
                    raise ValueError("待修复绑定已变化。")
                self.unbind(retire["id"])
            projects=self.store.projects()
            for loc,pid in choices:
                current=self.route(home,loc,False)
                if current and Path(current["root"])==loc.root:
                    if pid!=current["project"]:
                        raise ValueError("项目已有其他绑定，请刷新后核对。")
                    result.append(current)
                    continue
                if pid and pid not in projects:
                    raise ValueError("目标项目已变化，请重新选择。")
                result.append(self.bind(home,loc,pid or None))
            for src,pid in threads:
                if pid and pid not in projects:
                    raise ValueError("目标项目已变化，请重新选择。")
                result.append(self.bind(home,None,pid or None,stream=src))
            self.configure(config)
        return result

    def key(self,home,thread):
        return self.digest(self.profile.key,os.path.normcase(str(home)),thread)

    def bindings(self,home=None):
        result={}
        for row in self.db.execute("SELECT * FROM capture_binding"):
            info=self.read(row["details"])
            if home is None or Path(info["home"])==Path(home):
                result[row["id"]]=dict(info,id=row["id"],project=row["project"],state=row["state"])
        return result

    def bind(self,home,loc,pid=None,state="bound",stream=None):
        if stream:
            key=self.digest("single-session",self.profile.key,os.path.normcase(str(home)),stream.thread)
            info=dict(home=str(home),thread=stream.thread,identity=stream.identity,
                      directory=stream.directory,root="",common="",remote="")
            base="未归项目 · "+key.hex()[:8]
        else:
            root=str(loc.root)
            key=self.key(home,os.path.normcase(root))
            info=dict(home=str(home),root=root,common=loc.common,
                      remote=self.digest("remote",loc.remote).hex() if loc.remote else "")
            base=loc.root.name[:78]
        prev=self.db.execute("SELECT * FROM capture_binding WHERE root_key=?",(key,)).fetchone()
        if prev and prev["state"]=="bound":
            raise ValueError("请先解除已有绑定。")
        with self.store.write():
            if state=="bound" and not pid:
                name=base
                names={v.casefold() for v in self.store.projects().values()}
                suffix=2
                while name.casefold() in names:
                    name=f"{base} ({suffix})"
                    suffix+=1
                pid=self.store.create_project(name)
            bid=uid()
            if prev:
                self.db.execute("UPDATE capture_binding SET root_key=?,state='retired' WHERE id=?",
                                (self.digest(prev["id"]),prev["id"]))
            self.db.execute("INSERT INTO capture_binding VALUES(?,?,?,?,?)",
                            (bid,key,pid,state,self.seal(info)))
            if pid:
                with self.store.write(pid,policy=True):
                    self.db.execute("INSERT INTO binding VALUES (?,?,?,1,1)",(pid,bid,key))
        return self.bindings(home)[bid]

    def unbind(self,bid):
        item=self.bindings()[bid]
        pid=item["project"]
        with self.store.write(pid,policy=True):
            if pid:
                self.db.execute("UPDATE binding SET enabled=0,revision=revision+1,root_key=NULL WHERE id=?",(bid,))
                self.db.execute("DELETE FROM capture_grant WHERE project=? AND binding=?",(pid,bid))
                self.db.execute("""DELETE FROM grant_source WHERE project=? AND session IN
                    (SELECT id FROM session WHERE project=? AND binding=?)""",(pid,pid,bid))
            self.db.execute("UPDATE capture_binding SET state='ignored' WHERE id=?",(bid,))
        self.work.latest=None

    def route(self,home,loc,auto):
        links=[b for b in self.bindings(home).values() if not b.get("thread") and b["state"]!="retired"]
        exact=[b for b in links if Path(b["root"])==loc.root]
        remote=self.digest("remote",loc.remote).hex() if loc.remote else ""
        if exact:
            b=exact[0]
            if b["state"]!="bound":
                return None
            if b["common"]!=loc.common or b["remote"]!=remote:
                raise ValueError("仓库身份改变，请解绑后重新核对。")
            return b
        if not loc.common:
            parents=[b for b in links if loc.root.is_relative_to(Path(b["root"]))]
            if parents:
                item=max(parents,key=lambda x:len(x["root"]))
                if item["state"]=="bound" and item["common"]:
                    raise ValueError("已绑定仓库身份丢失。")
                return item if item["state"]=="bound" else None
            return None
        if not auto or loc.root.is_relative_to(Path(tempfile.gettempdir())):
            return None
        active=[b for b in links if b["state"]=="bound"]
        candidates={b["project"] for b in active if loc.common==b["common"] or remote and remote==b["remote"]}
        same_name=any(title.casefold()==loc.root.name.casefold() for title in self.store.projects().values())
        if len(candidates)>1 or not candidates and same_name:
            self.bind(home,loc,state="pending")
            return None
        return self.bind(home,loc,next(iter(candidates),None))

    def cursors(self):
        for r in self.db.execute("SELECT * FROM capture_cursor"):
            yield r["stream"],r["binding"],self.read(r["detail"])

    def saved_turns(self,keys):
        """只计入当前核对范围内实际生成导入批次、且没有被回退的轮次。"""
        if not keys:
            return 0
        totals=self.db.execute("""SELECT stream,count(*) FROM capture_turn
            WHERE batch IS NOT NULL AND state!='rolled_back' GROUP BY stream""")
        return sum(total for key,total in totals if key in keys)

    def save(self,key,binding,detail):
        self.db.execute("""INSERT INTO capture_cursor VALUES (?,?,?)
            ON CONFLICT(stream) DO UPDATE SET detail=excluded.detail,binding=excluded.binding""",
            (key,binding,self.seal(detail)))

    def put(self,key,binding,detail,turn=None,delivery=None):
        pid=binding["project"]
        with self.store.write():
            if turn and turn.state!="outside":
                self.archive(key,binding,detail,turn,delivery)
            self.save(key,binding["id"],detail)

    def archive(self,key,link,detail,turn,delivery):
        pid=link["project"]
        turn_key=self.digest(key.hex(),turn.key)
        fingerprint=self.digest([(m.role,m.body) for m in turn.messages],turn.state,turn.rollback)
        prior=self.db.execute("SELECT identity,state FROM capture_turn WHERE stream=? AND turn=?",
                              (key,turn_key)).fetchone()
        if prior:
            if prior[0]!=fingerprint:
                raise ValueError("同一轮次出现不同正文，需确认版本。")
            return
        sid=batch=None
        delta={}
        if turn.rollback:
            self.rollback(key,turn.rollback)
        elif turn.messages:
            row=self.db.execute("""SELECT s.id FROM capture_turn t JOIN session s
                ON t.project=s.project AND t.session=s.id WHERE t.stream=? AND s.binding=?
                ORDER BY t.rowid DESC LIMIT 1""",(key,link["id"])).fetchone()
            sid=row[0] if row else ""
            entries=[]
            for n,m in enumerate(turn.messages):
                body=self.digest("body",match_text(m.body))
                if self.db.execute("SELECT 1 FROM suppression WHERE kind='body' AND digest=?",(body,)).fetchone():
                    continue
                ref="T"+turn_key.hex()[:20]+"-"+str(n+1)
                entries.append(replace(m,ref=ref))
            if entries:
                category=next((k for k,v in self.store.labels(pid,"category").items() if v=="工作"),None)
                name=f"采集 {key.hex()[:8]} · {link['id'][:6]}"
                plan=self.store.preview(pid,sid,self.profile.title,name,entries,category)
                def imported(p,s,b,organize):
                    self.db.execute("UPDATE session SET binding=? WHERE project=? AND id=?",(link["id"],p,s))
                    self.db.execute("UPDATE message SET occurred=? WHERE project=? AND batch=?",(str(turn.started),p,b))
                    self.work.imported(p,s,b,organize,branch=self.work.repo.main(p))
                sid=self.store.imports.commit(plan,imported)
                if plan.changes:
                    batch=plan.request_id
                    delta=changes(self.store,pid,batch)
                    if delivery:
                        self.db.execute("INSERT INTO result_link VALUES(?,?,?)",(pid,batch,delivery))
        self.db.execute("INSERT INTO capture_turn VALUES(?,?,?,?,?,?,?,?,?)",
                        (key,turn_key,fingerprint,pid,sid,batch,turn.ended,turn.state,self.seal(delta)))
        detail["archived"]=max(turn.ended,detail.get("archived",0))
        if batch:
            detail["organized"]=max(turn.ended,detail.get("organized",0))
            detail["delta"]=delta

    def rollback(self,key,n):
        rows=list(self.db.execute("""SELECT rowid,project,batch FROM capture_turn
            WHERE stream=? AND state IN ('complete','cancelled','restricted') ORDER BY rowid DESC LIMIT ?""",
            (key,n)))
        if len(rows)!=n:
            raise ValueError("历史范围不足，无法核对回退。")
        for row,pid,batch in rows:
            with self.store.write(pid):
                if batch:
                    self.db.execute("""UPDATE memory SET removed='rollback' WHERE project=? AND
                        message IN (SELECT id FROM message WHERE project=? AND batch=?) AND removed IS NULL""",
                        (pid,pid,batch))
                    self.db.execute("UPDATE message SET current=0 WHERE project=? AND batch=?",(pid,batch))
                self.db.execute("UPDATE capture_turn SET state='rolled_back' WHERE rowid=?",(row,))
        self.work.latest=None


def changes(store,pid,batch):
    from .domain import resolve
    db=store.db
    source=store.one("SELECT session FROM batch WHERE project=? AND id=?",pid,batch)[0]
    repo=store.workspace.repo
    state,_=resolve(repo.rows(pid,repo.route(pid,source)).values(),store.workspace.clock().isoformat())
    rows=db.execute("""SELECT m.kind,m.op,m.id FROM memory m JOIN message s ON s.project=m.project
        AND s.id=m.message WHERE m.project=? AND s.batch=? AND m.removed IS NULL""",(pid,batch))
    result=dict.fromkeys(("新增","变更","废止","未决"),0)
    for kind,op,key in rows:
        if state.get(key) in ("superseded","removed","expired"):
            result["历史"]=result.get("历史",0)+1
            continue
        name=("未决" if state.get(key) in ("disputed","pending","candidate","missing") else
              "变更" if op in ("replace","correct") else "废止" if op=="revoke" else "新增")
        result[name]+=1
    return result
