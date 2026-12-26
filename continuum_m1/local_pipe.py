"""同登录会话的 Windows 命名管道。客户端与服务端都在发送数据前核对对方。"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import win32api
import win32file
import win32pipe as pipe
import win32security as sec
import pywintypes

SIZE=32768
ROOT=Path(sys.executable).resolve().parent
IMAGES={"expand":"continuum-mcp.exe","event":"continuum-hook.exe","control":"continuumctl.exe","server":"Continuum.exe"}


@contextmanager
def owned(handle):
    try:
        yield handle
    finally:
        handle.Close()


def logon(process):
    with owned(sec.OpenProcessToken(process,8)) as token:
        groups=sec.GetTokenInformation(token,sec.TokenGroups)
    return next(sid for sid,mask in groups if mask & 0xc0000000 == 0xc0000000)


def scope_id(lab):
    sid=sec.ConvertSidToStringSid(logon(win32api.GetCurrentProcess()))
    return hashlib.sha256((sid+str(ROOT).casefold()+str(lab)).encode()).hexdigest()[:20]


def gate_folder(lab):
    if lab:
        return ROOT.parents[2]/".build"/"m3-acceptance"/"bridge"
    return Path(os.environ["LOCALAPPDATA"])/"Continuum"/"bridge"/scope_id(lab)


def endpoint(kind,lab):
    return "\\\\.\\pipe\\Continuum-"+scope_id(lab)+"-"+kind


def security():
    attrs=sec.SECURITY_ATTRIBUTES()
    acl=sec.ACL()
    acl.AddAccessAllowedAce(sec.ACL_REVISION,0x1f01ff,logon(win32api.GetCurrentProcess()))
    attrs.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True,acl,False)
    attrs.bInheritHandle=False
    return attrs


def peer(handle,kind):
    pid=(pipe.GetNamedPipeServerProcessId(handle) if kind=="server" else pipe.GetNamedPipeClientProcessId(handle))
    with owned(win32api.OpenProcess(0x1000,False,pid)) as process:
        if sec.ConvertSidToStringSid(logon(process))!=sec.ConvertSidToStringSid(logon(win32api.GetCurrentProcess())):
            return False
        size=wintypes.DWORD(32768)
        buf=ctypes.create_unicode_buffer(size.value)
        if not ctypes.windll.kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(int(process)),0,buf,ctypes.byref(size)):
            return False
        return Path(buf.value).resolve()==ROOT/IMAGES[kind]


def send(handle,obj):
    raw=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    if len(raw)>SIZE or win32file.WriteFile(handle,raw)[1]!=len(raw):
        raise ValueError("管道写入未完成。")


def receive(handle):
    _,available,_=pipe.PeekNamedPipe(handle,0)
    if available>SIZE:
        raise ValueError("消息超限。")
    if available:
        data=json.loads(win32file.ReadFile(handle,SIZE)[1].decode("utf8"))
        if not isinstance(data,dict):
            raise ValueError("消息格式错误。")
        return data


def request(kind,lab,obj,until):
    name=endpoint(kind,lab)
    while time.monotonic()<until:
        try:
            h=win32file.CreateFile(name,0xc0000000,0,None,3,0x00100000,None)
            break
        except pywintypes.error as e:
            if e.winerror!=231:
                raise
            time.sleep(.008)
    else:
        raise TimeoutError
    with owned(h):
        if not peer(h,"server"):
            raise ValueError("无法确认服务端。")
        def wait():
            while time.monotonic()<until:
                data=receive(h)
                if data is not None:
                    return data
                time.sleep(.004)
            raise TimeoutError
        if wait()!={"v":1}:
            raise ValueError("版本不兼容。")
        send(h,dict(obj,v=1,until=until))
        return wait()


class Listener:
    """由主事件循环轮询。管道非阻塞，写回与开关、删除、授权串行处理。"""
    def __init__(self,kind,lab):
        self.kind=kind
        self.phase="listen"
        self.h=pipe.CreateNamedPipe(endpoint(kind,lab),
            pipe.PIPE_ACCESS_DUPLEX|pipe.FILE_FLAG_FIRST_PIPE_INSTANCE,
            pipe.PIPE_TYPE_MESSAGE|pipe.PIPE_READMODE_MESSAGE|pipe.PIPE_NOWAIT|pipe.PIPE_REJECT_REMOTE_CLIENTS,
            1,SIZE,SIZE,50,security())

    def close(self):
        self.h.Close()

    def reset(self):
        try:
            pipe.DisconnectNamedPipe(self.h)
        except pywintypes.error:
            pass
        self.phase="listen"

    def poll(self,service):
        try:
            if self.phase=="listen":
                try:
                    result=pipe.ConnectNamedPipe(self.h,None)
                    if result==536:
                        return
                except pywintypes.error as e:
                    if e.winerror==536:
                        return
                    if e.winerror!=535:
                        raise
                if not peer(self.h,self.kind):
                    self.reset()
                    return
                send(self.h,{"v":1})
                self.phase="ready"
                self.deadline=time.monotonic()+1.7
            if time.monotonic()>self.deadline:
                self.reset()
                return
            if self.phase=="sent":
                pipe.PeekNamedPipe(self.h,0)
                return
            req=receive(self.h)
            if req is None:
                return
            if req.get("v")!=1 or not time.monotonic()<req["until"]<=time.monotonic()+2:
                self.reset()
                return
            if self.kind=="expand":
                service.expansion.deliver(req,pipe.GetNamedPipeClientProcessId(self.h),lambda obj:send(self.h,obj))
            elif self.kind=="control":
                try:
                    reply=service.control(req["verb"],req.get("revision"))
                except ValueError as e:
                    reply=dict(service.control("status"),error=str(e))
                send(self.h,reply)
            else:
                service.handle(req,lambda obj:send(self.h,obj))
            self.phase="sent"
        except Exception:
            self.reset()
