"""内存检索与按子任务编排。输入仅允许已通过范围校验的记录。"""
from dataclasses import dataclass
import re
from collections import defaultdict

from .contracts import DeliveryItem
from .domain import KINDS, Claim, RISK


@dataclass(frozen=True)
class Item:
    id: str
    claim: Claim
    state: str
    ref: str
    path: tuple
    topic: bool = False


@dataclass(frozen=True)
class Preview:
    project: str
    branch: str
    recipient: str
    version: tuple
    task: str
    limit: int
    topic: str
    day: str
    body: str
    evidence: tuple
    gaps: tuple
    blocked: bool
    excluded: tuple = ()
    items: tuple = ()


def terms(text):
    text = text.casefold()
    words = set(re.findall(r"[a-z0-9_./+#-]+",text))
    for token in re.findall(r"[\u3400-\u9fff]+",text):
        words.update(token[i:i+2] for i in range(len(token)-1))
        if len(token)==1:
            words.add(token)
    return words - {"继续","请问","如何","确认","当前","项目","一下","完善","我们","需要","关于","进行"}


def tasks(raw):
    return [s.strip() for s in re.split(r"[、；;\n。]|以及|并且|[,，]\s*(?:再|然后|同时|并)?",raw) if s.strip()] or [raw]


class Index:
    def __init__(self, items):
        self.by_term = defaultdict(set)
        self.items = {i.id:i for i in items}
        self.keys = {}
        for item in items:
            self.keys[item.id] = terms(item.claim.key)
            for token in terms(item.claim.summary + " " + item.ref):
                self.by_term[token].add(item.id)

    def find(self, query, fulltext=()):
        score = defaultdict(int)
        for key in fulltext:
            score[key] += 6
        for token in terms(query):
            for key in self.by_term.get(token, ()):
                score[key] += 4 if token in self.keys[key] else 1
        for item in self.items.values():
            c = item.claim
            if item.ref.casefold() in query.casefold():
                score[item.id] += 50
            if c.key.casefold() in query.casefold():
                score[item.id] += 20
            if len(query) <= 2 and query.casefold() in c.summary.casefold():
                score[item.id] += 8
            if item.topic:
                score[item.id] += 3
        return [self.items[k] for k in sorted(score, key=lambda k:(-score[k], k))]


def compose(task, items, limit, excluded, search=None, *, ordered=False):
    parts = tasks(task)
    history = bool(re.search("历史|过去|之前|沿革|变更过程|曾经",task))
    candidates = [i for i in items if (i.state == "active" or (history and i.state in
                  ("superseded","expired","revoked"))) and not RISK.search(i.claim.summary)]
    index = Index(candidates)
    fulltext = search.matches(candidates,parts) if search else {}
    chosen, gaps, used = [], [], set()
    for n, part in enumerate(parts,1):
        hits = index.find(part,fulltext.get(part,()))
        if not hits and re.fullmatch(r"(?:请)?(?:继续|接着做|继续项目|继续开发|汇总项目现状|项目现状)",part):
            hits = candidates
        if not hits:
            gaps.append(f"第 {n} 项缺少可核实依据，请先核实再执行。")
        for item in hits:
            identity = (item.claim.summary, item.state)
            if identity not in used:
                chosen.append(item)
                used.add(identity)
    if chosen:
        for item in candidates:
            if item.claim.kind == "constraint" and item not in chosen:
                chosen.append(item)
    lines = ["本次任务", task, "", "可核实的项目背景"]
    rendered = []
    for item in chosen:
        if item.id in excluded and item.claim.kind != "constraint":
            gaps.append("部分依据已手动排除，相关内容请先核实。")
            continue
        number = len(rendered)+1
        title = KINDS[item.claim.kind] if item.state=="active" else "历史记录，非现行"
        summary = item.claim.summary
        if item.claim.key == title and not item.claim.condition:
            summary = item.claim.value
        entry=DeliveryItem(number,f"{title}  {summary}",item.id,item.path)
        rendered.append(entry)
        lines.append(f"〔{entry.number}〕{entry.text}")
    evidence=[i.primary for i in rendered]
    if not evidence:
        lines.append("当前范围内没有足够依据。")
    if gaps:
        lines.extend(["","需核实",*dict.fromkeys(gaps)])
    body = "\n".join(lines)
    if len(body)>limit and history:
        # 先舍弃历史说明，保留唯一进度和必要约束。仍超限时拒绝逐字截断。
        kept = [i for i in chosen if i.id in evidence and i.state=="active"]
        if kept and len(kept)<len(evidence):
            lines = ["本次任务",task,"","可核实的项目背景"]
            rendered=[DeliveryItem(n,f"{KINDS[i.claim.kind]}  {i.claim.summary}",i.id,i.path)
                      for n,i in enumerate(kept,1)]
            evidence=[i.primary for i in rendered]
            lines.extend(f"〔{i.number}〕{i.text}" for i in rendered)
            gaps.append("历史说明超出篇幅，请另行核实历史。")
            body = "\n".join([*lines,"","需核实",*dict.fromkeys(gaps)])
    if len(body)>limit:
        return "", (), ("必要内容超过长度限制，请改用详细版或拆分任务。",), True
    return body, tuple(rendered if ordered else evidence), tuple(dict.fromkeys(gaps)), not evidence
