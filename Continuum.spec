# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import os
base=Path(SPECPATH)
extra=[(str(base/'.build/runtime/pywin32_system32/pywintypes312.dll'),'.')]
app=Analysis([str(base/'main.py')],pathex=[str(base)],binaries=extra)
hook=Analysis([str(base/'bridge_entry.py')],pathex=[str(base)],binaries=extra,excludes=['PySide6','shiboken6'])
bridge=Analysis([str(base/'mcp_entry.py')],pathex=[str(base)],binaries=extra,excludes=['PySide6','shiboken6'])
def exe(a,name,console):
    return EXE(PYZ(a.pure),a.scripts,[],exclude_binaries=True,name=name,
               console=console,debug=False,strip=False,upx=False)
main=exe(app,'Continuum',False)
client=exe(hook,'continuum-hook',True)
ctl=exe(hook,'continuumctl',True)
mcp=exe(bridge,'continuum-mcp',True)
bundle=COLLECT(main,client,ctl,mcp,bridge.binaries,bridge.datas,app.binaries,app.datas,hook.binaries,hook.datas,strip=False,upx=False,name='Continuum')
