"""可导出的诊断只使用白名单字段。完全断开先阻止交付，再撤销各自的接入。"""
from pathlib import Path
import json
import sqlite3

from .outputs import save_new


class Maintenance:
    def __init__(self,store,automation,lifecycle):
        self.store=store
        self.auto=automation
        self.capture=store.workspace.freshness
        self.life=lifecycle

    def summary(self):
        db=self.store.db
        stats={"version":"0.2.0","schema":db.execute("PRAGMA user_version").fetchone()[0],
               "readonly":bool(self.store.readonly)}
        for table in ("project","session","message","memory","agent_link"):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                stats[table]=db.execute("SELECT count(*) FROM "+table).fetchone()[0]
        stats["capture"]=bool(self.capture and self.capture.config["enabled"])
        stats["gaps"]=sum(bool(d.get("gap")) for _,d in self.capture.cursors.values()) if self.capture else 0
        stats["injection"]=bool(self.auto and self.auto.links.state()["enabled"])
        stats["service"]=bool(self.auto and self.auto.alive)
        if self.auto:
            stats["raw_host_verified"]=any(self.auto.expansion.supported(link) for link in self.auto.connections.values())
            stats["returned"]=db.execute("SELECT count(*) FROM activity WHERE reason='returned'").fetchone()[0]
            stats["unconfirmed"]=db.execute("SELECT count(*) FROM activity WHERE reason='unconfirmed'").fetchone()[0]
        return stats

    def export(self,path):
        save_new(Path(path))(json.dumps(self.summary(),indent=2))

    def integrity(self):
        db=self.store.db
        return (db.execute("PRAGMA quick_check").fetchone()[0]=="ok"
                and db.execute("PRAGMA foreign_key_check").fetchone() is None)

    def disconnect(self):
        if self.store.readonly or not self.auto:
            raise ValueError("请使用可写的完整目录包执行断开。")
        issues=[]
        def attempt(tag,fn):
            try:
                fn()
            except (OSError,ValueError,sqlite3.Error):
                issues.append(tag)
        auto=self.auto
        auto.gate.pause()
        if auto.links.state()["enabled"]:
            auto.control("off",auto.links.state()["revision"])
        if self.capture:
            if self.capture.config["enabled"]:
                attempt("采集",self.capture.pause)
            for key,b in list(self.capture.bindings.items()):
                if b["state"]=="bound":
                    attempt("目录绑定",lambda:self.capture.unbind(key))
        for key in list(auto.connections):
            attempt("项目钩子",lambda:auto.disconnect(key))
        attempt("登录项或守护",self.life.disable)
        return list(dict.fromkeys(issues))
