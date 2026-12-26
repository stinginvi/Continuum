"""唯一写连接和当前 Windows 用户的 DPAPI 保护。"""
from contextlib import contextmanager
import hmac
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from win32crypt import CryptProtectData, CryptUnprotectData

from .schema import MIGRATIONS


def uid():
    return uuid4().hex


def protect(raw):
    return CryptProtectData(raw, "Continuum", None, None, None, 1)


def recover(cipher):
    return CryptUnprotectData(cipher, None, None, None, 1)[1]


def migrate(db, path, scripts=MIGRATIONS):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > len(scripts):
        raise ValueError("资料库来自更新的版本，已停止写入。请使用对应版本打开。")
    if version == len(scripts):
        return
    backup = path.with_suffix(".migration.sqlite")
    if version:
        if backup.exists():
            raise ValueError("发现上次升级保留的保护副本，请先核对后再升级。")
        snapshot = sqlite3.connect(backup)
        try:
            db.backup(snapshot)
        finally:
            snapshot.close()
    try:
        db.executescript("BEGIN IMMEDIATE;\n" + "\n".join(scripts[version:]))
        if version == 0:
            db.execute("INSERT INTO vault VALUES (?)", (protect(os.urandom(32)),))
        if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] != "ok":
            raise ValueError("资料库校验失败，升级已取消。")
        db.execute(f"PRAGMA user_version={len(scripts)}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    if version:
        backup.unlink()


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=2)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA temp_store=MEMORY")
            self.db.execute("PRAGMA secure_delete=ON")
            self.readonly = False
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version:
                self.key = self.unlock(self.db.execute("SELECT key FROM vault").fetchone()[0])
            try:
                migrate(self.db, self.path)
            except (sqlite3.Error, OSError, ValueError):
                if not 0 < version <= len(MIGRATIONS):
                    raise
                self.db.rollback()
                self.db.execute("PRAGMA query_only=ON")
                self.readonly = True
            self.key = self.unlock(self.db.execute("SELECT key FROM vault").fetchone()[0])
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def unlock(self, blob):
        try:
            return recover(blob)
        except Exception:
            self.readonly = True
            raise ValueError("当前账户无法解密此资料，已停止写入。") from None

    def text(self, blob):
        return self.unlock(blob).decode("utf-8")

    def seal(self, value):
        try:
            return protect(value.encode("utf-8"))
        except Exception:
            self.readonly = True
            raise ValueError("Windows 加密未完成，已回滚本次操作并停止写入。") from None

    def digest(self, *values):
        raw = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
        return hmac.digest(self.key, raw, "sha256")

    def one(self, sql, *args):
        row = self.db.execute(sql, args).fetchone()
        if row is None:
            raise ValueError("记录不存在或不属于当前项目，请重新选择。")
        return row

    def version(self, project):
        return tuple(self.one("SELECT revision,policy_revision FROM project WHERE id=?", project))

    @contextmanager
    def write(self, project=None, expected=None, policy=False):
        if self.readonly:
            raise ValueError("当前资料库已停止写入。")
        nested = self.db.in_transaction
        self.db.execute("SAVEPOINT inner_write" if nested else "BEGIN IMMEDIATE")
        try:
            if project is not None:
                current = self.version(project)
                if expected is not None and current != expected:
                    raise ValueError("内容或授权已变化，请刷新后再操作。")
                self.db.execute("""UPDATE project SET revision=revision+1,
                    policy_revision=policy_revision+? WHERE id=?""", (int(policy), project))
            yield
            if nested:
                self.db.execute("RELEASE inner_write")
            else:
                self.db.commit()
        except Exception:
            if nested:
                self.db.execute("ROLLBACK TO inner_write")
                self.db.execute("RELEASE inner_write")
            else:
                self.db.rollback()
            raise

    @staticmethod
    def clean(name):
        name = name.strip()
        if not name or len(name) > 90 or any(ord(c) < 32 for c in name):
            raise ValueError("名称须为 1 到 90 个可见字符。")
        return name

    def projects(self):
        return {r[0]: self.text(r[1]) for r in self.db.execute("SELECT id,name FROM project ORDER BY rowid")}

    def create_project(self, name):
        pid, name = uid(), self.clean(name)
        with self.write():
            self.db.execute("INSERT INTO project(id,name,name_key) VALUES (?,?,?)",
                            (pid, self.seal(name), self.digest("project", name.casefold())))
            self.db.execute("INSERT INTO branch VALUES (?,?)", (pid, uid()))
            for label in ("工作", "生活"):
                self._add(pid, "category", label)
        return pid

    def _add(self, pid, kind, name):
        if kind not in ("category", "recipient", "topic"):
            raise ValueError("无效的类型。")
        key, name = uid(), self.clean(name)
        self.db.execute("INSERT INTO label VALUES (?,?,?,?,?)",
                        (pid, key, kind, self.seal(name), self.digest(pid, kind, name.casefold())))
        return key

    def add(self, pid, kind, name):
        with self.write(pid, policy=kind != "topic"):
            return self._add(pid, kind, name)

    def labels(self, pid, kind):
        rows = self.db.execute("SELECT id,name FROM label WHERE project=? AND kind=? ORDER BY rowid",
                               (pid, kind))
        return {r[0]: self.text(r[1]) for r in rows}

    def sessions(self, pid):
        rows = self.db.execute("SELECT id,platform,title FROM session WHERE project=? ORDER BY rowid",
                               (pid,))
        return {r[0]: f"{r[1]} · {self.text(r[2])}" for r in rows}
