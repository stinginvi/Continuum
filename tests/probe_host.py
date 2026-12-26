"""独立桌面验证用的无资料模拟工具。不连接主程序，不保存会话 ID 或请求。"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from continuum_m1.mcp_protocol import serve, DENY


def probe(args,meta):
    # 只回报字段存在性，不能以此开启正文交付。
    return dict(ok=True,fixture=True,threadId=bool(meta.get("threadId")),sessionId=bool(meta.get("sessionId")))


if __name__=="__main__":
    serve(sys.stdin.buffer,sys.stdout.buffer,probe)
