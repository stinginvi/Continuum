"""手动来源解析。切分时保留正文原始换行，匹配时才统一换行。"""
from dataclasses import dataclass
from pathlib import Path
import re

LIMIT = 10 * 1024 * 1024
ROLES = {"用户": "user", "助手": "assistant", "工具": "tool", "未知": "unknown"}
NAMES = {v: k for k, v in ROLES.items()}
from .agents.registry import PLATFORMS
ROLE = r"用户|助手|工具|未知|user|assistant|tool|unknown"
HEADER = re.compile(rf"^##\s+([MmHh]\d+)\s+({ROLE})\s*$", re.I)
INLINE = re.compile(rf"^({ROLE})[ \t]*[：:] ?(.*)$", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")
ATTACHMENT = re.compile(r"!\[[^\]]*]\(|\[(?:附件|attachment)(?:[：: ][^]]*)?]|<file\b|^# Files (?:mentioned|pasted)", re.I | re.M)
SECRET = re.compile(r"(?i)(?:\b(?:password|api[ _-]?key|token|密码|密钥)\s*[:=：]\s*\S+|\bsk-[\w-]{12,}|-----BEGIN [\w ]*PRIVATE KEY-----|Bearer\s+\S{8,})")


def local_text(path):
    path = Path(path)
    if path.suffix.lower() not in (".txt", ".md"):
        raise ValueError("请选择 UTF-8 的 .txt 或 .md 文件。")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("文件超过 10 MiB，请分批导入同一会话。")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("无法按 UTF-8 读取，请转换文件编码。") from None


def normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def match_text(text):
    # 对话追加后，原末行与下一条的角色标题之间会多一个分隔换行。
    # 只在匹配副本中忽略这一个换行，原始正文和选区不变。
    return normalize(text).removesuffix("\n")


@dataclass(frozen=True)
class Entry:
    role: str
    body: str
    ref: str = ""

    @property
    def missing(self):
        return len(ATTACHMENT.findall(self.body))

    @property
    def restricted(self):
        return self.role in ("unknown", "tool") or bool(SECRET.search(self.body))


def parse(text):
    if len(text.encode("utf-8")) > LIMIT or "\0" in text:
        raise ValueError("请检查空字符或将内容拆分到每批 10 MiB 以内。")
    entries, lines, refs = [], [], set()
    role, ref, fence = "unknown", "", ""

    def flush():
        body = "".join(lines)
        if body.strip():
            if ref and ref in refs:
                raise ValueError("同一批内出现重复消息号，请核对后分批导入。")
            refs.add(ref)
            entries.append(Entry(role, body, ref))
        elif ref:
            raise ValueError("带编号的消息缺少正文，请补齐。")
        lines.clear()

    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", content):
                fence = ""
            lines.append(line)
            continue
        head, item = HEADER.fullmatch(content), INLINE.fullmatch(content)
        if head or item:
            flush()
            ref, name = (head[1].upper(), head[2]) if head else ("", item[1])
            role = ROLES.get(name, name.lower())
            if head:
                continue
            content = item[2]
            line = content + line[len(line.rstrip("\r\n")):]
        marker = FENCE.match(content)
        if marker:
            fence = marker[1]
        lines.append(line)
    flush()
    if not entries or len(entries) > 10000:
        raise ValueError("每批需有 1 到 10,000 条非空消息，请检查内容或分批。")
    return tuple(entries)
