"""仅用于隔离验收。专用临时库、协议域与固定名称的空项目。"""
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import time

from .archive import Archive, Scope
from .parser import parse
from .runtime import Runtime
from .local_pipe import ROOT
from .automatic import token
from .agents.codex import clean_path


def lab():
    base=ROOT.parents[2]
    report=base/".build"/"m3-acceptance"
    report.mkdir(parents=True,exist_ok=True)
    root=clean_path(base/"Continuum-M3-Lab")
    created=not root.exists()
    if not created and (not root.is_dir() or any(root.iterdir())):
        return 2
    if created:
        root.mkdir()
    stop=report/"stop.lab"
    stop.unlink(missing_ok=True)
    status=report/"report.json"
    def write(data):
        tmp=status.with_suffix(".new")
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
        tmp.replace(status)
    with tempfile.TemporaryDirectory(prefix="Continuum-M3-") as tmp:
        store=Archive(Path(tmp)/"lab.sqlite")
        runtime=None
        cid=None
        data={"status":"initializing"}
        try:
            pid=store.create_project("隔离验收")
            cats=list(store.labels(pid,"category"))
            codes=[secrets.token_hex(5).upper() for _ in range(2)]
            source="用户：青屿发布代号采用 "+codes[0]+"。\n用户：星桥归档代号采用 "+codes[1]+"。\n助手：建议使用另一个版本。"
            sid=store.commit(store.preview(pid,"","Codex","测试来源",parse(source),cats[0]))
            store.commit(store.preview(pid,"","Codex","未选来源",parse("用户：未选代号采用 UNLISTED。"),cats[1]))
            runtime=Runtime(store,True)
            service=runtime.service
            plan=runtime.adapter.inspect(root,token())
            cid=service.connect(pid,store.workspace.branch(pid),runtime.adapter.profile.key,plan,
                                Scope({sid},{cats[0]},False,True),store.version(pid))
            data={"status":"ready","connection":cid,"fingerprints":[hashlib.sha256(c.encode()).hexdigest() for c in codes]}
            last=None
            deadline=time.monotonic()+2400
            due=0
            while time.monotonic()<deadline:
                runtime.poll()
                if time.monotonic()>due:
                    due=time.monotonic()+.1
                    if stop.exists():
                        break
                    state=service.control("status")
                    rows=service.links.recent(pid)
                    if last!=(state,rows):
                        data.update(state=state,events=rows)
                        write(data)
                        last=(state,rows)
                time.sleep(.005)
        except Exception as exc:
            data={"status":"error","class":type(exc).__name__}
            return 3
        finally:
            try:
                if cid:
                    data["state_before_disconnect"]=data.pop("state",None)
                    data["status"]="disconnecting"
                    runtime.service.disconnect(cid)
                    data["state"]=runtime.service.control("status")
                    data["status"]="error" if "class" in data else "disconnected"
            finally:
                if runtime:
                    runtime.close()
                store.close()
                write(data)
                if created:
                    try:
                        root.rmdir()
                    except OSError:
                        # 桌面客户端可能仍将它作为工作目录。不得递归删除。
                        pass
    return 0


def smoke_capture(store,pid,folder,with_ui=False):
    """目录包隔离自检。仅自行创建的文件充当来源，不解析默认主目录。"""
    from datetime import datetime, timezone
    from .capture import Capture
    from .capture_store import CaptureStore
    from .agents.rollout import Rollout
    home=folder/"fixture"
    project=folder/"demo"
    project.mkdir()
    source=home/"sessions"/"demo.jsonl"
    source.parent.mkdir(parents=True)
    capture=Capture(CaptureStore(store,Rollout.profile),Rollout(),lambda:100)
    if with_ui:
        from .agents.codex_discovery import CodexDiscovery
        from .onboarding import install
        from .setup_ui import Wizard
        from .window import Window
        from PySide6.QtCore import Qt

        class FixtureDiscovery(CodexDiscovery):
            def homes(self,previous=""):
                return (str(home),)

        source.write_bytes((json.dumps({"type":"session_meta","payload":{"id":"fixture","cwd":str(project)}})+"\n").encode())
        window=Window(store)
        window.capture_ui.timer.stop()
        install(window,FixtureDiscovery(capture.adapter))
        wizard=Wizard(window.capture_ui)
        wizard.source=str(home)
        wizard.populate(wizard.setup.scan(home)(),"")
        if len(wizard.entries)!=1 or wizard.next.isEnabled():
            return False
        wizard.table.item(0,0).setCheckState(Qt.Checked)
        target=wizard.table.cellWidget(0,3)
        target.setCurrentIndex(target.findData(pid))
        wizard.advance()
        wizard.advance()
        wizard.close()
        loose=source.parent/"loose.jsonl"
        loose.write_bytes((json.dumps({"type":"session_meta","payload":{"id":"loose"}})+"\n").encode())
        wizard=Wizard(window.capture_ui)
        wizard.source=str(home)
        wizard.populate(wizard.setup.scan(home)(),"")
        wizard.tabs.setCurrentIndex(1)
        wizard.no_folder.setChecked(True)
        rows=[i for i in range(wizard.table.rowCount()) if not wizard.table.isRowHidden(i)]
        if len(rows)!=1 or wizard.next.isEnabled():
            return False
        wizard.table.item(rows[0],0).setCheckState(Qt.Checked)
        target=wizard.table.cellWidget(rows[0],3)
        target.setCurrentIndex(target.findData(pid))
        wizard.advance()
        if wizard.include_history.isChecked() or not wizard.include_history.isEnabled():
            return False
        wizard.include_history.setChecked(True)
        if len(wizard.plan.history)!=1 or wizard.plan.history[0][0].thread!="loose":
            return False
        wizard.advance()
        while wizard.batch.work is not None:
            wizard.batch.step()
        if wizard.batch.completed!=1 or wizard.batch.failed:
            return False
        if wizard.setup.thread_targets(home)!={"loose":pid} or capture.config["roots"]!=[str(project)]:
            return False
        wizard.close()
        wizard=Wizard(window.capture_ui)
        wizard.source=str(home)
        wizard.populate(wizard.setup.scan(home)(),"")
        if not wizard.single or not any(wizard.table.item(i,0).checkState()==Qt.Checked
                for i,c in enumerate(wizard.entries) if c.stream.thread=="loose"):
            return False
        wizard.tabs.setCurrentIndex(0)
        if wizard.table.item(0,0).checkState()!=Qt.Checked:
            return False
        wizard.close()
        window.close()
        if not capture.config["enabled"]:
            return False
    else:
        capture.enable(home,[project],False)
        capture.choose(project,pid)
    at=datetime.now(timezone.utc).isoformat()
    data=[("session_meta",dict(id="fixture",cwd=str(project))),
          ("event_msg",dict(type="task_started",turn_id="t1")),
          ("event_msg",dict(type="user_message",message="本机代号采用 FIXTURE77。")),
          ("event_msg",dict(type="task_complete",turn_id="t1",last_agent_message="已接收。"))]
    raw="".join(json.dumps(dict(timestamp=at,type=kind,payload=p),ensure_ascii=False)+"\n" for kind,p in data)
    if with_ui:
        raw=source.read_text(encoding="utf8")+raw.partition("\n")[2]
    source.write_bytes(raw.encode())
    capture.scan()
    capture.scan()
    capture.pause()
    values=[r["body"] for r in store.messages(pid)]
    return (not capture.problem and capture.archived_count==1 and source.read_bytes()==raw.encode() and
            values.count("本机代号采用 FIXTURE77。")==1 and values.count("已接收。")==1)
