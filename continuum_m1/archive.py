"""本地档案与接收方范围分离。授权查询只返回许可片段标识。"""
from .policy import Scope, permitted
from .importer import Imports
from .storage import Database, uid


class Archive(Database):
    """M1 兼容入口，导入、记忆与交接由组合的服务处理。"""
    def __init__(self, path):
        super().__init__(path)
        self.imports = Imports(self)
        from .repository import MemoryRepository
        from .service import Workspace
        from .erasure import Erasure
        repository = MemoryRepository(self)
        from .search import TextSearch
        self.workspace = Workspace(repository,search=TextSearch())
        self.erasure = Erasure(repository)

    def preview(self, *args, **kwargs):
        return self.imports.preview(*args, **kwargs)

    def commit(self, plan):
        if plan.session and self.one("SELECT binding FROM session WHERE project=? AND id=?",plan.project,plan.session)[0]:
            raise ValueError("采集来源由只读适配器维护，请通过带回结果或新来源补充。")
        return self.imports.commit(plan, self.workspace.imported)

    def messages(self, pid, sid=None, history=False, topic=None):
        sql = """SELECT id,session,ordinal,rev,prior,role,imported,source_ref,missing,
                 pending,current,body FROM message m WHERE project=?"""
        args = [pid]
        if sid:
            sql += " AND session=?"
            args.append(sid)
        if not history:
            sql += " AND current=1"
        if topic:
            sql += """ AND EXISTS(SELECT 1 FROM span s JOIN span_label l
                     ON l.project=s.project AND l.span=s.id WHERE s.project=m.project
                     AND s.message=m.id AND l.label=?)"""
            args.append(topic)
        for row in self.db.execute(sql + " ORDER BY session,ordinal,rev DESC", args):
            data = dict(row)
            data["body"] = self.text(row["body"])
            data["ref"] = self.text(row["source_ref"]) if row["source_ref"] else f"#{row['ordinal']}"
            yield data

    def spans(self, pid, mid):
        rows = self.db.execute("""SELECT * FROM span WHERE project=? AND message=? ORDER BY start_cp""",
                               (pid, mid))
        result = []
        for row in rows:
            links = self.db.execute("""SELECT id,kind FROM label JOIN span_label
                ON label.project=span_label.project AND label.id=span_label.label
                WHERE span_label.project=? AND span_label.span=?""", (pid, row["id"]))
            labels = {"category": set(), "topic": set()}
            for key, kind in links:
                labels[kind].add(key)
            result.append(dict(row) | labels)
        return result

    def annotate(self, pid, mid, start, end, categories, topics, local, expected):
        """用选区拆分原分区。未选中的两侧沿用旧权限与话题。"""
        with self.write(pid, expected, policy=True):
            if not set(categories) <= self.labels(pid, "category").keys() or not set(topics) <= self.labels(pid, "topic").keys():
                raise ValueError("分类或话题不属于当前项目。")
            body = self.text(self.one("SELECT body FROM message WHERE project=? AND id=? AND current=1",
                                      pid, mid)[0])
            if not 0 <= start < end <= len(body):
                raise ValueError("选择超出原文范围，请重新选择。")
            for old in self.spans(pid, mid):
                a, b = old["start_cp"], old["end_cp"]
                if b <= start or a >= end:
                    continue
                self.db.execute("DELETE FROM span WHERE project=? AND id=?", (pid, old["id"]))
                for left, right in ((a, start), (max(start, a), min(end, b)), (end, b)):
                    if left >= right:
                        continue
                    mode = old["mode"]
                    labels = old["category"] | old["topic"]
                    if start <= left and right <= end:
                        labels = set(categories) | set(topics)
                        if mode != "isolated":
                            mode = "local" if local or not categories else "summary"
                    new = uid()
                    self.db.execute("INSERT INTO span VALUES (?,?,?,?,?,?)", (pid, new, mid, left, right, mode))
                    self.db.executemany("INSERT INTO span_label VALUES (?,?,?)", [(pid, new, x) for x in labels])

            self.workspace.repo.screen_message(pid, mid)

    def scope(self, pid, recipient, action):
        if action not in ("copy", "auto"):
            raise ValueError("仅支持摘要许可。")
        self.one("SELECT id FROM label WHERE project=? AND id=? AND kind='recipient'", pid, recipient)
        args = (pid, recipient, action)
        suffix = " WHERE project=? AND recipient=? AND action=?"
        allowed = self.db.execute("SELECT allow_summary FROM permission" + suffix, args).fetchone()
        sources = list(self.db.execute("SELECT session,include_future FROM grant_source" + suffix, args))
        categories = self.db.execute("SELECT category FROM grant_category" + suffix, args)
        binding=self.db.execute("SELECT binding FROM capture_grant"+suffix,args).fetchone() if self.has_capture() else None
        return Scope(frozenset(x[0] for x in sources), frozenset(x[0] for x in categories),
                     bool(sources) and all(x[1] for x in sources), bool(allowed and allowed[0]),binding[0] if binding else "")

    def authorize(self, pid, recipient, action, scope, expected):
        if self.has_connections() and self.db.execute("SELECT 1 FROM agent_link WHERE recipient=?",(recipient,)).fetchone():
            raise ValueError("自动连接只能通过连接设置调整。")
        with self.write(pid, expected, policy=True):
            self.set_grant(pid,recipient,action,scope)

    def has_capture(self):
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='capture_grant'").fetchone())

    def has_connections(self):
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_link'").fetchone())

    def manual_recipients(self,pid):
        names=self.labels(pid,"recipient")
        if not self.has_connections():
            return names
        reserved={r[0] for r in self.db.execute("SELECT recipient FROM agent_link WHERE project=?",(pid,))}
        return {key:name for key,name in names.items() if key not in reserved}

    def set_grant(self,pid,recipient,action,scope):
        self.scope(pid, recipient, action)
        if scope.enabled and (not (scope.sessions or scope.binding) or not scope.categories):
            raise ValueError("启用前请明确选择来源和分类。")
        if not set(scope.categories) <= self.labels(pid, "category").keys() or not set(scope.sessions) <= self.sessions(pid).keys():
            raise ValueError("请只选择本项目的来源和分类。")
        if scope.binding and (action!="auto" or not self.db.execute(
                "SELECT 1 FROM agent_link WHERE project=? AND recipient=?",(pid,recipient)).fetchone()):
            raise ValueError("绑定许可仅用于对应的自动连接。")
        for sid in scope.sessions:
            if self.db.execute("""SELECT 1 FROM session s JOIN binding b ON b.id=s.binding AND b.project=s.project
                    WHERE s.project=? AND s.id=? AND b.enabled=0""",(pid,sid)).fetchone():
                raise ValueError("已解绑的采集来源不能重新授权。")
        args = (pid, recipient, action)
        self.db.execute("DELETE FROM permission WHERE project=? AND recipient=? AND action=?", args)
        rev, policy = self.version(pid)
        self.db.execute("INSERT INTO permission VALUES (?,?,?,?,?)", (*args, policy, int(scope.enabled)))
        self.db.executemany("INSERT INTO grant_source VALUES (?,?,?,?,?,?)",
                            [(*args, s, rev, int(scope.future)) for s in scope.sessions])
        self.db.executemany("INSERT INTO grant_category VALUES (?,?,?,?)", [(*args, c) for c in scope.categories])

    def eligible(self, pid, recipient, action):
        """候选资格在密文上判定，拒绝未知、未分类、非当前或多标签部分授权。"""
        args = pid, recipient, action
        grants = self.db.execute("""SELECT category FROM grant_category
            WHERE project=? AND recipient=? AND action=?""", args)
        allowed = {r[0] for r in grants}
        rows = self.db.execute("""
            SELECT s.id,s.mode,c.id FROM permission p
            JOIN grant_source g USING(project,recipient,action)
            JOIN session src ON src.project=g.project AND src.id=g.session
            LEFT JOIN binding bound ON bound.project=src.project AND bound.id=src.binding
            JOIN message m ON m.project=g.project AND m.session=g.session
            JOIN span s ON s.project=m.project AND s.message=m.id
            JOIN span_label l ON l.project=s.project AND l.span=s.id
            JOIN label c ON c.project=l.project AND c.id=l.label AND c.kind='category'
            WHERE p.project=? AND p.recipient=? AND p.action=? AND p.allow_summary=1
            AND (src.binding IS NULL OR bound.enabled=1)
            AND m.current=1 AND m.pending=0 AND m.role IN ('user','assistant')
            AND (g.include_future=1 OR m.created_revision<=g.through_revision)
            AND NOT EXISTS (SELECT 1 FROM suppression b WHERE b.project=m.project
                AND ((b.kind='source' AND b.digest=m.source_key) OR (b.kind='body' AND b.digest=m.body_key)))
            """, args)
        groups = {}
        for span, mode, category in rows:
            groups.setdefault((span, mode), set()).add(category)
        if action=="auto" and self.has_capture():
            future=self.db.execute("""SELECT s.id,s.mode,g.category FROM capture_grant g
                JOIN binding b ON b.project=g.project AND b.id=g.binding AND b.enabled=1
                JOIN session src ON src.project=b.project AND src.binding=b.id
                JOIN message m ON m.project=src.project AND m.session=src.id
                JOIN span s ON s.project=m.project AND s.message=m.id
                JOIN span_label l ON l.project=s.project AND l.span=s.id AND l.label=g.category
                WHERE g.project=? AND g.recipient=? AND g.action=? AND m.current=1 AND m.pending=0
                AND CAST(m.occurred AS REAL)>=g.since AND m.role IN ('user','assistant')
                AND NOT EXISTS(SELECT 1 FROM span_label a JOIN label c ON a.project=c.project AND a.label=c.id
                    WHERE a.span=s.id AND a.project=s.project AND c.kind='category' AND a.label<>g.category)
                AND NOT EXISTS (SELECT 1 FROM suppression x WHERE x.project=m.project AND
                    ((x.kind='source' AND x.digest=m.source_key) OR (x.kind='body' AND x.digest=m.body_key)))""",args)
            for span,mode,category in future:
                groups.setdefault((span,mode),set()).add(category)
        return [span for (span, mode), required in groups.items()
                if permitted(required, allowed, True, mode)]
