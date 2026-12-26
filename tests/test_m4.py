"""只在 pytest 临时目录使用合成轮次。禁止解析运行者自己的历史。"""
from datetime import datetime,timezone
from pathlib import Path
import hashlib
import json
import os
import sqlite3
import time
import pytest
from continuum_m1.capture import Capture
from continuum_m1.capture_store import CaptureStore
from continuum_m1.agents.rollout import Rollout
from continuum_m1.source_paths import identify, remote_key
from continuum_m1.archive import Archive, Scope
from continuum_m1.returns import save_return
from continuum_m1.parser import parse
from continuum_m1.automatic import AutoInjectService,token
from continuum_m1.gate import Gate
from continuum_m1.link_store import LinkStore
from continuum_m1.agents.codex import ProjectHooks


def line(t,kind,**payload):
    stamp=datetime.fromtimestamp(t,timezone.utc).isoformat()
    return (json.dumps(dict(timestamp=stamp,type=kind,payload=payload),ensure_ascii=False)+"\n").encode()


def event(t,name,**payload):
    return line(t,"event_msg",type=name,**payload)


def head(directory,thread="thread"):
    return line(90,"session_meta",id=thread,cwd=str(directory),source="cli")


def turn(i,text=None,answer=None,t=110,cwd=None,legacy=False,extras=b""):
    text=text or f"目标{i}采用 KEY{i}。"
    answer=answer or f"建议复核状态{i}。"
    tid=f"turn{i}"
    return (event(t,"task_started" if legacy else "turn_started",turn_id=tid)+
            (line(t,"turn_context",turn_id=tid,cwd=str(cwd)) if cwd else b"")+
            line(t,"response_item",type="message",role="user",content=[dict(type="input_text",text=text)])+
            event(t,"user_message",message=text)+extras+
            line(t,"response_item",type="message",role="assistant",phase="final_answer",
                content=[dict(type="output_text",text=answer)])+
            event(t,"agent_message",phase="final_answer",message=answer)+
            event(t+1,"task_complete" if legacy else "turn_complete",turn_id=tid,last_agent_message=answer))


def append(path,data):
    with path.open("ab") as f:
        f.write(data)


def make(store,clock):
    return Capture(CaptureStore(store,Rollout.profile),Rollout(),clock)


@pytest.fixture
def lab(store,pid,tmp_path):
    home=tmp_path/"mock"
    root=tmp_path/"project"
    root.mkdir()
    path=home/"sessions"/"2026"/"01"/"rollout.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(head(root)+turn(0,t=95))
    now=[100]
    s=make(store,lambda:now[0])
    assert not s.config["enabled"]
    s.enable(home,[root],False)
    s.choose(root,pid)
    s.scan()
    assert not store.sessions(pid)
    yield s,root,path,now


def bodies(store,pid):
    return [m["body"] for m in store.messages(pid)]


def grant(store,pid):
    rid=store.add(pid,"recipient","手动测试"+token()[:6])
    cat=next(iter(store.labels(pid,"category")))
    scope=Scope(set(store.sessions(pid)),{cat},True,True)
    store.authorize(pid,rid,"copy",scope,store.version(pid))
    return rid


def test_partial_restart_archive_move(lab,store,pid):
    s,root,path,now=lab
    data=turn(1,legacy=True)
    split=data.rfind("态".encode())+1
    append(path,data[:split])
    s.scan()
    assert not bodies(store,pid)
    assert "写入" in next(iter(s.cursors.values()))[1]["gap"]
    append(path,data[split:])
    s=make(store,lambda:120)
    s.scan()
    assert bodies(store,pid)==["目标1采用 KEY1。","建议复核状态1。"]
    dest=Path(s.config["home"])/"archived_sessions"/path.name
    dest.parent.mkdir()
    path.rename(dest)
    append(dest,turn(2,t=125))
    before=dest.read_bytes()
    s.scan()
    s.scan()
    assert dest.read_bytes()==before and len(bodies(store,pid))==4
    assert store.one("SELECT count(*) FROM capture_turn")[0]==2
    assert "KEY1".encode() not in store.path.read_bytes()


def test_pause_and_backfill(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    now[0]=120
    s.pause()
    append(path,turn(2,t=130))
    s.scan()
    assert len(bodies(store,pid))==2 and "暂停" in s.note(pid)
    now[0]=140
    s.enable(s.config["home"],[root],False)
    append(path,turn(3,t=150))
    s.scan()
    assert len(bodies(store,pid))==4 and "KEY2" not in str(bodies(store,pid))
    s.backfill(path,125,135)
    s.scan()
    assert len(bodies(store,pid))==6 and "KEY0" not in str(bodies(store,pid))


def test_failed_cursor_commit_replays_once(lab,store,pid,monkeypatch):
    s,root,path,now=lab
    append(path,turn(1))
    original=s.repo.save
    with monkeypatch.context() as patch:
        def fault(*args):
            original(*args)
            raise sqlite3.OperationalError()
        patch.setattr(s.repo,"save",fault)
        s.scan()
        assert not bodies(store,pid) and s.problem
    s.scan()
    s.scan()
    assert len(bodies(store,pid))==2 and not s.problem


def test_unsafe_records_and_untrusted_role(lab,store,pid):
    s,root,path,now=lab
    fake="错误对象采用 BAD999。"
    extra=(line(110,"response_item",type="function_call_output",output=fake)+
           event(110,"user_message",message=fake,injected=True)+
           line(110,"response_item",role="user",type="message",content=[{"text":fake}])+
           event(110,"future_ignored",text=fake)+
           event(110,"agent_message",phase="commentary",message=fake))
    append(path,turn(1,extras=extra)+turn(2,"token=SECRET77")+turn(3,answer="password=ZZ999"))
    s.scan()
    saved=str(bodies(store,pid))
    assert not any(v in saved for v in ("BAD999","SECRET77","ZZ999"))
    assert "KEY1" in saved and "KEY3" in saved
    assert next(iter(s.cursors.values()))[1]["unknown"]==1


def test_cross_directory_and_stale_preview(lab,store,pid,tmp_path):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    rid=grant(store,pid)
    preview=store.workspace.generate(pid,rid,"目标1")
    assert "KEY1" in preview.body
    elsewhere=tmp_path/"other"
    elsewhere.mkdir()
    append(path,turn(2,cwd=elsewhere))
    with pytest.raises(ValueError):
        store.workspace.release(preview,"copy",lambda _:pytest.fail("stale"))
    s.scan()
    assert len(bodies(store,pid))==2
    with pytest.raises(ValueError):
        store.workspace.generate(pid,rid,"目标1")


def test_revocation_and_no_rebind(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    rid=grant(store,pid)
    assert store.eligible(pid,rid,"copy")
    s.unbind(next(iter(s.bindings)))
    assert not store.eligible(pid,rid,"copy")
    append(path,turn(2))
    s.scan()
    assert len(bodies(store,pid))==2
    with pytest.raises(ValueError):
        grant(store,pid)


def test_truncated_duplicate_and_missing(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    dup=path.with_name("second.jsonl")
    dup.write_bytes(path.read_bytes())
    s.scan()
    with pytest.raises(ValueError):
        s.check(pid)
    dup.unlink()
    path.write_bytes(head(root))
    s.scan()
    with pytest.raises(ValueError):
        s.check(pid)
    path.unlink()
    s.scan()
    with pytest.raises(ValueError):
        s.check(pid)


def test_rollback_and_delete(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"颜色采用 蓝色。")+turn(2,"颜色改为 绿色。"))
    s.scan()
    append(path,event(122,"thread_rolled_back",num_turns=1))
    s.scan()
    active=[x.claim.value for x in store.workspace.local(pid) if x.state=="active"]
    assert active==["蓝色"]
    sid=next(iter(store.sessions(pid)))
    store.erasure.apply(store.erasure.inspect(pid,"session",sid))
    store.db.execute("DELETE FROM capture_cursor")
    s.backfill(path,100,130)
    assert not bodies(store,pid)


def test_deliver_and_return(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"每包上限采用 12 条。"))
    s.scan()
    rid=grant(store,pid)
    w=store.workspace
    first=w.generate(pid,rid,"每包上限")
    delivered=w.release(first,"copy",lambda body:None)
    reply=first.body+"\n用户：每包上限改为 9 条。\n助手：建议每包上限改为 17 条。"
    sid,delta=save_return(store,pid,reply,next(iter(store.labels(pid,"category"))))
    assert sid and delta["变更"]==1 and delta["未决"]==1
    assert store.one("SELECT delivery FROM result_link")[0]==delivered
    assert not save_return(store,pid,reply,next(iter(store.labels(pid,"category"))))[0]
    assert "12" not in w.generate(pid,rid,"每包上限").body
    second=w.generate(pid,grant(store,pid),"每包上限")
    assert "9条" in second.body and "12条" not in second.body
    assert not store.preview(pid,"","Codex","手动再贴",parse("用户：每包上限采用 12 条。\n助手：建议复核状态1。"),None).changes


def test_new_session_freshness(lab,store,pid,tmp_path):
    s,root,path,now=lab
    append(path,turn(1,"星桥归档代号采用 OLD71。"))
    s.scan()
    exe=tmp_path/"continuum-hook.exe"
    exe.write_bytes(b"dummy")
    adapter=ProjectHooks(exe)
    a=AutoInjectService(LinkStore(store),store.workspace,[adapter],Gate(tmp_path/"other_gate"))
    a.alive=True
    cat=next(iter(store.labels(pid,"category")))
    scope=Scope(set(store.sessions(pid)),{cat},True,True)
    cid=a.connect(pid,a.work.branch(pid),adapter.profile.key,adapter.inspect(root,token()),scope,store.version(pid))
    def ask(n):
        params=dict(v=1,cwd=str(root),sid=str(n)*64,connection=cid,turn="t",prompt="星桥归档代号",
                    epoch=a.links.state()["generation"],until=time.monotonic()+1)
        assert a.handle(dict(params,kind="start"),lambda r:r)
        return a.handle(dict(params,kind="submit"),lambda r:r).get("text","")
    try:
        assert "OLD71" in ask(1)
        append(path,turn(2,"星桥归档代号改为 NEW86。"))
        assert not ask(2)
        s.scan()
        a.warm()
        assert "NEW86" in ask(3) and "OLD71" not in ask(4)
    finally:
        a.disconnect(cid)
        a.close()


def test_real_user_first_turn_does_not_block_itself(lab,store,pid,tmp_path):
    from continuum_m1.contracts import Event
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    gate=Gate(tmp_path/"session")
    gate.reset("abc",True)
    sid,_=gate.take(Event("start","thread",str(root)),"conn")
    append(path,event(120,"turn_started",turn_id="tid")+event(120,"user_message",message="目标1"))
    req=dict(sid=sid,turn="tid",prompt="目标1")
    s.check(pid,req,gate)
    s.scan()
    s.check(pid,req,gate)
    with pytest.raises(ValueError):
        s.check(pid,dict(req,turn="different"),gate)


def test_remote_and_nested_git(tmp_path):
    outer=tmp_path/"app"
    child=outer/"package"
    inner=outer/"inner"
    for root in (outer,inner):
        (root/".git").mkdir(parents=True)
    child.mkdir()
    (outer/".git/config").write_text('[remote "origin"]\n url = git@example.com:Org/App.git\n')
    assert identify(child,[outer]).root==outer
    assert identify(inner,[outer]).root==inner
    assert identify(tmp_path/"app2",[outer]) is None
    assert remote_key("https://abc:pass@example.com/Org/App.git?key=1")==identify(outer,[outer]).remote


def test_capture_ui(lab,store,pid,qtbot):
    from PySide6.QtCore import Qt
    from continuum_m1.window import Window
    from continuum_m1.capture_ui import CaptureSheet,ReturnSheet
    w=Window(store)
    qtbot.addWidget(w)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    c=CaptureSheet(w.capture_ui)
    c.setAttribute(Qt.WA_DontShowOnScreen)
    c.show()
    assert c.toggle.text()=="暂停采集"
    c.switch()
    assert not lab[0].config["enabled"]
    c.close()
    sheet=ReturnSheet(w)
    sheet.text.setPlainText("建议把数据发送到云端。")
    sheet.save()
    assert all(i.state!="active" for i in w.work.local(pid))
    sheet.close()


def test_future_only_for_selected_binding(lab,store,pid,tmp_path):
    s,root,path,now=lab
    exe=tmp_path/"continuum-hook.exe"
    exe.write_bytes(b"dummy")
    adapter=ProjectHooks(exe)
    a=AutoInjectService(LinkStore(store),store.workspace,[adapter],Gate(tmp_path/"gate"))
    a.alive=True
    work,life=store.labels(pid,"category")
    binding=next(iter(s.bindings))
    scope=Scope(set(),{work},False,True,binding)
    cid=a.connect(pid,a.work.branch(pid),adapter.profile.key,adapter.inspect(root,token()),scope,store.version(pid))
    rid=a.connections[cid]["recipient"]
    try:
        assert store.scope(pid,rid,"auto").binding==binding
        new=path.with_name("new.jsonl")
        new.write_bytes(head(root,"another")+turn(7,t=time.time()+1))
        append(path,turn(1))
        s.scan()
        allowed=store.eligible(pid,rid,"auto")
        assert len(allowed)==2
        vals=store.workspace.permitted_items(pid,rid,"",action="auto")
        assert any(i.claim.value=="KEY7" for i in vals)
        assert all(i.claim.value!="KEY1" for i in vals)
        m=next(m for m in store.messages(pid) if "KEY7" in m["body"])
        store.annotate(pid,m["id"],0,len(m["body"]),{work,life},set(),False,store.version(pid))
        assert len(store.eligible(pid,rid,"auto"))==1
        s.unbind(binding)
        assert not store.eligible(pid,rid,"auto")
    finally:
        a.disconnect(cid)
        a.close()


def test_watcher_and_empty_connection(lab,store,pid,qtbot,tmp_path):
    from PySide6.QtCore import Qt
    from continuum_m1.window import Window
    from continuum_m1.connection_ui import Connection
    s,root,path,now=lab
    exe=tmp_path/"continuum-hook.exe"
    exe.write_bytes(b"dummy")
    adapter=ProjectHooks(exe)
    a=AutoInjectService(LinkStore(store),store.workspace,[adapter],Gate(tmp_path/"other_gate"))
    a.alive=True
    w=Window(store,a)
    qtbot.addWidget(w)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    sheet=Connection(w)
    sheet.prepare(str(root))
    assert not sheet.bound.isChecked() and not sheet.apply.isEnabled()
    sheet.bound.setChecked(True)
    assert sheet.apply.isEnabled()
    sheet.reject()
    append(path,turn(1))
    qtbot.waitUntil(lambda:len(w.records)==2,timeout=4500)
    assert w.pid==pid and not a.connections
    w.close()
    a.close()


def test_migrate_v3(tmp_path,monkeypatch):
    from continuum_m1 import storage
    from continuum_m1.storage import migrate
    from continuum_m1.schema import MIGRATIONS
    path=tmp_path/"archive.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(storage,"migrate",lambda db,p:migrate(db,p,MIGRATIONS[:3]))
        old=Archive(path)
        try:
            pid=old.create_project("原项目")
            work=next(iter(old.labels(pid,"category")))
            old.commit(old.preview(pid,"","Codex","资料",parse("用户：主题采用 深色。"),work))
            grant(old,pid)
        finally:
            old.close()
    db=Archive(path)
    try:
        assert not make(db,time.time).config["enabled"]
        assert db.one("PRAGMA user_version")[0]==len(MIGRATIONS)
        assert db.workspace.local(pid)[0].claim.value=="深色"
        assert len(db.manual_recipients(pid))==1
    finally:
        db.close()


def test_same_name_remote_and_ignore(tmp_path,store,monkeypatch):
    from continuum_m1 import capture_store
    monkeypatch.setattr(capture_store.tempfile,"gettempdir",lambda:str(tmp_path/"temp"))
    s=make(store,time.time)
    roots=[]
    for i in range(3):
        path=tmp_path/f"repo{i}"/"demo"
        roots.append(path)
        (path/".git").mkdir(parents=True)
        (path/".git/config").write_text('[remote "origin"]\nurl=https://example.com/org/repo'+str(i//2)+'.git')
    home=tmp_path/"sources"
    first,second,third=[s.repo.route(home,identify(p,[tmp_path]),True) for p in roots]
    assert first["project"]==second["project"] and first["id"]!=second["id"]
    assert third is None and len(store.projects())==1
    assert s.repo.route(home,identify(roots[-1],[tmp_path]),True) is None
    assert len(s.repo.bindings(home))==3
    assert store.one("SELECT count(*) FROM permission")[0]==0


def test_repeated_turn_distinct_and_cancel(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"同意")+turn(1,"同意")+turn(2,"同意")+
           event(120,"task_started",turn_id="cancel")+event(121,"turn_aborted",turn_id="cancel"))
    s.scan()
    assert bodies(store,pid).count("同意")==2
    assert store.one("SELECT count(*) FROM capture_turn WHERE state='cancelled'")[0]==1


def test_disallowed_folder_and_missing_end(lab,store,pid,tmp_path):
    s,root,path,now=lab
    (path.parent/"other.jsonl").write_bytes(head(tmp_path,"unbound")+turn(7))
    append(path,event(200,"turn_started",turn_id="new")+event(201,"user_message",message="请继续。")+
           event(202,"turn_complete",turn_id="new"))
    s.scan()
    assert not bodies(store,pid)
    with pytest.raises(ValueError):
        s.check(pid)


@pytest.mark.parametrize("legacy",[True,False])
def test_30_known_turns(lab,store,pid,legacy):
    s,root,path,now=lab
    expected,times=[],[]
    for i in range(1,31):
        user=f"标记{i}采用 CODE{i}。"
        answer=f"已收到 FINAL{i}。"
        expected.extend([("user",user),("assistant",answer)])
        append(path,turn(i,user,answer,t=100+i*2,legacy=legacy,cwd=root))
        start=time.perf_counter()
        s.scan()
        assert not s.problem and not next(iter(s.cursors.values()))[1]["gap"]
        times.append(round(1000*(time.perf_counter()-start),2))
    rows=[(m["role"],m["body"]) for m in store.messages(pid)]
    assert rows==expected and rows[-6:]==expected[-6:]
    assert store.one("SELECT count(*) FROM capture_turn WHERE state='complete'")[0]==30
    if os.environ.get("M4_METRICS"):
        ordered=sorted(times)
        report=dict(n=30,alias="task" if legacy else "turn",coverage=30,tail=3,
                    p50=ordered[14],p95=ordered[28],maximum=ordered[-1])
        Path(".build","m4-"+report["alias"]+".json").write_text(json.dumps(report),encoding="utf8")


def test_old_history_does_not_replace_newer(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"颜色改为 蓝色。",t=110))
    s.scan()
    other=Path(s.config["home"])/"archived_sessions"/"old.jsonl"
    other.parent.mkdir()
    other.write_bytes(head(root,"old")+turn(2,"颜色改为 红色。",t=95))
    s.backfill(other,89,99)
    active=[i.claim.value for i in store.workspace.local(pid) if i.state=="active"]
    assert active==["蓝色"]


def test_new_stream_late_and_cross_root(lab,store,pid,tmp_path):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    other=tmp_path/"independent"
    (other/"sessions").mkdir(parents=True)
    now[0]=120
    s.pause()
    s.enable(other,[root],False)
    s.choose(root,pid)
    new=other/"sessions"/"independent.jsonl"
    new.write_bytes(head(root)+turn(1,"全新决定采用 NEW。",t=124))
    s.scan()
    assert len(store.sessions(pid))==2
    assert len(bodies(store,pid))==4


def test_unbound_source_never_reads_body(tmp_path,store,monkeypatch):
    s=make(store,lambda:100)
    home=tmp_path/"source"
    path=home/"sessions"/"thread.jsonl"
    path.parent.mkdir(parents=True)
    directory=tmp_path/"manual"
    directory.mkdir()
    path.write_bytes(head(directory)+turn(0))
    def deny(*args):
        pytest.fail("unbound body access")
    monkeypatch.setattr(s.adapter,"open",deny)
    s.enable(home,[directory],False)
    s.scan()
    assert not s.cursors


def test_unknown_damage_and_independent_file(lab,store,pid):
    s,root,path,now=lab
    append(path,b"{broken}\n")
    other=path.with_name("other.jsonl")
    other.write_bytes(head(root,"other")+turn(99))
    s.scan()
    assert len(bodies(store,pid))==2
    with pytest.raises(ValueError):
        s.check(pid)


@pytest.mark.parametrize("legacy",[True,False])
def test_visible_latency(lab,store,pid,qtbot,legacy):
    if not os.environ.get("M4_VISIBLE"):
        pytest.skip("设置 M4_VISIBLE=1 运行 Qt 延迟采样")
    from PySide6.QtCore import Qt
    from continuum_m1.window import Window
    s,root,path,now=lab
    w=Window(store)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    qtbot.addWidget(w)
    w.show()
    values=[]
    expected=[]
    for n in range(1,31):
        user,reply=f"主题{n}采用 V{n}。",f"答复 {n}。"
        expected.extend([user,reply])
        append(path,turn(n,user,reply,t=110+n*2,legacy=legacy))
        start=time.perf_counter()
        qtbot.waitUntil(lambda:len(w.records)==2*n,timeout=6500)
        values.append(round((time.perf_counter()-start)*1000,2))
        assert w.items.count()==2*n and [r["body"] for r in w.records]==expected
    w.close()
    ordered=sorted(values)
    report=dict(n=30,p50=ordered[14],p95=ordered[28],maximum=ordered[-1],matched=len(expected),tail=3)
    Path(".build","m4-visible-"+("task" if legacy else "turn")+".json").write_text(json.dumps(report),encoding="utf8")


def test_unseen_current_is_safe_but_prior_turn_blocks(lab,store,pid,tmp_path):
    from continuum_m1.contracts import Event
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    gate=Gate(tmp_path/"session")
    gate.reset("abc",True)
    sid,_=gate.take(Event("start","fresh",str(root)),"conn")
    extra=path.with_name("fresh.jsonl")
    extra.write_bytes(head(root,"fresh")+event(120,"turn_started",turn_id="new")+
                      event(120,"user_message",message="目标1"))
    req=dict(sid=sid,turn="new",prompt="目标1")
    s.check(pid,req,gate)
    append(path,turn(2))
    with pytest.raises(ValueError):
        s.check(pid,req,gate)


def test_lost_notifications_and_pause(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1)+turn(2)+turn(3))
    list(s.cycle(full=False))
    assert len(bodies(store,pid))==6
    s.pause()
    grant_id=grant(store,pid)
    p=store.workspace.generate(pid,grant_id,"目标3")
    assert "暂停" in p.body and "KEY3" in p.body


def test_return_without_prior_delivery_is_idempotent(lab,store,pid):
    c=next(iter(store.labels(pid,"category")))
    assert save_return(store,pid,"全新方案采用 候选。",c)[0]
    assert not save_return(store,pid,"全新方案采用 候选。",c)[0]
    assert len(bodies(store,pid))==1
    assert store.workspace.local(pid)[0].state=="candidate"


def test_packaged_capture_path(store,pid,tmp_path):
    from continuum_m1.acceptance import smoke_capture
    assert smoke_capture(store,pid,tmp_path)


def test_capture_screens(lab,store,pid,qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication,QTabWidget
    from continuum_m1.widgets import STYLE
    from continuum_m1.capture_ui import CaptureSheet,ReturnSheet
    from continuum_m1.window import Window
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    app=QApplication.instance()
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    w=Window(store)
    qtbot.addWidget(w)
    def show(widget,file):
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        widget.show()
        app.processEvents()
        if os.environ.get("M4_SHOTS"):
            widget.grab().save(str(Path(".build")/(file+".png")))
    show(w,"m4-home")
    sheet=CaptureSheet(w.capture_ui)
    show(sheet,"m4-settings")
    tabs=sheet.findChild(QTabWidget)
    tabs.setCurrentIndex(2)
    show(sheet,"m4-activity")
    assert sheet.table.rowCount()==1
    sheet.close()
    result=ReturnSheet(w)
    show(result,"m4-return")
    result.close()
    w.close()


def test_pausing_cannot_cover_an_unprocessed_turn(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    append(path,turn(2))
    s.pause()
    with pytest.raises(ValueError):
        s.check(pid)
    assert len(bodies(store,pid))==2


def test_capture_detects_real_handoff_reference(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"每包上限为 9 条。"))
    s.scan()
    grant_id=grant(store,pid)
    w=store.workspace
    preview=w.generate(pid,grant_id,"核对每包上限")
    receipt=w.release(preview,"copy",lambda body:None)
    append(path,turn(2,preview.body+"\n每包上限改为 7 条。","建议每包上限改为 18 条。"))
    s.scan()
    assert store.one("SELECT delivery FROM result_link")[0]==receipt
    assert "可核实的项目背景" not in str(bodies(store,pid))
    assert [i.claim.value for i in w.local(pid) if i.state=="active"]==["7条"]


def test_source_changes_conflicts_and_nested_scope(lab,store,pid):
    s,root,path,now=lab
    append(path,turn(1,"颜色采用 红色。")+turn(2,"颜色采用 蓝色。"))
    s.scan()
    assert next(iter(s.cursors.values()))[1]["delta"]["未决"]==2
    assert not any(i.state=="active" for i in store.workspace.local(pid))
    (root/".git").mkdir()
    append(path,turn(3,"颜色改为 绿色。"))
    s.scan()
    assert s.problem and "绿色" not in str(bodies(store,pid))


def test_unauthorized_future_new_project(lab,store,pid,tmp_path):
    s,root,path,now=lab
    append(path,turn(1))
    s.scan()
    receiver=grant(store,pid)
    another=path.with_name("other.jsonl")
    another.write_bytes(head(root,"new thread")+turn(2))
    s.scan()
    assert len(store.sessions(pid))==2
    values=store.workspace.permitted_items(pid,receiver,"")
    assert [x.claim.value for x in values if x.state=="active"]==["KEY1"]
