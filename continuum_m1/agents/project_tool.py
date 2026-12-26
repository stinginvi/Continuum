"""仅管理当前项目中完全由本程序创建、内容未经修改的工具配置。"""
import json
import os
from pathlib import Path
import tomllib
from .codex import clean_path, directory, file_hash, fingerprint


class ProjectTool:
    def __init__(self,exe):
        self.exe=Path(exe).absolute()

    def path(self,link):
        return clean_path(directory(link["manifest"]["root"])/".codex"/"config.toml")

    def contents(self,link):
        command=json.dumps(self.exe.as_posix(),ensure_ascii=False)
        text=f'# Continuum {link["id"]}\n[mcp_servers.continuum]\ncommand = {command}\n'
        if tomllib.loads(text)["mcp_servers"]["continuum"]["command"]!=self.exe.as_posix():
            raise ValueError("工具路径不合法。")
        return text.encode("utf8")

    def inspect(self,link):
        path=self.path(link)
        if path.exists() or not path.parent.is_dir():
            raise ValueError("项目配置已存在或目录不可用，不会覆盖。")
        return dict(content=fingerprint(self.contents(link)),exe=file_hash(clean_path(self.exe)))

    def install(self,link,stamp):
        if self.inspect(link)!=stamp:
            raise ValueError("工具或项目配置已经变化。")
        with self.path(link).open("xb") as f:
            f.write(self.contents(link))
            f.flush()
            os.fsync(f.fileno())
        if not self.verify(link,stamp):
            raise ValueError("工具配置回读失败。")

    def verify(self,link,stamp):
        try:
            path=self.path(link)
            return (path.is_file() and path.stat().st_nlink==1 and path.stat().st_size<16384
                    and file_hash(path)==stamp["content"]==fingerprint(self.contents(link))
                    and file_hash(clean_path(self.exe))==stamp["exe"])
        except (ValueError,OSError):
            return False

    def remove(self,link,stamp):
        path=self.path(link)
        if not path.exists():
            return
        if not path.is_file() or path.stat().st_nlink!=1 or file_hash(path)!=stamp["content"]:
            raise ValueError("工具许可已停用，项目配置有其他改动，已保留供核对。")
        path.unlink()
