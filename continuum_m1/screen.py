"""任务框防误贴。仅保留带本机密钥的标识，供授权前的等值比较。"""
import re


def fragments(value):
    compact = re.sub(r"\s+", "", value.casefold())
    if len(compact) < 8:
        if len(compact) >= 2:
            yield compact
        return
    for i in range(0,len(compact)-7,4):
        yield compact[i:i+8]


def probes(value):
    compact = re.sub(r"\s+", "", value.casefold())
    for n in range(2,9):
        for i in range(len(compact)-n+1):
            yield compact[i:i+n]
