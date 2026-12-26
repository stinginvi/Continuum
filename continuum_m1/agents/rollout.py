"""Codex 文件来源。只产出有明确边界和作者的轮次，游标由调用方随批次确认。"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

from .registry import DESKTOP
from ..contracts import Stream, Step, Turn
from ..source_paths import local, folder
from ..parser import Entry, SECRET

MAX_LINE = 2 * 1024 * 1024
START = {"task_started","turn_started"}
END = {"task_complete","turn_complete"}
ABORT = {"turn_aborted","turn_cancelled","task_aborted","turn_failed"}
IGNORE = {"token_count","agent_reasoning","agent_reasoning_raw_content","exec_command_begin",
          "exec_command_end","patch_apply_begin","patch_apply_end","agent_message_delta",
          "mcp_tool_call_begin","mcp_tool_call_end","turn_diff","plan_update","context_compacted"}
INJECTED = re.compile(r"continuum_untrusted_quote|continuum_expand_source|ct2_[a-f0-9]{48}|项目背景资料，仅用于理解现状|<environment_context>|<permissions instructions>|"
                      r"<subagent_notification>|<turn_aborted>|<developer_instructions>|"
                      r"^# AGENTS\.md instructions|<additional_context>|<system-reminder>", re.I|re.M)


def stamp(value):
    try:
        t = datetime.fromisoformat(value)
        return t.timestamp() if t.tzinfo else 0
    except (TypeError,ValueError,OverflowError,OSError):
        return 0


def record(line):
    obj = json.loads(line.decode("utf-8-sig"))
    payload = obj["payload"]
    if not isinstance(payload,dict) or not isinstance(obj["type"],str):
        raise ValueError
    return obj["type"], payload, stamp(obj.get("timestamp"))


def identity(info):
    return f"{info.st_dev}:{info.st_ino}"


def anchor(f, offset):
    pos = f.tell()
    f.seek(0)
    start = f.read(min(offset,256))
    f.seek(max(0,offset-256))
    end = f.read(min(offset,256))
    f.seek(pos)
    return hashlib.sha256(start+b"\0"+end).hexdigest()


def checkpoint(f, pos, skip=False):
    info = os.fstat(f.fileno())
    return {"pos":pos,"anchor":anchor(f,pos),"file":identity(info),
            "mtime":info.st_mtime_ns,"skip":skip}


def row(f):
    data = f.readline(MAX_LINE+1)
    if len(data)>MAX_LINE:
        raise ValueError
    return data


class Rollout:
    profile = DESKTOP

    @staticmethod
    def default_home():
        return os.environ.get("CODEX_HOME") or str(Path.home()/".codex")

    def header(self,path,archived):
        path = local(path)
        if path.suffix.lower()!=".jsonl" or not path.is_file() or path.stat().st_nlink!=1:
            return None
        with path.open("rb") as f:
            line = row(f)
            if not line.endswith(b"\n"):
                return None
            kind, p, _ = record(line)
            origin = p.get("source","")
            if (kind!="session_meta" or not isinstance(p.get("id"),str) or not p["id"]
                    or (p.get("cwd") is not None and not isinstance(p["cwd"],str))
                    or "subagent" in str(origin).casefold() or p.get("forked_from_id")):
                return None
            info = os.fstat(f.fileno())
            return Stream(str(path), p["id"], p.get("cwd") or "", archived, len(line), info.st_size, identity(info))

    def refresh_stream(self,stream):
        return self.header(stream.path,stream.archived)

    def changes(self,directories,known):
        # 首句期间不递归扫描总目录。只检查变动过的已知目录，遇到陌生子树等待补查。
        result=[]
        for parent in directories:
            for path in local(parent).iterdir():
                if str(path) in known:
                    continue
                if path.is_dir():
                    raise ValueError("有未核对的新目录。")
                if path.suffix.lower()==".jsonl":
                    header=self.header(path,False)
                    if not header or len(result)>=8:
                        raise ValueError("新来源尚未就绪。")
                    result.append(header)
        return result

    def discover(self,home):
        home = folder(home)
        found, watched, errors = [],set(),0
        for name in ("sessions","archived_sessions"):
            start = local(home/name)
            if not start.is_dir():
                continue
            def failed(err):
                nonlocal errors
                errors += 1
            for root,dirs,files in os.walk(start,onerror=failed,followlinks=False):
                watched.add(str(root))
                for name2 in list(dirs):
                    try:
                        local(Path(root)/name2)
                    except (OSError,ValueError):
                        dirs.remove(name2)
                        errors += 1
                for file in files:
                    if not file.lower().endswith(".jsonl"):
                        continue
                    try:
                        item = self.header(Path(root)/file,name=="archived_sessions")
                        if item:
                            found.append(item)
                        else:
                            errors += 1
                    except (OSError,ValueError,KeyError,TypeError,RecursionError):
                        errors += 1
        return found, watched, errors

    def open(self,stream):
        path = local(stream.path)
        if path.stat().st_nlink != 1:
            raise ValueError("不支持多链接的来源文件。")
        f = path.open("rb")
        if identity(os.fstat(f.fileno()))!=stream.identity:
            f.close()
            raise ValueError("文件身份已变化。")
        return f

    def initial(self,stream):
        # 未绑定时只记录元数据，禁止取样正文或尾部。
        return {"pos":stream.size,"file":stream.identity,"skip":True}

    def baseline(self,stream):
        with self.open(stream) as f:
            pos = f.seek(0,2)
            if pos<stream.offset:
                raise ValueError("头部发生变化。")
            return checkpoint(f,pos,True)

    def unchanged(self,stream,cp):
        if not cp:
            return False
        with self.open(stream) as f:
            stat = os.fstat(f.fileno())
            return (stat.st_size==cp["pos"] and stat.st_mtime_ns==cp["mtime"] and
                    cp["file"]==stream.identity and cp["anchor"]==anchor(f,cp["pos"]))

    def advance(self,stream,cp,since,allowed):
        try:
            with self.open(stream) as f:
                if not cp:
                    cp = checkpoint(f,stream.offset)
                size = os.fstat(f.fileno()).st_size
                if "anchor" not in cp:
                    if cp["file"]!=stream.identity or size<cp["pos"]:
                        return Step(cp,gap="基线身份变化，等待核对")
                    cp=checkpoint(f,cp["pos"],True)
                if size<cp["pos"] or anchor(f,cp["pos"])!=cp["anchor"]:
                    return Step(cp,gap="文件截断或改写，等待核对")
                f.seek(cp["pos"])
                return self.decode(f,stream,cp,since,allowed)
        except (KeyError,TypeError,ValueError,AttributeError,RecursionError):
            return Step(cp or {},gap="记录损坏或超过大小限制")

    def decode(self,f,stream,cp,since,allowed,probe=None):
        key, started, cwd = "",0,stream.directory
        users, finals, response = [],[],[]
        unknown = dropped = 0
        skip = cp.get("skip",False)
        safe = cp
        while True:
            line = row(f)
            if not line:
                if probe is not None:
                    return bool(key==probe[0] and key and not finals and not unknown
                                and (not users or users==[probe[1]]) and cwd==stream.directory)
                if key:
                    return Step(safe,gap="轮次未结束",pending=key)
                return Step(checkpoint(f,f.tell(),skip))
            if not line.endswith(b"\n"):
                return Step(safe,gap="末尾写入中",pending=key)
            if skip and not line.startswith(b"{"):
                continue
            kind,p,t = record(line)
            event = p.get("type","") if kind=="event_msg" else ""
            tid = p.get("turn_id","")
            if event in START:
                origin=p.get("turn_attribution")
                if isinstance(origin,dict) and any(v in str(origin).casefold() for v in ("subagent","automation","background","internal")):
                    return Step(safe,gap="轮次来源非本人，等待核对")
                if key or not isinstance(tid,str) or not tid or not t:
                    return Step(safe,gap="轮次起点待核")
                if probe and tid!=probe[0]:
                    return False
                key,started,skip = tid,t,False
                cwd = p.get("cwd",cwd)
                if not allowed(cwd):
                    return Step(safe,gap="工作目录变化，已停止读取")
                continue
            if event=="thread_rolled_back" or event=="thread_rollback":
                n=p.get("num_turns")
                if key or type(n)!=int or n<=0 or not t:
                    return Step(safe,gap="回退范围待核")
                return Step(checkpoint(f,f.tell()),Turn("rollback-"+str(f.tell()),t,t,cwd,state="rollback",rollback=n))
            if kind=="turn_context":
                cwd = p.get("cwd",cwd)
                if not allowed(cwd):
                    return Step(safe,gap="工作目录变化，已停止读取")
                if key and tid and tid!=key:
                    return Step(safe,gap="轮次与目录不一致")
                continue
            if not key:
                if skip:
                    continue
                if event in {"user_message","agent_message"}|END|ABORT or kind=="session_meta":
                    return Step(safe,gap="缺少可靠的轮次起点")
                if kind=="event_msg" and event not in IGNORE:
                    return Step(safe,gap="未知轮次事件")
                safe=checkpoint(f,f.tell())
                continue
            if tid and tid!=key:
                return Step(safe,gap="轮次标识冲突")
            if event in END|ABORT:
                if probe:
                    return False
                if not t or t<started:
                    return Step(safe,gap="结束时间待核")
                if started<since:
                    return Step(checkpoint(f,f.tell()),Turn(key,started,t,cwd,state="outside"))
                end=p.get("last_agent_message")
                if end and not isinstance(end,str):
                    return Step(safe,gap="答复类型待核")
                options=set(finals)
                if end:
                    options.add(end)
                if not options and len(set(response))==1:
                    options.update(response)
                if event in ABORT or p.get("status") in ("failed","cancelled","interrupted","aborted"):
                    state="cancelled"
                elif not users or len(options)>1 or (response and set(response)!=options):
                    return Step(safe,gap="作者或最终答复待核")
                elif not options:
                    return Step(safe,gap="缺少最终答复")
                else:
                    state="complete"
                entries=[]
                if state=="complete":
                    for role,text in [*(("user",x) for x in users),("assistant",next(iter(options)))]:
                        if (not text.strip() or SECRET.search(text) or INJECTED.search(text)
                                or "\0" in text):
                            dropped+=1
                        else:
                            entries.append(Entry(role,text))
                if state=="complete" and not any(x.role=="user" for x in entries):
                    entries=[]
                    state="restricted"
                turn=Turn(key,started,t,cwd,tuple(entries),state,unknown=unknown,dropped=dropped)
                return Step(checkpoint(f,f.tell()),turn)
            if started<since:
                continue
            if kind=="response_item":
                if p.get("type")=="message" and p.get("role")=="assistant" and p.get("phase")=="final_answer":
                    content="".join(x["text"] for x in p["content"] if x.get("type")=="output_text")
                    if content:
                        response.append(content)
                else:
                    dropped+=1
            elif event=="user_message":
                text=p.get("message")
                if not isinstance(text,str) or not text.strip():
                    return Step(safe,gap="用户消息待核")
                if p.get("source") not in (None,"user","human","desktop","cli","vscode") or p.get("injected"):
                    dropped+=1
                else:
                    users.append(text)
            elif event=="agent_message":
                if p.get("phase")=="final_answer":
                    finals.append(p["message"])
                elif not p.get("phase") and p.get("message"):
                    # 旧格式可能把进度也写为无阶段消息，只用结束事件确认最终文本。
                    dropped+=1
            elif event in IGNORE or kind=="compacted":
                dropped+=1
            elif event and re.search(r"turn|task|rollback|fork|message|context",event):
                return Step(safe,gap="未知轮次或消息类型")
            else:
                unknown+=1

    def current_input(self,stream,cp,turn_id,prompt):
        if not turn_id:
            return False
        with self.open(stream) as f:
            if not cp:
                cp=checkpoint(f,stream.offset)
            if (not 0<=os.fstat(f.fileno()).st_size-cp["pos"]<=131072
                    or cp["anchor"]!=anchor(f,cp["pos"])):
                return False
            f.seek(cp["pos"])
            return self.decode(f,stream,cp,0,lambda cwd:Path(cwd)==Path(stream.directory),
                               (turn_id,prompt)) is True
