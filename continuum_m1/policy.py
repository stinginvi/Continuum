"""可脱离数据库测试的来源匹配及最严范围规则。"""
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Scope:
    sessions: frozenset = frozenset()
    categories: frozenset = frozenset()
    future: bool = False
    enabled: bool = False
    binding: str = ""


def permitted(required, allowed, source_allowed, mode):
    return bool(source_allowed and mode == "summary" and required and required <= allowed)


def overlaps(history, incoming):
    """无号消息只复用有相邻依据且在双方唯一的连续区间。"""
    def pairs(seq):
        return Counter(zip(seq, seq[1:]))

    old, new = pairs(history), pairs(incoming)
    matches = set()
    for i, pair in enumerate(zip(incoming, incoming[1:])):
        if old[pair] == new[pair] == 1:
            matches.update((i, i + 1))
    return matches


def decide_import(old, new, known, blocked, replay):
    matches, existing, seen = overlaps(old, new), set(old), set()
    decisions = []
    for i, (source, body, role) in enumerate(new):
        if source and source in seen:
            raise ValueError("批次内消息号重复，请先核对。")
        seen.add(source)
        if ("body", body) in blocked or (source and ("source", source) in blocked):
            action = "已阻断"
        elif replay or (source and known.get(source) == (body, role)):
            action = "重复"
        elif source:
            action = "修订" if source in known else "新增"
        elif i in matches:
            action = "重复"
        elif new[i] in existing:
            action = "待辨认"
        else:
            action = "新增"
        decisions.append(action)
    return tuple(decisions)


def covered(row,spans,allowed):
    """同一依据覆盖的所有连续片段都须有权。"""
    parts=[s for s in spans.get(row["message"],()) if s["start_cp"]<row["end_cp"]
           and s["end_cp"]>row["start_cp"]]
    if not row["current"] or not parts or parts[0]["start_cp"]>row["start_cp"] or parts[-1]["end_cp"]<row["end_cp"]:
        return set()
    if any(a["end_cp"]!=b["start_cp"] for a,b in zip(parts,parts[1:])):
        return set()
    ids={s["id"] for s in parts}
    return ids if ids<=allowed else set()
