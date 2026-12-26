"""最小 stdio 入口。此进程不打开档案，不持有原文授权。"""
import sys
from continuum_m1.mcp_protocol import serve


def call(args,meta):
    import time
    from continuum_m1.local_pipe import request
    return request("expand",False,dict(kind="expand",args=args,meta=meta),time.monotonic()+.75)


if __name__=="__main__":
    serve(sys.stdin.buffer,sys.stdout.buffer,call)
