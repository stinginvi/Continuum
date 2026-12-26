"""显式手动交付的系统适配器。无文件覆盖和自动重试。"""
from pathlib import Path
import os


def save_new(path):
    target = Path(path)
    def deliver(body):
        created = False
        try:
            with target.open("x", encoding="utf-8", newline="") as f:
                created = True
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            raise ValueError("目标文件已存在，请更换文件名。") from None
        except OSError:
            if created:
                target.unlink(missing_ok=True)
            raise ValueError("未能写入文件，请检查目录和权限。") from None
    return deliver


def clipboard(body, owner, api=None):
    if api is None:
        import win32clipboard as api
    opened = False
    try:
        exclude = api.RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing")
        if not exclude:
            raise OSError
        api.OpenClipboard(owner)
        opened = True
        api.EmptyClipboard()
        api.SetClipboardData(exclude,b"\x01\x00\x00\x00")
        if not api.IsClipboardFormatAvailable(exclude):
            raise OSError
        api.SetClipboardText(body,13)
    except Exception:
        raise ValueError("剪贴板被占用或无法设置隐私标记，请重新生成后再试，或导出文件。") from None
    finally:
        if opened:
            api.CloseClipboard()
