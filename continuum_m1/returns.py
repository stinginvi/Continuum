"""回写用例。引用只作关联，默认助手身份，差异从真正生效的批次读取。"""
from dataclasses import replace
import re
from .parser import parse, Entry, normalize
from .storage import uid

HEADER="本次任务\n"
BACKGROUND="可核实的项目背景"


def deliveries(store,pid,branch):
    return list(store.db.execute("""SELECT id,digest,method,delivered FROM delivery
        WHERE project=? AND branch=? ORDER BY rowid DESC""",(pid,branch)))


def separate(store,pid,branch,text):
    text=normalize(text).strip()
    if re.search(r"continuum_untrusted_quote|continuum_expand_source|ct2_[a-f0-9]{48}",text):
        return "",None
    if store.one("PRAGMA user_version")[0]>=5:
        guards={}
        for prefix,size,digest in store.db.execute("SELECT prefix,size,digest FROM quote_guard WHERE project=?",(pid,)):
            guards.setdefault(prefix,[]).append((size,digest))
        if guards:
            def contains(line):
                for i in range(len(line)):
                    prefix=store.digest("prefix",line[i:i+4])
                    for size,digest in guards.get(prefix,()):
                        if store.digest("quoted",line[i:i+size])==digest:
                            return True
                return False
            text="".join(line for line in text.splitlines(keepends=True) if not contains(line)).strip()
    if HEADER not in text or BACKGROUND not in text:
        return text,None
    prefix,_,rest=text.partition(HEADER)
    if prefix.strip() and not prefix.startswith("采集已暂停"):
        return "",None
    by_hash={}
    for token,digest,_,_ in deliveries(store,pid,branch):
        by_hash.setdefault(digest,[]).append(token)
    lines=text.splitlines(keepends=True)
    length=0
    for line in lines:
        length+=len(line)
        if length>2000:
            break
        tokens=by_hash.get(store.digest(text[:length].rstrip()))
        if tokens:
            return text[length:].strip(),tokens[0] if len(tokens)==1 else None
    return "",None


def strip_return(store,pid,turn):
    items=[]
    token=None
    for entry in turn.messages:
        body,link=separate(store,pid,store.workspace.repo.main(pid),entry.body)
        if link:
            token=link
        if body:
            items.append(replace(entry,body=body))
    return replace(turn,messages=tuple(items)),token


def save_return(store,pid,text,category,delivery=None):
    from .capture_store import changes
    branch=store.workspace.branch(pid)
    rest,matched=separate(store,pid,branch,text)
    if not rest:
        raise ValueError("只有交接引用或无法核实的旧背景，请单独粘贴新回复。")
    if delivery and delivery not in [r[0] for r in deliveries(store,pid,branch)]:
        raise ValueError("原交接已失效，请重新选择。")
    if delivery and matched and matched!=delivery:
        raise ValueError("所选交接与原文指纹不匹配。")
    delivery=delivery or matched
    entries=[]
    for e in parse(rest):
        body,link=separate(store,pid,branch,e.body)
        if not body:
            continue
        role=e.role if e.role!="unknown" else "assistant"
        if role not in ("user","assistant") or "项目背景资料，仅用于理解现状" in body:
            continue
        entries.append(Entry(role,body))
    if not entries:
        raise ValueError("没有可带回的新结果。")
    plan=store.preview(pid,"","其他","带回结果 "+uid()[:10],entries,category)
    if not plan.changes:
        return "",{"重复或阻断":len(entries)}
    with store.write():
        sid=store.commit(plan)
        store.db.execute("INSERT INTO result_link VALUES(?,?,?)",(pid,plan.request_id,delivery or None))
        delta=changes(store,pid,plan.request_id)
    return sid,delta
