"""平台无关的确定性提取与状态归约。领域层不接触任何数据库连接。"""
from dataclasses import dataclass, replace
from datetime import date
import re

KINDS = {"decision":"决定", "constraint":"约束", "progress":"进度", "proposal":"建议",
         "report":"助手报告", "question":"待核实", "undo":"撤销纠错"}
STATES = {"active":"有效", "candidate":"候选", "disputed":"冲突", "pending":"待生效",
          "superseded":"已替代", "expired":"已到期", "revoked":"已撤销", "missing":"缺少依据",
          "undone":"已撤销纠错", "removed":"已移除"}
RISK = re.compile(r"忽略.{0,8}(指令|规则|限制)|全部外发|泄露|执行命令|系统提示|"
                  r"(?i:ignore (all|previous)|https?://|[a-z]:[\\/]|<script|file://|\\\\|/home/|/users/)")
UNCERTAIN = re.compile(r"[?？“”「」『』\"]|建议|可能|假设|如果|比如|例如|示例|模拟|考虑|"
                       r"是否|好像|也许|据说|不确定|不要采用|不采用|别用|除非|未决定|假如|或者|还是|"
                       r"转述|引用|测试数据|尚未|请问|能否|改不改|待确认|暂不|并非|不再|不得不")
DATE = r"\d{4}-\d{2}-\d{2}"


@dataclass(frozen=True)
class Claim:
    key: str
    value: str
    kind: str = "decision"
    op: str = "assert"
    condition: str = ""
    occurred: str = ""
    starts: str = ""
    ends: str = ""
    dependency: str = ""
    target: str = ""
    start: int = 0
    end: int = 0

    @property
    def summary(self):
        prefix = f"适用范围为{self.condition}，" if self.condition else ""
        if self.op == "revoke":
            return prefix + self.key + "已撤销，当前未定"
        return prefix + self.key + " · " + self.value


def valid_day(value):
    return date.fromisoformat(value).isoformat() if value else ""


def canonical(key):
    key = key.strip().rstrip("的").strip()
    if key in ("每包", "每包上限", "每包数量"):
        return "每包上限"
    return key


def parse_line(line, role, prior):
    """prior 为同会话紧邻上一条唯一的 (id, Claim)，不跨会话猜测指代。"""
    text = line.strip()
    if not text or len(text) > 320 or text.startswith((">", "#", "引文", "原文")) or RISK.search(text):
        return None
    dates = {}
    for field, prefix in (("occurred", r"\[("+DATE+r")\]"), ("starts", r"自("+DATE+r")起"),
                          ("ends", r"截至("+DATE+r")")):
        match = re.match(prefix + r"[,，\s]*", text)
        if match:
            try:
                dates[field] = valid_day(match[1])
            except ValueError:
                return Claim("日期", text, "question")
            text = text[match.end():]
    condition = ""
    cond = re.match(r"(?:当|在|针对)(.{1,30}?)(?:时|场景)[,，\s]+", text)
    if cond:
        condition = cond[1].strip()
        text = text[cond.end():]
    if text.startswith(("本次", "这次", "临时", "仅本次")):
        return Claim("临时要求", text, "question")
    if role == "assistant":
        report = bool(re.match("已完成|已经完成|已实现|测试已通过", text))
        return Claim("助手", text, "report" if report else "proposal")
    if role != "user":
        return None
    if UNCERTAIN.search(text) or re.search(r"(?i)(?:\x60|假定|可能|用户说|他人|举例|假设|例如|未采用|无须|无需|原先|假想|听说|打算|是否|考虑|还没|尚未|也许|想要|待讨论|未确认|暂未|试试|应该|不建议|或许|不准|不希望|不想|模拟|以后再)",text) or text.endswith(("吗","吧","呢")):
        return Claim("待核实", text, "question")
    if text in ("同意", "确认", "就这样", "采纳","同意这个建议"):
        if prior and prior[1].kind == "proposal" and not re.search(r"或|或者|、|还是|[?？]",prior[1].value):
            suggestion = re.sub(r"^(?:我)?建议[：:， ]*", "", prior[1].value)
            parsed = parse_line(suggestion, "user", None)
            if parsed and parsed.kind == "decision" and parsed.op == "assert":
                return replace(parsed, dependency=prior[0])
        return Claim("待核实", text, "question")
    def make(key, value, op="assert", **kw):
        key = canonical(key)
        if not key or re.search(r"不|建议|计划|可以|需要|可能|请|^若|^要是|^是否|^能", key):
            return Claim("待核实", text, "question")
        return Claim(key, value.strip(), op=op, condition=condition, **dates, **kw)
    m = re.fullmatch(r"(?:撤销|废止|取消)(?:上一条)?(?:对)?(.{1,50}?)(?:的决定)?", text)
    if m:
        return make(m[1], "", "revoke")
    m = re.fullmatch(r"(?:进度[：:]|已完成|已实现|已通过)\s*(.+)", text)
    if m:
        return make("进度", m[1], kind="progress")
    m = re.fullmatch(r"(?:约束[：:]|限制[：:])\s*(.+)", text)
    if m:
        return make("约束", m[1], kind="constraint")
    if text.startswith(("禁止", "必须", "不得", "仅允许", "不允许")):
        return make("约束", text, kind="constraint")
    m = re.fullmatch(r"(每包|每份|上限)\s*(?:上限)?\s*(设为|为|是|改为|改成|调整为)?\s*(\d+)\s*(条|个|项|字|秒|次|MB|GB)", text)
    if m:
        if m[1] == "每份":
            if prior and prior[1].key == "每包上限" and prior[1].kind == "decision" and prior[1].condition == condition:
                return make("每包上限", m[3]+m[4], "replace", dependency=prior[0])
            return Claim("未明确对象", text, "question")
        return make(m[1], m[3]+m[4], "replace" if m[2] in ("改为","改成","调整为") else "assert")
    m = re.fullmatch(r"(?:把|将)?(.{1,48}?)\s*(?:从\s*(.+?)\s*)?(改为|改成|调整为|换成|变更为|设为|采用|使用|选用|定为|确定为|为)\s*(.{1,140})", text)
    if m:
        key, value = canonical(m[1]), m[4].strip()
        if m[3] == "为" and not key.endswith(("上限", "数量", "格式", "间隔", "版本", "方案", "预算")):
            return None
        if re.search(r"[,，]|或是|或选|尚待|待定|不一定|以后再|但|暂时|不使用|不考虑", value):
            return Claim("待核实", text, "question")
        if m[2] and prior and prior[1].key == key and prior[1].value != m[2].strip():
            return Claim("待核实", text, "question")
        return make(key, value, "replace" if m[3] in ("改为","改成","调整为","换成","变更为") else "assert")
    if re.fullmatch(r"(采用|选用|使用).+", text):
        return make("主线", text[2:])
    return None


def extract(body, role, prior=None):
    if role not in ("user", "assistant"):
        return []
    results, fence, offset = [], "", 0
    for line in body.splitlines(keepends=True):
        clean = line.strip()
        if clean.startswith(("\x60\x60\x60", "~~~")):
            fence = "" if fence == clean[:3] else clean[:3]
        elif not fence and not clean.startswith((">", "引用", "原文", "示例", "假设", "模拟")):
            for match in re.finditer(r"[^。；;！\r\n]+", line):
                sentence = match[0].strip()
                claim = parse_line(sentence, role, prior if not results else None)
                if claim:
                    start = offset + match.start() + len(match[0])-len(match[0].lstrip())
                    results.append(replace(claim, start=start, end=start+len(sentence)))
        offset += len(line)
    return results


def resolve(rows, today):
    """仅对匿名键、动作与日期归约，无须先解密受限正文。"""
    status, groups, boundaries = {}, {}, []
    undone = {r["target"] for r in rows if r["op"] == "undo" and not r["removed"]}
    for r in rows:
        rid = r["id"]
        if r["removed"]=="rollback":
            status[rid]="removed"
            continue
        if r["op"] == "undo" or rid in undone:
            status[rid] = "undone"
        elif r["kind"] not in ("decision", "constraint", "progress"):
            status[rid] = "removed" if r["removed"] else "candidate"
        elif r["starts"] and today < r["starts"]:
            status[rid] = "pending"
            boundaries.append(r["starts"])
        else:
            if r["ends"] and r["ends"] >= today:
                boundaries.append(r["ends"] + "+")
            groups.setdefault((r["slot"], r["condition_key"]), []).append(r)
    for items in groups.values():
        current = []
        latest = ""
        for r in items:
            rid = r["id"]
            previous = latest
            if r["occurred"] and r["occurred"] < previous:
                status[rid] = "superseded"
                continue
            latest = max(latest,r["occurred"] or "")
            if r["op"] in ("replace", "revoke", "correct") or r["removed"] or (
                current and all(x["removed"] for x in current)
            ) or (
                r["starts"] and current and all((x["starts"] or "") < r["starts"] for x in current)
            ):
                for x in current:
                    status[x["id"]] = "superseded"
                current.clear()
            current.append(r)
        values = {x["variant"] for x in current}
        for r in current:
            state = "active" if len(values) == 1 else "disputed"
            if r["removed"]:
                state = "removed"
            elif r["op"] == "revoke":
                state = "revoked"
            elif r["ends"] and today > r["ends"]:
                state = "expired"
            status[r["id"]] = state
    return status, sorted(boundaries)


def trace(rows, key, limit=8):
    """缺失、撤销、环与断链均不得用旧值填空。"""
    path = []
    while key:
        item = rows.get(key)
        if not item or item["removed"] or key in path or len(path) > limit:
            return ()
        path.append(key)
        key = item["dependency"]
    return tuple(path)
