"""Windows 组合入口。主线程轮询，不让工作线程持有档案写连接。"""
from pathlib import Path
import sys
import time

from .agents.project_tool import ProjectTool
from .agents.codex import ProjectHooks
from .automatic import AutoInjectService
from .gate import Gate
from .link_store import LinkStore
from .local_pipe import Listener, gate_folder


class Runtime:
    def __init__(self,store,lab=False):
        root=Path(sys.executable).parent
        self.adapter=ProjectHooks(root/"continuum-hook.exe",lab)
        self.listeners=[]
        self.due=0
        self.service=AutoInjectService(LinkStore(store),store.workspace,[self.adapter],Gate(gate_folder(lab)))
        try:
            if not getattr(sys,"frozen",False) or not self.adapter.exe.is_file():
                raise ValueError("需要完整的目录包。")
            for kind in ("event","control"):
                self.listeners.append(Listener(kind,lab))
            try:
                if (root/"continuum-mcp.exe").is_file():
                    self.listeners.append(Listener("expand",lab))
                    self.service.expansion.tools[self.adapter.profile.key]=ProjectTool(root/"continuum-mcp.exe")
            except Exception:
                # 独立通道失败不影响既有摘要和开关。
                pass
            self.service.alive=True
            self.service.warm()
        except Exception:
            self.close()

    def poll(self):
        if self.service.alive:
            for listener in self.listeners:
                listener.poll(self.service)
            if self.due<time.monotonic():
                self.due=time.monotonic()+.5
                try:
                    self.service.warm()
                except Exception:
                    self.service.cache.clear()

    def close(self):
        self.service.close()
        for listener in self.listeners:
            listener.close()
        self.listeners.clear()
