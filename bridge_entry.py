"""两个轻量客户端共用启动代码。钩子不依赖 Qt 或主档案。"""
import time
START=time.monotonic()
import json
from pathlib import Path
import sys
import threading
import os


def hook(args,lab):
    from continuum_m1.agents.codex import CodexProtocol
    from continuum_m1.gate import Gate
    from continuum_m1.local_pipe import gate_folder,request
    import re
    if len(args)!=1 or not re.fullmatch("[0-9a-f]{32}",args[0]):
        return
    owner=args[0]
    gate=Gate(gate_folder(lab))
    if not gate.path.exists():
        return
    try:
        raw=sys.stdin.buffer.read(1024*1024+1)
        if len(raw)>1024*1024:
            raise ValueError
        data=json.loads(raw.decode("utf-8-sig"))
        event=CodexProtocol.decode(data)
    except Exception:
        gate.pause()
        return
    ticket=gate.take(event,owner)
    if not ticket:
        return
    sid,epoch=ticket
    if event.kind=="submit" and (not event.turn or not event.prompt):
        return
    if not event.cwd or Path(event.cwd).resolve()!=Path.cwd().resolve():
        return
    until=min(START+1.75,time.monotonic()+1.45)
    args=dict(connection=owner,sid=sid,epoch=epoch)
    payload=dict(args,kind=event.kind,cwd=event.cwd,turn=event.turn,prompt=event.prompt)
    response=request("event",lab,payload,until)
    if event.kind!="submit" or response.get("epoch")!=epoch or not response.get("text"):
        return
    result=CodexProtocol.encode(response["text"])
    if result and time.monotonic()<until and gate.valid(epoch):
        sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False)+"\n").encode("utf-8"))
        sys.stdout.buffer.flush()
        request("event",lab,dict(args,kind="ack",receipt=response["receipt"]),min(START+1.78,time.monotonic()+.15))


def control(args,lab):
    from continuum_m1.local_pipe import request
    if len(args)!=2 or args[0]!="auto" or args[1] not in ("on","off","status","toggle"):
        print("continuumctl auto status | on | off | toggle")
        return 2
    deadline=time.monotonic()+1.5
    result=request("control",lab,{"verb":"status"},deadline)
    if args[1]!="status":
        result=request("control",lab,{"verb":args[1],"revision":result["revision"]},deadline)
    print(json.dumps(result))
    return int("error" in result)


if __name__=="__main__":
    args=sys.argv[1:]
    lab=args[-1:]==["--lab"]
    if lab:
        args=args[:-1]
    if Path(sys.executable).stem.casefold()=="continuumctl":
        try:
            code=control(args,lab)
        except Exception:
            print("Continuum 服务不可用。")
            code=3
        sys.exit(code)
    timer=threading.Timer(1.8,lambda:os._exit(0))
    timer.daemon=True
    timer.start()
    try:
        hook(args,lab)
    except Exception:
        pass
    finally:
        timer.cancel()
