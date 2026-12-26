"""持久化连接清单、授权快照、意愿和有上限的本地记录。"""
import json
import os
import time
from .storage import uid
from .policy import Scope


class LinkStore:
    def __init__(self,store):
        self.store=store
        self.db=store.db
        self.version=store.version
        self.invalidate=lambda pid:None

    def pack(self,value):
        return self.store.seal(json.dumps(value,ensure_ascii=False,separators=(",",":")))

    def state(self):
        return dict(self.store.one("SELECT enabled,revision,generation,dismissed FROM auto_state WHERE id=1"))

    def set_state(self,enabled,expected):
        epoch=uid()
        with self.store.write():
            result=self.db.execute("""UPDATE auto_state SET enabled=?,revision=revision+1,generation=?
                                      WHERE id=1 AND revision=?""",(int(enabled),epoch,expected))
            if result.rowcount!=1:
                raise ValueError("开关已被其他入口修改，请刷新。")
        return self.state()

    def dismiss(self):
        with self.store.write():
            self.db.execute("UPDATE auto_state SET dismissed=1 WHERE id=1")

    def links(self):
        result={}
        for r in self.db.execute("SELECT * FROM agent_link ORDER BY rowid"):
            data=dict(r)
            data["manifest"]=json.loads(self.store.text(data["manifest"]))
            result[r["id"]]=data
        return result

    def audit(self,cid,pid,op,scope):
        snap={"sessions":sorted(scope.sessions),"categories":sorted(scope.categories),
              "binding":scope.binding,"future":scope.future,"enabled":scope.enabled,"actor":"owner","version":"0.2.0"}
        self.db.execute("INSERT INTO consent VALUES (?,?,?,?,?,?)",
                        (uid(),cid,op,int(time.time()),self.version(pid)[1],self.pack(snap)))

    def stage(self,pid,branch,adapter,manifest,scope,expected):
        cid=manifest["id"]
        with self.store.write(pid,expected,policy=True):
            rid=self.store._add(pid,"recipient",adapter.title+" 自动 · "+cid[:8])
            self.db.execute("INSERT INTO agent_link VALUES (?,?,?,?,?,?,?,?,0)",
                            (cid,pid,branch,adapter.key,self.store.digest(os.path.normcase(manifest["root"])),
                             rid,"pending",self.pack(manifest)))
            self.audit(cid,pid,"requested",scope)
        return self.version(pid)

    def binding_at(self,pid,path):
        from pathlib import Path
        capture=self.store.workspace.freshness
        if not path or not capture:
            return ""
        return next((b["id"] for b in capture.bindings.values() if b["state"]=="bound" and
                     b["home"]==capture.config["home"] and not b.get("thread") and b["project"]==pid and Path(b["root"])==Path(path)),"")

    def grant(self,link,scope,expected):
        pid,cid=link["project"],link["id"]
        with self.store.write(pid,expected,policy=True):
            rid=link["recipient"]
            old=self.db.execute("SELECT binding,since FROM capture_grant WHERE project=? AND recipient=?",(pid,rid)).fetchone()
            self.db.execute("DELETE FROM raw_grant WHERE connection=?",(cid,))
            self.store.set_grant(pid,rid,"auto",scope)
            if scope.binding:
                work=next((k for k,v in self.store.labels(pid,"category").items() if v=="工作"),None)
                if (self.binding_at(pid,link["manifest"]["root"])!=scope.binding or work not in scope.categories
                        or self.store.workspace.repo.main(pid)!=link["branch"]):
                    raise ValueError("仅允许主线与当前目录的工作分类。")
                since=old[1] if old and old[0]==scope.binding else time.time()
                self.db.execute("INSERT INTO capture_grant VALUES(?,?,'auto',?,?,?)",
                                (pid,rid,scope.binding,work,since))
            self.db.execute("UPDATE agent_link SET phase='active' WHERE id=?",(cid,))
            self.audit(cid,pid,"grant",scope)
            self.db.execute("UPDATE auto_state SET dismissed=1 WHERE id=1")

    def revoke(self,link):
        pid,cid=link["project"],link["id"]
        with self.store.write(pid,policy=True):
            self.db.execute("DELETE FROM raw_grant WHERE connection=?",(cid,))
            self.store.set_grant(pid,link["recipient"],"auto",Scope())
            self.db.execute("UPDATE agent_link SET phase='removing',verified=0 WHERE id=?",(cid,))
            self.audit(cid,pid,"revoke",Scope())

    def forget(self,link):
        with self.store.write():
            self.db.execute("DELETE FROM agent_link WHERE id=?",(link["id"],))
            self.db.execute("DELETE FROM permission WHERE recipient=?",(link["recipient"],))
            self.db.execute("DELETE FROM label WHERE id=? AND kind='recipient'",(link["recipient"],))

    def mark(self,cid,verified):
        self.db.execute("UPDATE agent_link SET verified=? WHERE id=?",(int(verified),cid))

    def prune(self):
        self.db.execute("DELETE FROM activity WHERE utc < ?",(int(time.time())-90*86400,))
        self.db.execute("DELETE FROM activity WHERE rowid NOT IN (SELECT rowid FROM activity ORDER BY rowid DESC LIMIT 200)")

    def record(self,link,sid,result,elapsed):
        token=uid()
        pid=link["project"]
        evidence={"ids":result.ids,"items":[[i.primary,list(i.dependencies)] for i in result.items]}
        with self.store.write():
            self.db.execute("INSERT INTO activity VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (token,link["id"],pid,link["branch"],sid,int(time.time()),*self.version(pid),
                 "unconfirmed" if result.text else result.reason,elapsed,len(result.items) or len(result.ids),len(result.text),
                 self.pack(evidence) if result.ids else None))
            self.prune()
        return token

    def receipt(self,token,cid,sid):
        return self.db.execute("""UPDATE activity SET reason='returned' WHERE id=? AND connection=?
                           AND session_key=? AND reason='unconfirmed'""",(token,cid,sid)).rowcount==1

    def recent(self,pid):
        self.prune()
        return [dict(r) for r in self.db.execute("""SELECT id,connection,branch,utc,reason,elapsed,count,chars,revision,policy_revision
            FROM activity WHERE project=? ORDER BY rowid DESC LIMIT 200""",(pid,))]

    def references(self,pid,token):
        rec=self.store.one("SELECT connection,evidence FROM activity WHERE project=? AND id=?",pid,token)
        data=json.loads(self.store.text(rec[1])) if rec[1] else []
        return rec[0],data["ids"] if isinstance(data,dict) else data

    def numbered(self,pid,token):
        blob=self.store.one("SELECT evidence FROM activity WHERE project=? AND id=?",pid,token)[0]
        data=json.loads(self.store.text(blob)) if blob else []
        return data.get("items",[]) if isinstance(data,dict) else []

    def events(self,pid,token):
        return list(self.db.execute("""SELECT number,outcome,e.chars FROM raw_event e JOIN activity a ON e.activity=a.id
            WHERE a.project=? AND a.id=? ORDER BY e.id DESC LIMIT 8""",(pid,token)))

    def clear(self,pid):
        self.invalidate(pid)
        self.db.execute("DELETE FROM activity WHERE project=?",(pid,))

    def guard(self,pid,recipient):
        allowed=set(self.store.eligible(pid,recipient,"auto"))
        return frozenset(r[1] for r in self.db.execute("SELECT span,signature FROM guard WHERE project=? AND signature!=x''",(pid,)) if r[0] not in allowed)

    def sensitive(self,pid,prompt,blocked):
        from .screen import probes
        return bool(blocked) and any(self.store.digest(pid,"guard",s) in blocked for s in probes(prompt))

    def counts(self,pid,sources,categories):
        counts={"all":0}
        for sid in sources:
            for m in self.db.execute("SELECT id FROM message WHERE project=? AND session=? AND current=1 AND pending=0",(pid,sid)):
                for span in self.store.spans(pid,m[0]):
                    if span["mode"]!="summary":
                        continue
                    for key in span["category"]:
                        counts[key]=counts.get(key,0)+1
                    if span["category"] and span["category"]<=categories:
                        counts["all"]+=1
        return counts
