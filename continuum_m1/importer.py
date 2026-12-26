"""先预览，确认时按同一项目版本重新规划，原文、片段和任务一次提交。"""
from .policy import decide_import
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .parser import Entry, NAMES, PLATFORMS, match_text, LIMIT
from .storage import uid


@dataclass(frozen=True)
class Plan:
    project: str
    version: tuple
    session: str
    platform: str
    title: str
    entries: tuple[Entry, ...]
    category: str
    organize: bool
    digest: bytes
    decisions: tuple[str, ...]
    request_id: str = field(default_factory=uid, compare=False)

    @property
    def changes(self):
        return sum(v in ("新增", "修订", "待辨认") for v in self.decisions)


class Imports:
    def __init__(self, store):
        self.store = store

    def preview(self, pid, session, platform, title, entries, category, organize=True):
        version = self.store.version(pid)
        entries = tuple(entries)
        if not entries or len(entries) > 10000 or sum(len(e.body.encode()) for e in entries) > LIMIT:
            raise ValueError("请按每批 1 到 10,000 条、10 MiB 以内导入。")
        if any(e.role not in NAMES or not e.body.strip() for e in entries):
            raise ValueError("请检查角色和空消息。")
        if category:
            self.store.one("SELECT 1 FROM label WHERE project=? AND id=? AND kind='category'", pid, category)
        if session:
            platform = self.store.one("SELECT platform FROM session WHERE project=? AND id=?", pid, session)[0]
            title = ""
        else:
            title = self.store.clean(title)
            if platform not in PLATFORMS:
                raise ValueError("请选择来源平台。")
            if self.store.db.execute("SELECT 1 FROM session WHERE project=? AND platform=? AND title_key=?",
                               (pid, platform, self.store.digest(pid, platform, title.casefold()))).fetchone():
                raise ValueError("此平台已有同名来源，请选择续接或修改会话名称。")
        history = list(self.store.db.execute("""SELECT source_key,body_key,role FROM message
            WHERE project=? AND session=? AND current=1 ORDER BY ordinal""", (pid, session)))
        known = {r[0]: (r[1], r[2]) for r in history if r[0]}
        old = [(r[0], r[1], r[2]) for r in history]
        new = [(self.store.digest(pid, session, e.ref) if e.ref else None,
                self.store.digest("body", match_text(e.body)), e.role) for e in entries]
        # 批次指纹与新建时分配的本地会话 ID 无关，按会话限定查重。
        batch = self.store.digest(pid, [(e.ref, k.hex(), e.role) for e, (_, k, _) in zip(entries, new)])
        # 单独一句“同意”只有在同一个前文位置才可作为整批重放。
        # 若来源后来已推进，则按新位置生成批次键并保留待辨认记录。
        if len(new) == 1 and new[0][0] is None:
            tail = self.store.db.execute("""SELECT id,batch,body_key,role FROM message
                WHERE project=? AND session=? ORDER BY created_revision DESC,ordinal DESC LIMIT 1""",
                (pid, session)).fetchone()
            if tail and (tail["body_key"], tail["role"]) == new[0][1:] and self.store.one(
                "SELECT count(*) FROM message WHERE project=? AND batch=?",pid,tail["batch"]
            )[0] == 1 and self.store.one(
                "SELECT source_key FROM message WHERE project=? AND id=?",pid,tail["id"]
            )[0] is None:
                batch = self.store.one("SELECT digest FROM batch WHERE project=? AND id=?",pid,tail["batch"])[0]
            elif tail:
                batch = self.store.digest(pid, batch.hex(), tail["id"])
        replay = self.store.db.execute("SELECT 1 FROM batch WHERE project=? AND session=? AND digest=?",
                                 (pid, session, batch)).fetchone()
        blocked = set(map(tuple, self.store.db.execute("SELECT kind,digest FROM suppression WHERE project=?", (pid,))))
        if any(kind == "reference" for kind, _ in blocked):
            title_key = (self.store.one("SELECT title_key FROM session WHERE project=? AND id=?", pid, session)[0]
                         if session else self.store.digest(pid, platform, title.casefold()))
            for entry, (source, _, _) in zip(entries, new):
                if source and ("reference", self.store.digest(pid,title_key.hex(),entry.ref)) in blocked:
                    blocked.add(("source",source))
        decisions = list(decide_import(old, new, known, blocked, replay))
        # 只在相同项目、分支内匹配已采集或已带回的完整消息，不折叠不同轮次。
        if not session and all(not e.ref for e in entries) and self.store.has_capture():
            branch=self.store.workspace.branch(pid)
            for i,(_,body,role) in enumerate(new):
                if decisions[i]!="新增":
                    continue
                candidates=self.store.db.execute("""SELECT DISTINCT m.session FROM message m
                    JOIN session s ON m.session=s.id AND m.project=s.project
                    WHERE m.project=? AND m.current=1 AND m.body_key=? AND m.role=?
                    AND (s.binding IS NOT NULL OR EXISTS(SELECT 1 FROM result_link r
                        WHERE r.project=m.project AND r.batch=m.batch))""",(pid,body,role))
                if any(self.store.workspace.repo.route(pid,r[0])==branch for r in candidates):
                    decisions[i]="重复"
        return Plan(pid, version, session, platform, title, entries, category, organize, batch, tuple(decisions))

    def commit(self, plan, after_import=None):
        pid, sid = plan.project, plan.session
        if not plan.changes:
            return sid
        done = self.store.db.execute("SELECT session,digest FROM batch WHERE project=? AND id=?",
                               (pid, plan.request_id)).fetchone()
        if done and done["digest"] == plan.digest:
            return done["session"]
        if self.store.version(pid) != plan.version:
            raise ValueError("内容或授权已变化，请重新预览。")
        fresh = self.preview(pid, sid, plan.platform, plan.title, plan.entries, plan.category, plan.organize)
        if fresh != plan:
            raise ValueError("导入范围已变化，请重新预览。")
        with self.store.write(pid, expected=plan.version):
            if not sid:
                sid = uid()
                self.store.db.execute("INSERT INTO session VALUES (?,?,?,?,?,NULL)",
                                (pid, sid, plan.platform, self.store.seal(plan.title),
                                 self.store.digest(pid, plan.platform, plan.title.casefold())))
            batch, now = plan.request_id, datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.store.db.execute("INSERT INTO batch VALUES (?,?,?,?,?)", (pid, sid, batch, plan.digest, now))
            last = self.store.one("SELECT coalesce(max(ordinal),0) FROM message WHERE project=? AND session=?",
                            pid, sid)[0]
            revision = plan.version[0] + 1
            for entry, action in zip(plan.entries, plan.decisions):
                if action in ("已阻断", "重复"):
                    continue
                mid, prior, rev = uid(), None, 1
                source = self.store.digest(pid, sid, entry.ref) if entry.ref else None
                if action == "修订":
                    prior, ordinal, prev = self.store.one("""SELECT id,ordinal,rev FROM message
                        WHERE project=? AND session=? AND source_key=? AND current=1""", pid, sid, source)
                    rev = prev + 1
                    self.store.db.execute("UPDATE message SET current=0 WHERE project=? AND id=?", (pid, prior))
                else:
                    last += 1
                    ordinal = last
                pending = action == "待辨认"
                self.store.db.execute("""INSERT INTO message(project,id,session,batch,ordinal,source_key,
                    source_ref,rev,prior,role,imported,body,body_key,pending,missing,current,created_revision)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                    (pid, mid, sid, batch, ordinal, source, self.store.seal(entry.ref) if source else None,
                     rev, prior, entry.role, now, self.store.seal(entry.body), self.store.digest("body", match_text(entry.body)),
                     pending, entry.missing, revision))
                # 修订可能改变原片段边界或隐私标签，先仅本地保留，须重新确认范围。
                mode = "isolated" if entry.restricted or pending else (
                    "local" if prior or not plan.category else "summary")
                span = uid()
                self.store.db.execute("INSERT INTO span VALUES (?,?,?,?,?,?)",
                                (pid, span, mid, 0, len(entry.body), mode))
                if plan.category:
                    self.store.db.execute("INSERT INTO span_label VALUES (?,?,?)", (pid, span, plan.category))
            if plan.organize:
                self.store.db.execute("INSERT INTO job VALUES (?,?,?,'queued')", (pid, batch, revision))
            if after_import:
                after_import(pid, sid, batch, plan.organize)
        return sid
