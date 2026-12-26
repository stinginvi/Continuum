"""独立会话资格库，仅存匿名标识、代次与时间。"""
from contextlib import closing
from pathlib import Path
import hmac
import os
import sqlite3
import time
import uuid


class Gate:
    def __init__(self,folder):
        self.path=Path(folder)/"session.sqlite"
        self.stop=Path(folder)/"paused"

    def open(self):
        return sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,timeout=0.08)

    def pause(self):
        self.stop.touch(exist_ok=True)

    def reset(self,epoch,enabled):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.pause()
        with closing(sqlite3.connect(self.path,timeout=.25)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, key BLOB, generation TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS session (sid TEXT PRIMARY KEY, owner TEXT, generation TEXT, deadline REAL, active INTEGER)")
            db.execute("INSERT OR IGNORE INTO state VALUES (1,?,?)",(os.urandom(32),epoch))
            db.execute("UPDATE state SET generation=? WHERE id=1",(epoch,))
            db.execute("DELETE FROM session WHERE deadline<?",(time.time()-90*86400,))
        if enabled:
            self.stop.unlink(missing_ok=True)

    def valid(self,epoch):
        if not self.path.exists() or self.stop.exists():
            return False
        with closing(self.open()) as db:
            return db.execute("SELECT generation FROM state WHERE id=1").fetchone()==(epoch,)

    def matches(self,sid,thread):
        with closing(self.open()) as db:
            key=db.execute("SELECT key FROM state WHERE id=1").fetchone()[0]
        return hmac.compare_digest(sid,hmac.digest(key,thread.encode(),"sha256").hex())

    def take(self,event,owner):
        if not self.path.exists() or not event.session:
            return
        try:
            with closing(self.open()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                key,epoch=db.execute("SELECT key,generation FROM state WHERE id=1").fetchone()
                sid=hmac.digest(key,event.session.encode(),"sha256").hex()
                now=time.time()
                if event.kind=="start":
                    active=not self.stop.exists()
                    new=db.execute("INSERT OR IGNORE INTO session VALUES (?,?,?,?,?)",
                                   (sid,owner,epoch,now+86400,int(active)))
                    if active and new.rowcount:
                        return sid,epoch
                else:
                    row=db.execute("SELECT owner,generation,deadline,active FROM session WHERE sid=?",(sid,)).fetchone()
                    if row is None:
                        db.execute("INSERT INTO session VALUES (?,?,?,?,0)",(sid,owner,epoch,now+86400))
                        return
                    if row[3]:
                        db.execute("UPDATE session SET active=0 WHERE sid=?",(sid,))
                        if (event.kind=="submit" and row[0]==owner and row[1]==epoch and now<row[2]
                                and not self.stop.exists()):
                            return sid,epoch
        except Exception:
            self.pause()
            raise
