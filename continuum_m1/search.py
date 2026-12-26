"""供单次预览使用的内存全文索引。只装入通过授权及依赖检查的摘要。"""
import re
import sqlite3


class TextSearch:
    def __init__(self,connect=sqlite3.connect):
        self.connect = connect
        self.degraded = False

    def matches(self,items,parts):
        docs = [(i.id,i.claim.summary.casefold()) for i in items]
        terms = {part:set(re.findall(r"[a-z0-9_+#.-]{3,}|[\u3400-\u9fff]{3,}",part.casefold()))
                 for part in parts}
        if not docs or not any(terms.values()):
            return {}
        db = self.connect(":memory:")
        try:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("CREATE VIRTUAL TABLE snippet USING fts5(id UNINDEXED,body,tokenize='trigram')")
            db.executemany("INSERT INTO snippet VALUES (?,?)",docs)
            result = {}
            for part,words in terms.items():
                hits = set()
                for word in words:
                    hits.update(r[0] for r in db.execute("SELECT id FROM snippet WHERE body MATCH ?",('"'+word+'"',)))
                result[part]=hits
            return result
        except sqlite3.OperationalError:
            self.degraded = True
            return {part:{key for key,doc in docs if any(t in doc for t in words)} for part,words in terms.items()}
        finally:
            db.close()
