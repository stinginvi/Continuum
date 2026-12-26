"""可复核的删除清单，阻断、内容清理及派生失效共用一个事务。"""
from dataclasses import dataclass
from .repository import now
from .storage import uid


@dataclass(frozen=True)
class Impact:
    project: str
    version: tuple
    kind: str
    key: str
    messages: frozenset
    memories: frozenset
    sessions: frozenset
    deliveries: frozenset


class Erasure:
    def __init__(self, repo):
        self.repo = repo
        self.store = repo.store
        self.db = repo.db

    def inspect(self,pid,kind,key):
        if kind not in ("message","session","memory"):
            raise ValueError("未知删除类型。")
        messages = {r["id"]:r for r in self.db.execute("SELECT * FROM message WHERE project=?",(pid,))}
        memory = {r["id"]:r for r in self.db.execute("SELECT * FROM memory WHERE project=?",(pid,))}
        mids,ids = set(),set()
        if kind=="memory":
            if key not in memory or memory[key]["payload"] is None:
                raise ValueError("记忆已失效。")
            ids.add(key)
        elif kind=="session":
            mids.update(k for k,r in messages.items() if r["session"]==key)
        elif key in messages:
            mids.add(key)
        if not mids and not ids:
            raise ValueError("找不到待删除的内容。")
        private_actions = {r[0] for r in self.db.execute("SELECT id FROM session WHERE project=? AND platform='本机'",(pid,))}
        while True:
            before = len(mids)+len(ids)
            hashes = {messages[k]["body_key"] for k in mids}
            originals = {(messages[k]["session"],messages[k]["ordinal"]) for k in mids}
            mids.update(k for k,m in messages.items() if m["body_key"] in hashes or
                        (m["session"],m["ordinal"]) in originals)
            ids.update(k for k,r in memory.items() if r["message"] in mids or r["dependency"] in ids
                       or r["target"] in ids)
            if kind!="memory":
                mids.update(memory[k]["message"] for k in ids if memory[k]["message"] in messages and
                            messages[memory[k]["message"]]["session"] in private_actions)
            if before==len(mids)+len(ids):
                break
        delivered = {r[0] for r in self.db.execute("SELECT delivery,memory FROM delivery_item WHERE project=?",(pid,)) if r[1] in ids}
        return Impact(pid,self.repo.version(pid),kind,key,frozenset(mids),frozenset(ids),
                      frozenset(messages[k]["session"] for k in mids),frozenset(delivered))

    def apply(self,plan):
        pid = plan.project
        if self.inspect(pid,plan.kind,plan.key)!=plan:
            raise ValueError("影响范围已变化，请重新核对。")
        block = uid()
        with self.repo.write(pid,plan.version,policy=True):
            self.db.execute("INSERT INTO deletion_block VALUES (?,?,?,?)",(pid,block,plan.kind,now()))
            def prevent(kind,digest):
                self.db.execute("INSERT OR IGNORE INTO suppression VALUES (?,?,?)",(pid,kind,digest))
                self.db.execute("INSERT OR IGNORE INTO blocked_key VALUES (?,?,?,?)",(pid,block,kind,digest))
            for mid in plan.messages:
                r = self.repo.source(pid,mid)
                prevent("body",r["body_key"])
                if r["source_key"]:
                    prevent("source",r["source_key"])
                    title = self.store.one("SELECT title_key FROM session WHERE project=? AND id=?",pid,r["session"])[0]
                    prevent("reference",self.store.digest(pid,title.hex(),self.store.text(r["source_ref"])))
                self.db.execute("UPDATE batch SET digest=? WHERE project=? AND id=?",
                                (self.store.digest(uid()),pid,r["batch"]))
            for key in plan.memories:
                r = self.store.one("SELECT * FROM memory WHERE project=? AND id=?",pid,key)
                if r["payload"] and r["message"] not in plan.messages:
                    prevent("forget",self.store.digest("forget",r["message"],self.repo.claim(r).key,r["start_cp"]))
                # 保留无正文的版本屏障，不允许删除后回到旧值。
                self.db.execute("""UPDATE memory SET message=NULL,payload=NULL,removed='deleted',
                    dependency=NULL,target=NULL WHERE project=? AND id=?""",(pid,key))
            for token in plan.deliveries:
                self.db.execute("DELETE FROM delivery WHERE project=? AND id=?",(pid,token))
            for mid in plan.messages:
                self.db.execute("DELETE FROM span WHERE project=? AND message=?",(pid,mid))
                self.db.execute("UPDATE message SET prior=NULL WHERE project=? AND prior=?",(pid,mid))
                self.db.execute("UPDATE fork SET anchor=NULL WHERE project=? AND anchor=?",(pid,mid))
                self.db.execute("DELETE FROM message WHERE project=? AND id=?",(pid,mid))
            self.db.execute("""DELETE FROM job WHERE project=? AND NOT EXISTS(
                SELECT 1 FROM message m WHERE m.project=job.project AND m.batch=job.batch)""",(pid,))
            self.db.execute("""DELETE FROM batch WHERE project=? AND NOT EXISTS(
                SELECT 1 FROM message m WHERE m.project=batch.project AND m.batch=batch.id)""",(pid,))
            if plan.kind=="session":
                self.db.execute("DELETE FROM grant_source WHERE project=? AND session=?",(pid,plan.key))
                self.db.execute("DELETE FROM session WHERE project=? AND id=?",(pid,plan.key))
        return block

    def blocks(self,pid):
        return list(self.db.execute("SELECT id,kind,created FROM deletion_block WHERE project=? ORDER BY rowid DESC",(pid,)))

    def restore(self,pid,block,expected):
        with self.repo.write(pid,expected,policy=True):
            keys = list(self.db.execute("SELECT kind,digest FROM blocked_key WHERE project=? AND block_id=?",(pid,block)))
            if not keys:
                raise ValueError("阻断标识不存在。")
            self.db.execute("DELETE FROM deletion_block WHERE project=? AND id=?",(pid,block))
            for kind,digest in keys:
                self.db.execute("""DELETE FROM suppression WHERE project=? AND kind=? AND digest=?
                    AND NOT EXISTS(SELECT 1 FROM blocked_key b WHERE b.project=suppression.project
                    AND b.kind=suppression.kind AND b.digest=suppression.digest)""",(pid,kind,digest))
