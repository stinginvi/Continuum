"""档案侧的记忆持久化。敏感字段由已有 Windows 存储适配器保护。"""
from datetime import datetime, timezone
from dataclasses import replace
import json

from .domain import Claim
from .parser import match_text
from .storage import uid


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryRepository:
    def __init__(self, store):
        self.store = store
        self.db = store.db
        self.version = store.version
        self.write = store.write

    def main(self, pid):
        return self.store.one("SELECT id FROM branch WHERE project=?", pid)[0]

    def branches(self, pid):
        result = {self.main(pid): "主线"}
        for row in self.db.execute("SELECT id,title FROM fork WHERE project=? ORDER BY rowid", (pid,)):
            result[row[0]] = self.store.text(row[1])
        return result

    def route(self, pid, sid):
        r = self.db.execute("SELECT branch FROM route WHERE project=? AND session=?", (pid,sid)).fetchone()
        return r[0] if r else self.main(pid)

    def bind(self, pid, sid, branch):
        if branch != self.main(pid):
            self.db.execute("INSERT OR IGNORE INTO route VALUES (?,?,?)", (pid,sid,branch))

    def fork(self, pid, parent, name, anchor, members):
        name = self.store.clean(name)
        if name == "主线":
            raise ValueError("请使用不同于主线的名称。")
        branch = uid()
        self.db.execute("INSERT INTO fork VALUES (?,?,?,?,?,?,?)",
                        (pid,branch,self.store.seal(name),self.store.digest(pid,name.casefold()),
                         parent,anchor,self.version(pid)[0]))
        self.db.executemany("INSERT INTO inheritance VALUES (?,?,?)", [(pid,branch,m) for m in members])
        return branch

    def changed(self, pid, branch):
        return self.db.execute("""SELECT 1 FROM fork f JOIN memory m ON f.project=m.project
            AND m.branch=f.parent WHERE f.project=? AND f.id=? AND m.created_revision>f.base_revision LIMIT 1""",
            (pid,branch)).fetchone() is not None

    def rows(self, pid, branch):
        if branch not in self.branches(pid):
            raise ValueError("分支不存在。")
        rows = self.db.execute("""SELECT m.*, s.session, s.ordinal, s.current, s.source_ref, s.occurred AS source_time
            FROM memory m LEFT JOIN message s ON m.project=s.project AND m.message=s.id
            WHERE m.project=? AND (m.branch=? OR EXISTS(
                SELECT 1 FROM inheritance i WHERE i.project=m.project AND i.branch=? AND i.memory=m.id))
            ORDER BY m.rowid""", (pid,branch,branch))
        # 补录和并发线程可能乱序到达。仅重排采集来源之间的顺序，保留人工纠错和删除屏障。
        ordered=list(rows)
        indexes=[i for i,r in enumerate(ordered) if r["source_time"] and r["source_time"].replace(".","",1).isdigit() and not r["removed"]]
        dated=sorted((ordered[i] for i in indexes),key=lambda r:float(r["source_time"]))
        for i,r in zip(indexes,dated):
            ordered[i]=r
        return {r["id"]:dict(r) for r in ordered}

    def claim(self, row):
        key, value, condition = json.loads(self.store.text(row["payload"]))
        return Claim(key, value, row["kind"], row["op"], condition, row["occurred"], row["starts"],
                     row["ends"], row["dependency"], row["target"], row["start_cp"], row["end_cp"])

    def ref(self, row):
        return self.store.text(row["source_ref"]) if row["source_ref"] else f"#{row['ordinal']}"

    def insert(self, pid, branch, mid, c):
        sid = uid()
        slot = self.store.digest(pid,c.key.casefold(),c.value if c.kind in ("progress","constraint") else "")
        condition = self.store.digest(pid,c.condition.casefold()) if c.condition else None
        payload = self.store.seal(json.dumps([c.key,c.value,c.condition],ensure_ascii=False))
        self.db.execute("""INSERT INTO memory(project,id,branch,message,start_cp,end_cp,kind,op,
            slot,variant,condition_key,payload,dependency,target,occurred,starts,ends,created_revision)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pid,sid,branch,mid,c.start,c.end,c.kind,c.op,slot,self.store.digest(pid,c.value.casefold()),
             condition,payload,c.dependency or None,c.target or None,c.occurred,c.starts,c.ends,self.version(pid)[0]))
        return sid

    def record_action(self, pid, branch, claim):
        """用户操作是独立来源，不伪造对话，也不继承原来源的分享许可。"""
        key = self.store.digest(pid,"manual",branch)
        session = self.db.execute("SELECT id FROM session WHERE project=? AND title_key=?", (pid,key)).fetchone()
        if not session:
            sid = uid()
            title = "本人操作 · " + self.branches(pid)[branch]
            self.db.execute("INSERT INTO session VALUES (?,?,?, ?,?,NULL)", (pid,sid,"本机",self.store.seal(title),key))
            self.bind(pid,sid,branch)
        else:
            sid = session[0]
        bid, mid, span, at = uid(), uid(), uid(), now()
        ordinal = self.store.one("SELECT coalesce(max(ordinal),0)+1 FROM message WHERE project=? AND session=?",pid,sid)[0]
        body = claim.summary
        self.db.execute("INSERT INTO batch VALUES (?,?,?,?,?)",(pid,sid,bid,self.store.digest(bid),at))
        self.db.execute("""INSERT INTO message(project,id,session,batch,ordinal,rev,role,imported,body,body_key,
            pending,missing,current,created_revision) VALUES (?,?,?,?,?,1,'user',?,?,?,0,0,1,?)""",
            (pid,mid,sid,bid,ordinal,at,self.store.seal(body),self.store.digest("body",match_text(body)),self.version(pid)[0]))
        self.db.execute("INSERT INTO span VALUES (?,?,?,?,?,?)", (pid,span,mid,0,len(body),"summary"))
        category = next(iter(self.store.labels(pid,"category")))
        self.db.execute("INSERT INTO span_label VALUES (?,?,?)", (pid,span,category))
        return self.insert(pid,branch,mid,replace(claim,start=0,end=len(body)))

    def queued(self, pid):
        return list(self.db.execute("""SELECT b.session,j.batch FROM job j JOIN batch b
            ON j.project=b.project AND j.batch=b.id WHERE j.project=? AND j.state='queued'
            ORDER BY j.input_revision""",(pid,)))

    def batch_messages(self,pid,batch):
        return list(self.db.execute("""SELECT * FROM message WHERE project=? AND batch=?
            ORDER BY ordinal""",(pid,batch)))

    def adjacent(self,pid,sid,ordinal):
        rows = list(self.db.execute("""SELECT m.* FROM memory m JOIN message a
            ON m.message=a.id AND m.project=a.project WHERE a.project=? AND a.session=?
            AND a.ordinal=? AND a.current=1 AND m.removed IS NULL""",(pid,sid,ordinal-1)))
        return (rows[0]["id"],self.claim(rows[0])) if len(rows)==1 else None

    def supersede_source(self,pid,mid):
        self.db.execute("""UPDATE memory SET removed='revision'
            WHERE project=? AND message=? AND removed IS NULL""",(pid,mid))

    def finish(self,pid,batch):
        self.db.execute("UPDATE job SET state='done' WHERE project=? AND batch=?", (pid,batch))

    def source(self,pid,mid):
        return self.store.one("SELECT * FROM message WHERE project=? AND id=?",pid,mid)

    def spans(self,pid):
        result = {}
        for row in self.db.execute("SELECT * FROM span WHERE project=? ORDER BY start_cp",(pid,)):
            result.setdefault(row["message"],[]).append(row)
        return result

    def allowed(self,pid,recipient,action):
        return set(self.store.eligible(pid,recipient,action))

    def topic_members(self,pid,topic):
        return {x[0] for x in self.db.execute("""SELECT span FROM span_label WHERE project=? AND label=?""",(pid,topic))}

    def hidden(self,pid,key,flag):
        self.db.execute("UPDATE memory SET hidden=? WHERE project=? AND id=?",(int(flag),pid,key))

    def delivered(self,preview,method):
        pid,token = preview.project,uid()
        self.db.execute("INSERT INTO delivery VALUES (?,?,?,?,?,?,?,?,?)",
            (pid,token,preview.branch,preview.recipient,*preview.version,self.store.digest(preview.body),method,now()))
        self.db.executemany("INSERT INTO delivery_item VALUES (?,?,?,?)",
            [(pid,token,key,i) for i,key in enumerate(preview.evidence,1)])
        return token

    def screen_message(self,pid,mid):
        from .screen import fragments
        message = self.source(pid,mid)
        text = self.store.text(message["body"])
        for span in self.store.spans(pid,mid):
            body = text[span["start_cp"]:span["end_cp"]]
            tokens = {self.store.digest(pid,"guard",s) for s in fragments(body)}
            tokens.add(b"")
            self.db.executemany("INSERT OR IGNORE INTO guard VALUES (?,?,?)",
                                ((pid,span["id"],t) for t in tokens))

    def unscreened(self,pid):
        return [r[0] for r in self.db.execute("""SELECT DISTINCT s.message FROM span s
            WHERE s.project=? AND NOT EXISTS(SELECT 1 FROM guard g WHERE g.project=s.project AND g.span=s.id)""",(pid,))]

    def unsafe_task(self,pid,task,allowed):
        from .screen import probes
        tokens = {self.store.digest(pid,"guard",s) for s in probes(task)}
        return any(span not in allowed and sig in tokens for span,sig in
                   self.db.execute("SELECT span,signature FROM guard WHERE project=? AND signature!=x''",(pid,)))

    def readable(self,pid,session):
        row = self.store.one("SELECT platform FROM session WHERE project=? AND id=?",pid,session)
        return row[0] != "本机"

    def blocked_claim(self,pid,mid,claim):
        key = self.store.digest("forget",mid,claim.key,claim.start)
        return self.db.execute("SELECT 1 FROM suppression WHERE project=? AND kind='forget' AND digest=?",
                               (pid,key)).fetchone() is not None

    def readonly(self):
        return self.store.readonly

    def sessions(self,pid):
        return self.store.sessions(pid)

    def body(self,row):
        return self.store.text(row["body"])
