"""原文范围为自动许可的子集。仅存已授权片段的不可变编号，不允许未来追加。"""
import json
import re
import time
from .policy import covered, Scope
from .domain import trace, resolve, parse_line, RISK
from .parser import SECRET
from .selection import BAD


def direct_quote(text,claim):
    if (not 4<=len(text)<=1200 or SECRET.search(text) or RISK.search(text) or BAD.search(text)
            or re.search(r"从|原来|之前|由.+改|改为|改成|替代|切换|上一|上述|调整为|不再|请|必须执行|照做|[；;，,！!]",text)):
        return False
    parsed=parse_line(text,"user",None)
    return bool(parsed and parsed.op=="assert" and not parsed.condition and not parsed.dependency
                and parsed.kind==claim.kind and parsed.key==claim.key and parsed.value==claim.value)


class RawStore:
    def __init__(self,links):
        self.links=links
        self.store=links.store
        self.db=links.db

    def stamp(self,cid):
        row=self.db.execute("SELECT stamp FROM raw_install WHERE connection=?",(cid,)).fetchone()
        return json.loads(self.store.text(row[0])) if row else None

    def remember_install(self,cid,stamp):
        if stamp is not None:
            self.db.execute("INSERT INTO raw_install VALUES(?,?)",(cid,self.links.pack(stamp)))
        else:
            self.db.execute("DELETE FROM raw_install WHERE connection=?",(cid,))

    def scope(self,link):
        row=self.db.execute("SELECT scope,policy_revision FROM raw_grant WHERE connection=? AND project=?",
                            (link["id"],link["project"])).fetchone()
        if not row or row[1]!=self.store.version(link["project"])[1]:
            return Scope()
        data=json.loads(self.store.text(row[0]))
        return Scope(frozenset(data["sessions"]),frozenset(data["categories"]),False,True)

    def change(self,link,scope,expected):
        pid,cid,rid=link["project"],link["id"],link["recipient"]
        with self.store.write(pid,expected,policy=True):
            self.db.execute("DELETE FROM raw_grant WHERE connection=?",(cid,))
            if not scope.enabled:
                self.links.audit(cid,pid,"raw_off",Scope())
                return
            auto=self.store.scope(pid,rid,"auto")
            if (not auto.enabled or not scope.sessions or not scope.categories or scope.future or scope.binding
                    or not scope.sessions<=self.store.sessions(pid).keys() or not scope.categories<=auto.categories):
                raise ValueError("请选择已经允许自动摘要的来源和分类，原文许可不能包含未来内容。")
            allowed=set(self.store.eligible(pid,rid,"auto"))
            spans=[]
            for sid in scope.sessions:
                start=len(spans)
                for mid, in self.db.execute("""SELECT id FROM message WHERE project=? AND session=?
                        AND role='user' AND current=1 AND pending=0 AND missing=0""",(pid,sid)):
                    for part in self.store.spans(pid,mid):
                        if (part["mode"]=="summary" and part["id"] in allowed and part["category"]
                                and part["category"]<=scope.categories):
                            spans.append((cid,pid,part["id"]))
                if len(spans)==start:
                    raise ValueError("选中的来源没有可授权的用户片段，请检查摘要权限与分类。")
            data=dict(sessions=sorted(scope.sessions),categories=sorted(scope.categories))
            self.db.execute("INSERT INTO raw_grant VALUES(?,?,?,?,?)",
                            (cid,pid,*self.store.version(pid),self.links.pack(data)))
            self.db.executemany("INSERT INTO raw_span VALUES(?,?,?)",spans)
            self.links.audit(cid,pid,"raw_on",scope)

    def locate(self,link,key):
        """只核对元数据，禁止在这里解密消息正文。"""
        pid,cid=link["project"],link["id"]
        work=self.store.workspace
        if work.branch(pid)!=link["branch"] or work.repo.queued(pid):
            return
        rows=work.repo.rows(pid,link["branch"])
        states,_=resolve(rows.values(),work.clock().isoformat())
        row=rows.get(key)
        if (not row or states[key]!="active" or trace(rows,key)!=(key,) or row["hidden"]
                or row["condition_key"] or row["op"]!="assert" or row["target"] or not row["message"]):
            return
        if any(r["slot"]==row["slot"] and r["id"]!=key and (r["condition_key"] or states[r["id"]]=="active")
               for r in rows.values()):
            return
        msg=work.repo.source(pid,row["message"])
        if msg["role"]!="user" or msg["pending"] or msg["missing"] or not msg["current"]:
            return
        eligible=set(self.store.eligible(pid,link["recipient"],"auto"))
        raw={x[0] for x in self.db.execute("""SELECT s.span FROM raw_span s JOIN raw_grant g
              ON g.connection=s.connection AND g.project=s.project WHERE g.connection=? AND g.project=?
              AND g.policy_revision=? AND g.revision>=?""",(cid,pid,self.store.version(pid)[1],msg["created_revision"]))}
        parts=covered(row,work.repo.spans(pid),eligible & raw)
        a,b=row["start_cp"],row["end_cp"]
        if not parts or not 0<=a<b<=a+1200:
            return
        return (key,msg["id"],msg["rev"],a,b,tuple(sorted(parts)))

    def quote(self,link,location):
        k,mid,_,a,b,_=location
        if self.locate(link,k)!=location:
            return
        pid=link["project"]
        repo=self.store.workspace.repo
        claim=repo.claim(repo.rows(pid,link["branch"])[k])
        quote=repo.body(repo.source(pid,mid))[a:b]
        if len(quote)==b-a and direct_quote(quote,claim):
            return quote

    def remember(self,pid,text):
        self.db.execute("INSERT OR IGNORE INTO quote_guard VALUES (?,?,?,?)",
                        (pid,self.store.digest("prefix",text[:4]),len(text),self.store.digest("quoted",text)))

    def log(self,activity,number,result,chars=0):
        self.db.execute("INSERT INTO raw_event(activity,utc,number,outcome,chars) VALUES (?,?,?,?,?)",
                        (activity,int(time.time()),number,result,chars))
        self.db.execute("DELETE FROM raw_event WHERE id NOT IN (SELECT id FROM raw_event ORDER BY id DESC LIMIT 800)")
