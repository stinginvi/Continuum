"""Windows 生命周期适配。仅在本人确认后修改当前用户的一项 Run 值。"""
import base64
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
import winreg
import win32api
import win32event
import win32security
import pywintypes

from .lifecycle import Registration, Report
from .local_pipe import logon, owned, security

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVAL = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = "Continuum.Watch"
VERSION = "life1"


def session():
    value=wintypes.DWORD()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(),ctypes.byref(value)):
        raise OSError("无法确定当前登录会话。")
    return str(value.value)


def retry_file(fn):
    for attempt in range(5):
        try:
            return fn()
        except PermissionError:
            if attempt==4:
                raise
            time.sleep(.006)


def write_lines(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp=path.with_name(uuid.uuid4().hex+".tmp")
    try:
        with tmp.open("x", encoding="utf8",newline="\n") as f:
            f.write("\n".join(values)+"\n")
            f.flush()
            os.fsync(f.fileno())
        retry_file(lambda:os.replace(tmp,path))
    finally:
        tmp.unlink(missing_ok=True)


def read_lines(path):
    if not path.exists():
        return []
    if path.stat().st_size>32768:
        raise ValueError("本地生命周期登记异常。")
    return retry_file(lambda:path.read_text(encoding="utf8")).splitlines()


def encode(text):
    return base64.b64encode(str(text).encode()).decode("ascii")


def decode(text):
    return base64.b64decode(text,validate=True).decode()


def process_matches(pid,path):
    try:
        with owned(win32api.OpenProcess(0x1000,False,pid)) as h:
            sid=win32security.ConvertSidToStringSid
            if sid(logon(h))!=sid(logon(win32api.GetCurrentProcess())):
                return False
            n=wintypes.DWORD(32768)
            image=ctypes.create_unicode_buffer(n.value)
            if not ctypes.windll.kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(int(h)),0,image,ctypes.byref(n)):
                return False
            return Path(image.value).resolve()==path.resolve()
    except (pywintypes.error,OSError,StopIteration):
        return False


class Startup:
    def get(self,key):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,winreg.KEY_READ) as handle:
                return winreg.QueryValueEx(handle,NAME)
        except FileNotFoundError:
            return None

    def install(self,command):
        if len(command)>260 or self.get(RUN) is not None:
            raise ValueError("登录项冲突或安装路径过长，未覆盖。")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,RUN,0,winreg.KEY_SET_VALUE|winreg.KEY_QUERY_VALUE) as handle:
            try:
                winreg.QueryValueEx(handle,NAME)
            except FileNotFoundError:
                winreg.SetValueEx(handle,NAME,0,winreg.REG_SZ,command)
            else:
                raise ValueError("同名登录项已存在。")

    def remove(self,command):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN,0,winreg.KEY_QUERY_VALUE|winreg.KEY_SET_VALUE) as handle:
            if winreg.QueryValueEx(handle,NAME)!=(command,winreg.REG_SZ):
                raise ValueError("登录项已变化，未删除。")
            winreg.DeleteValue(handle,NAME)


class WindowsLifecycle:
    def __init__(self,base,root=None,startup=None):
        self.base=Path(base)
        self.folder=self.base/session()
        self.root=(Path(root) if root else Path(sys.executable).parent).resolve()
        self.program=self.root/"continuum-watch.exe"
        self.policy=self.base/"follow.v1"
        self.owner=self.folder/"main.v1"
        self.state=self.folder/"watch.v1"
        self.command=f'"{self.program}" --watch'
        self.startup=startup or Startup()
        self.child=None

    def ensure_bundle(self):
        if not getattr(sys,"frozen",False) or not self.program.is_file() or self.program.resolve()!=self.program:
            raise ValueError("请使用完整的 Windows 目录包。")

    def occupied(self):
        return self.startup.get(RUN) is not None

    def disabled(self):
        value=self.startup.get(APPROVAL)
        return bool(value and (value[1]!=winreg.REG_BINARY or not value[0] or value[0][0] not in (2,6)))

    def owned(self):
        return self.startup.get(RUN)==(self.command,winreg.REG_SZ)

    def register(self):
        self.startup.install(self.command)

    def release_previous(self,old):
        if self.config()!=old or not old.root.is_absolute():
            raise ValueError("登记已变化，请重新检测。")
        command='"'+str(old.root/"continuum-watch.exe")+'" --watch'
        if self.occupied() and self.startup.get(RUN)!=(command,winreg.REG_SZ):
            raise ValueError("同名登录项与原登记不符，已保留。")
        self.stop(old)
        if self.occupied():
            self.startup.remove(command)
        self.forget(old)

    def unregister(self):
        self.startup.remove(self.command)

    def config(self):
        data=read_lines(self.policy)
        if not data:
            return None
        if len(data)!=6 or data[0]!=VERSION or not re.fullmatch("[a-f0-9]{32}",data[1]):
            raise ValueError("无法确认现有联动登记。")
        return Registration(data[1],Path(decode(data[2])),data[3],decode(data[4]),data[5])

    def save(self,cfg):
        if self.policy.exists():
            raise ValueError("已有联动登记，请核实后重试。")
        write_lines(self.policy,[VERSION,cfg.generation,encode(cfg.root),cfg.package,encode(cfg.cli),cfg.digest])

    def forget(self,expected):
        if self.config()!=expected:
            raise ValueError("联动状态已变化，请刷新。")
        self.policy.unlink()

    def announce(self,generation,cycle,mode):
        write_lines(self.owner,[VERSION,generation,str(os.getpid()),cycle,mode])

    def report(self,config):
        r=read_lines(self.state)
        if (len(r)!=13 or r[:2]!=[VERSION,config.generation] or
                not -1<=time.time()-int(r[5])/1000<=6 or not process_matches(int(r[2]),self.program)):
            return None
        return Report(config.generation,r[3],r[4],int(r[12]))

    def start(self):
        self.child=subprocess.Popen([str(self.program),"--watch"],cwd=self.root,
            creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    def stop(self,config):
        try:
            with owned(win32event.OpenEvent(2,False,"Local\\Continuum.Stop."+config.generation)) as signal:
                win32event.SetEvent(signal)
        except pywintypes.error as exc:
            if exc.winerror!=2:
                raise OSError("无法通知守护停止。") from exc


class Wake:
    """仅可请求显示已有窗口，不传递参数或档案数据。"""
    def __init__(self):
        sid=win32security.ConvertSidToStringSid(logon(win32api.GetCurrentProcess()))
        self.event=win32event.CreateEvent(security(),False,False,"Local\\Continuum.Show."+sid)
        self.existing=win32api.GetLastError()==183

    def send(self):
        win32event.SetEvent(self.event)

    def received(self):
        return win32event.WaitForSingleObject(self.event,0)==win32event.WAIT_OBJECT_0

    def close(self):
        self.event.Close()
