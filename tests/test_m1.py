import sqlite3
import pytest
from continuum_m1.parser import parse, local_text, LIMIT
from continuum_m1.archive import Archive, Scope
from continuum_m1.schema import MIGRATIONS
from continuum_m1.storage import migrate
from continuum_m1.window import cp_offset, qt_offset


def plan(store, pid, text, sid=None, title="独立会话", organize=True):
    return store.preview(pid, sid, "Codex", title, parse(text),
                         next(iter(store.labels(pid, "category"))), organize)


def test_parser():
    text = "## M07 用户\r\n你好😺\r\n~~~py\r\n助手：示例\r\n~~~\r\n> 用户：引用\r\nAssistant: OK"
    user, assistant = parse(text)
    assert user.ref == "M07" and user.role == "user"
    assert user.body == text.split("\r\n", 1)[1].split("Assistant:")[0]
    assert assistant.body == "OK" and assistant.role == "assistant"
    assert len(parse("User: "+chr(96)*3+"\n用户：不切分\n"+chr(96)*3+"\n助手：是")) == 2
    assert parse("无角色")[0].restricted
    with pytest.raises(ValueError):
        parse("## M09 用户\na\n## M09 用户\nb")


def test_file_bounds(tmp_path):
    path = tmp_path / "文本.md"
    path.write_bytes("用户：资料\r\n助手：答复".encode("utf-8-sig"))
    assert "\r\n" in local_text(path)
    path.write_bytes(b"\xff")
    with pytest.raises(ValueError):
        local_text(path)
    with pytest.raises(ValueError):
        parse("用户：a\n" * 10001)
    with pytest.raises(ValueError):
        parse("a" * (LIMIT + 1))


def test_revision_replay_and_restart(store, pid):
    raw = "## M01 用户\n私有文本M1abc012345\n## M02 助手\n![缺件](never.png)"
    pre = plan(store, pid, raw)
    assert not store.sessions(pid)
    sid = store.commit(pre)
    assert plan(store, pid, raw, sid).decisions == ("重复", "重复")
    changed = plan(store, pid, "## M01 用户\n新版\n## M03 用户\n新增", sid)
    assert changed.decisions == ("修订", "新增")
    store.commit(changed)
    assert not plan(store, pid, raw, sid).changes
    assert store.one("SELECT count(*) FROM job")[0] == 2
    assert not list(store.db.execute("PRAGMA foreign_key_check"))
    store.close()
    blob = store.path.read_bytes()
    for word in ("私有文本M1abc012345", "隔离验收项目", "独立会话", "never.png"):
        assert word.encode() not in blob and word.encode("utf-16-le") not in blob
    db = Archive(store.path)
    try:
        current = list(db.messages(pid))
        assert len(current) == 3 and current[1]["missing"] == 1
        assert current[0]["body"] == "新版\n"
        records = list(db.messages(pid, history=True))
        assert len(records) == 4 and records[0]["prior"] == records[1]["id"]
        assert records[1]["current"] == 0
    finally:
        db.close()


def test_partial_and_uncertain(store, pid):
    sid = store.commit(plan(store, pid, "用户：A\n助手：B\n用户：同意\n"))
    more = plan(store, pid, "助手：B\n用户：同意\n助手：下一步", sid)
    assert more.decisions == ("重复", "重复", "新增")
    store.commit(more)
    assert plan(store, pid, "用户：同意\n", sid).decisions == ("待辨认",)


def test_transaction_and_stale(store, pid):
    pre = plan(store, pid, "用户：第一条")
    store.add(pid, "topic", "改变状态")
    with pytest.raises(ValueError):
        store.commit(pre)
    store.db.execute("CREATE TRIGGER reject_job BEFORE INSERT ON job BEGIN SELECT RAISE(ABORT,'failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.commit(plan(store, pid, "用户：第二条"))
    assert not store.sessions(pid)
    store.commit(plan(store, pid, "用户：仅归档", organize=False))
    assert store.one("SELECT count(*) FROM job")[0] == 0


def test_migration_rollback(store, pid):
    with pytest.raises(sqlite3.OperationalError):
        migrate(store.db, store.path, MIGRATIONS + ("ALTER TABLE project ADD COLUMN future INTEGER; BAD SQL;",))
    assert store.one("PRAGMA user_version")[0] == len(MIGRATIONS)
    assert "future" not in [r[1] for r in store.db.execute("PRAGMA table_info(project)")]
    assert store.path.with_suffix(".migration.sqlite").exists()
    assert store.projects()[pid] == "隔离验收项目"


def test_decryption_failure_stops_writes(store, pid):
    store.db.execute("UPDATE project SET name=x'00'")
    with pytest.raises(ValueError):
        store.projects()
    with pytest.raises(ValueError):
        store.create_project("不允许写入")


def test_failed_upgrade_reopens_read_only(store, pid, monkeypatch):
    from continuum_m1 import storage
    store.close()
    def broken(db, path):
        migrate(db, path, MIGRATIONS + ("BAD SQL;",))
    monkeypatch.setattr(storage, "migrate", broken)
    old = Archive(store.path)
    try:
        assert old.readonly and old.projects()[pid] == "隔离验收项目"
        assert old.one("PRAGMA query_only")[0] == 1
        with pytest.raises(ValueError):
            old.add(pid, "category", "拒绝")
    finally:
        old.close()


def test_spans_and_utf16(store, pid):
    raw = "开始😺\r\n中文🙂后半段"
    a, b = raw.index("中"), raw.index("后")
    for i in (0, a, b, len(raw)):
        assert cp_offset(raw, qt_offset(raw, i)) == i
    sid = store.commit(plan(store, pid, "用户：" + raw))
    m = next(store.messages(pid, sid))
    tid = store.add(pid, "topic", "第二段")
    store.annotate(pid, m["id"], a, b, set(), {tid}, True, store.version(pid))
    parts = store.spans(pid, m["id"])
    assert [(s["start_cp"], s["end_cp"]) for s in parts] == [(0, a), (a, b), (b, len(raw))]
    assert next(store.messages(pid, topic=tid))["body"][a:b] == "中文🙂"
    with pytest.raises(ValueError):
        store.annotate(pid, m["id"], 0, b+30, set(), set(), False, store.version(pid))


def test_strict_scope_no_decrypt(store, pid, monkeypatch):
    sid = store.commit(plan(store, pid, "用户：工作和生活\n工具：输出\n助手：token=private\n未知：无来源"))
    rid = store.add(pid, "recipient", "内部")
    cats = list(store.labels(pid, "category"))
    first = next(store.messages(pid))
    store.annotate(pid, first["id"], 2, 5, set(cats), set(), False, store.version(pid))
    left, middle, end = store.spans(pid, first["id"])
    assert not store.eligible(pid, rid, "copy")
    scope = Scope({sid}, {cats[0]}, True, True)
    store.authorize(pid, rid, "copy", scope, store.version(pid))
    assert set(store.eligible(pid, rid, "copy")) == {left["id"], end["id"]}
    assert not store.eligible(pid, rid, "auto")
    store.authorize(pid, rid, "copy", Scope({sid}, set(cats), True, True), store.version(pid))
    assert len(store.eligible(pid, rid, "copy")) == 3
    new = store.add(pid, "category", "新增限制")
    store.annotate(pid, first["id"], 2, 5, {new}, set(), False, store.version(pid))
    monkeypatch.setattr(store, "text", lambda _: pytest.fail("资格查询不应解密"))
    assert len(store.eligible(pid, rid, "copy")) == 2


def test_future_and_revocation(store, pid):
    sid = store.commit(plan(store, pid, "用户：资料一"))
    rid = store.add(pid, "recipient", "外部")
    cats = set(store.labels(pid, "category"))
    scope = Scope({sid}, cats, False, True)
    store.authorize(pid, rid, "copy", scope, store.version(pid))
    store.commit(plan(store, pid, "用户：资料二", sid))
    store.commit(plan(store, pid, "用户：资料三", title="新来源"))
    assert len(store.eligible(pid, rid, "copy")) == 1
    store.authorize(pid, rid, "copy", Scope({sid}, cats, True, True), store.version(pid))
    assert len(store.eligible(pid, rid, "copy")) == 2
    version = store.version(pid)
    store.authorize(pid, rid, "copy", Scope(), version)
    assert not store.eligible(pid, rid, "copy")
    with pytest.raises(ValueError):
        store.authorize(pid, rid, "copy", scope, version)


def test_no_cross_project(store, pid):
    other = store.create_project("第二个")
    sid = store.commit(plan(store, pid, "用户：项目一的消息"))
    assert not list(store.messages(other, sid))
    with pytest.raises(ValueError):
        plan(store, other, "用户：追加", sid)
    rid = store.add(other, "recipient", "接收方")
    with pytest.raises(ValueError):
        store.authorize(other, rid, "copy", Scope({sid}, set(store.labels(other,"category")), True, True), store.version(other))
    with pytest.raises(sqlite3.IntegrityError):
        store.db.execute("INSERT INTO batch VALUES (?,?,?,?,?)", (other,sid,"x",b"x","now"))


def test_blocked(store, pid):
    store.db.execute("INSERT INTO suppression VALUES (?,?,?)", (pid,"body",store.digest("body","被阻断")))
    pre = plan(store, pid, "用户：被阻断")
    assert pre.decisions == ("已阻断",)
    store.commit(pre)
    assert not store.sessions(pid)


@pytest.mark.parametrize("raw", ["用户：甲\n助手：乙", "## M01 用户\n甲\n## M02 助手\n乙"])
def test_append_snapshot_without_trailing_newline(store, pid, raw):
    first = plan(store, pid, raw)
    sid = store.commit(first)
    assert store.commit(first) == sid
    append = plan(store, pid, raw + "\n用户：下一步", sid)
    assert append.decisions == ("重复", "重复", "新增")
    store.commit(append)
    assert len(list(store.messages(pid, history=True))) == 3
    assert list(store.messages(pid))[1]["body"] == "乙"


def test_single_agreement_after_new_context(store, pid):
    sid = store.commit(plan(store, pid, "用户：同意"))
    assert not plan(store, pid, "用户：同意", sid).changes
    store.commit(plan(store, pid, "助手：需要开始下一阶段吗？", sid))
    again = plan(store, pid, "用户：同意", sid)
    assert again.decisions == ("待辨认",)
    store.commit(again)
    assert not plan(store, pid, "用户：同意", sid).changes
    assert list(store.messages(pid))[-1]["pending"]


def test_scope_survives_reopen(store, pid):
    sid = store.commit(plan(store, pid, "## M01 用户\n归档的第一条"))
    rid = store.add(pid, "recipient", "读者")
    scope = Scope({sid}, set(store.labels(pid, "category")), True, True)
    store.authorize(pid, rid, "copy", scope, store.version(pid))
    store.close()
    reopened = Archive(store.path)
    try:
        assert reopened.scope(pid, rid, "copy") == scope
        assert len(reopened.eligible(pid, rid, "copy")) == 1
        reopened.commit(plan(reopened, pid, "## M01 用户\n改成敏感内容", sid))
        assert not reopened.eligible(pid, rid, "copy")
    finally:
        reopened.close()
