"""Sterile offline hierarchical associative memory. Python stdlib only."""
from __future__ import annotations
import argparse, collections, json, math, re, sqlite3, time
from pathlib import Path

STOP=set("какой какая какое какие каким как сколько кто где когда у для на в из и или по о об а то ли с со от до укажи назови сообщи скажи нужен нужна текущий текущая действующий действующая".split())
def terms(text):
    return [t for t in re.findall(r"[a-zа-яё0-9]+(?:-[a-zа-яё0-9]+)*",text.lower().replace("ё","е")) if t not in STOP and len(t)>1]
def features(text):
    f=set()
    for t in terms(text):
        f.add("w:"+t)
        if len(t)>=4:
            f.update("g:"+t[i:i+3] for i in range(len(t)-2))
    return f
def identifiers(text):
    return set(re.findall(r"\b[а-яёa-z]+-\d+\b",text.lower().replace("ё","е")))

class Memory:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, path TEXT NOT NULL, entity TEXT NOT NULL,
           field TEXT NOT NULL, revision INTEGER NOT NULL, text TEXT NOT NULL,
           source TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('verified','pending','revoked','superseded')),
           verified_by TEXT NOT NULL, links TEXT NOT NULL, UNIQUE(entity,field,revision));
        CREATE TABLE IF NOT EXISTS assoc(path TEXT NOT NULL, feature TEXT NOT NULL, PRIMARY KEY(path,feature));
        CREATE TABLE IF NOT EXISTS posting(id TEXT NOT NULL REFERENCES records(id), feature TEXT NOT NULL, PRIMARY KEY(feature,id));
        CREATE INDEX IF NOT EXISTS record_section ON records(path,status);
        CREATE INDEX IF NOT EXISTS posting_id ON posting(id);
        CREATE TABLE IF NOT EXISTS assoc_counts(path TEXT NOT NULL, feature TEXT NOT NULL, n INTEGER NOT NULL CHECK(n>=0), PRIMARY KEY(path,feature));
        CREATE TABLE IF NOT EXISTS record_heads(entity TEXT NOT NULL,field TEXT NOT NULL,revision INTEGER NOT NULL,PRIMARY KEY(entity,field));
        CREATE TABLE IF NOT EXISTS memory_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);

        """)
        if not self.db.execute("SELECT 1 FROM memory_meta WHERE key='index-v2'").fetchone():
            with self.db:
                self._reindex()
                self.db.execute("INSERT OR IGNORE INTO record_heads SELECT entity,field,MAX(revision) FROM records WHERE status IN ('verified','superseded') GROUP BY entity,field")
                self.db.execute("INSERT INTO memory_meta VALUES ('index-v2','1')")
    def write(self,record):
        required={"id","path","entity","field","revision","text","source","status"}
        if not required<=set(record): raise ValueError("missing fields")
        for f in ("id","path","entity","field","text","source"):
            if not isinstance(record[f],str) or not record[f].strip() or (f!="text" and len(record[f])>512):raise ValueError("bad field "+f)
        if type(record["revision"]) is not int or record["revision"]<1:raise ValueError("bad revision")
        if len(record["text"])>100000 or not isinstance(record.get("links",[]),list) or len(record.get("links",[]))>32 or any(not isinstance(x,str) for x in record.get("links",[])):raise ValueError("invalid record limits")
        if record["status"]=="verified" and (not isinstance(record.get("verified_by"),str) or not record["verified_by"].strip()):raise ValueError("explicit verifier required")
        with self.db:
            if record["status"]=="verified":
                old=self.db.execute("SELECT id,revision FROM records WHERE entity=? AND field=? AND status='verified'",(record["entity"],record["field"])).fetchone()
                if old and old["revision"]>=record["revision"]: raise ValueError("revision must increase")
                if old:
                    self._index_remove(old["id"])
                    self.db.execute("UPDATE records SET status='superseded' WHERE id=?",(old["id"],))
            if record["status"]=="verified":
                head=self.db.execute("SELECT revision FROM record_heads WHERE entity=? AND field=?",(record["entity"],record["field"])).fetchone()
                if head and record["revision"]<=head["revision"]:raise ValueError("confirmed revision must increase")
                self.db.execute("INSERT INTO record_heads VALUES (?,?,?) ON CONFLICT(entity,field) DO UPDATE SET revision=excluded.revision",(record["entity"],record["field"],record["revision"]))
            self.db.execute("INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?)",
                (record["id"],record["path"],record["entity"],record["field"],record["revision"],record["text"],record["source"],record["status"],record.get("verified_by",""),json.dumps(record.get("links",[]))))
            if record['status']=='verified':self._index_add(record)
    def _index_add(self,r):
        f=features(' '.join([r['path'],r['entity'],r['field'],r['text']]))
        self.db.executemany('INSERT INTO posting VALUES (?,?)',[(r['id'],x) for x in f])
        self.db.executemany('INSERT INTO assoc_counts VALUES (?,?,1) ON CONFLICT(path,feature) DO UPDATE SET n=n+1',[(r['path'],x) for x in f])
        self.db.executemany('INSERT OR IGNORE INTO assoc VALUES (?,?)',[(r['path'],x) for x in f])
    def _index_remove(self,rid):
        row=self.db.execute('SELECT path FROM records WHERE id=?',(rid,)).fetchone()
        if not row:return
        fs=[x[0] for x in self.db.execute('SELECT feature FROM posting WHERE id=?',(rid,))];path=row['path']
        self.db.executemany('UPDATE assoc_counts SET n=n-1 WHERE path=? AND feature=?',[(path,x) for x in fs])
        self.db.executemany('DELETE FROM assoc WHERE path=? AND feature=? AND EXISTS(SELECT 1 FROM assoc_counts WHERE path=? AND feature=? AND n=0)',[(path,x,path,x) for x in fs])
        self.db.executemany('DELETE FROM assoc_counts WHERE path=? AND feature=? AND n=0',[(path,x) for x in fs])
        self.db.execute('DELETE FROM posting WHERE id=?',(rid,))
    def _reindex(self):
        self.db.execute("DELETE FROM posting"); self.db.execute("DELETE FROM assoc"); self.db.execute("DELETE FROM assoc_counts")
        for r in self.db.execute("SELECT * FROM records WHERE status='verified'").fetchall():self._index_add(r)
    def revoke(self,id):
        with self.db:
            self._index_remove(id)
            self.db.execute("UPDATE records SET status='revoked' WHERE id=?",(id,))
    def all(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM records WHERE status='verified' ORDER BY path,id")]
    def retrieve(self,question,k=4,max_hops=2,link_budget=4):
        """Partial associative cue -> ranked section -> record -> explicitly linked verified record."""
        if not isinstance(question,str) or not question.strip() or len(question)>2000:raise ValueError("invalid question")
        if type(k) is not int or not 1<=k<=20 or type(max_hops) is not int or not 0<=max_hops<=4 or type(link_budget) is not int or not 0<=link_budget<=20:raise ValueError("query limits")
        start=time.perf_counter()
        q=features(question); queried_ids=identifiers(question)
        active_count=self.db.execute("SELECT COUNT(*) FROM records WHERE status='verified'").fetchone()[0]
        if not q:return {"sections":[],"records":[],"ms":0}
        allowed_ids=set()
        if queried_ids:
            known=set()
            for eid in queried_ids:
                for r in self.db.execute("SELECT r.id,r.entity FROM posting p JOIN records r ON r.id=p.id WHERE p.feature=? AND r.status='verified'",('w:'+eid,)):
                    if eid in identifiers(r["entity"]):
                        known.add(eid);allowed_ids.add(r["id"])
            # Unknown explicit identifier must not be silently matched to a similar identifier.
            if not queried_ids<=known:return {"sections":[],"records":[],"ms":(time.perf_counter()-start)*1000}
        marks=",".join("?"*len(q))
        docs=collections.defaultdict(set); rows={}
        restrict="" if not allowed_ids else " AND p.id IN ("+",".join("?"*len(allowed_ids))+")"
        sql=f"SELECT p.feature,p.id,r.path,r.entity FROM posting p JOIN records r ON r.id=p.id WHERE p.feature IN ({marks}) AND r.status='verified'"+restrict
        for f,rid,path,entity in self.db.execute(sql,tuple(q)+tuple(sorted(allowed_ids))):
            docs[f].add(rid);rows[rid]={"path":path,"entity":entity}
        df={x:math.log(1+(active_count+1)/(len(ids)+1))*(2 if x.startswith("w:") else .30) for x,ids in docs.items()}
        # Build section association scores using max individual co-occurrence and partial section signature.
        hits=collections.defaultdict(float)
        for f,ids in docs.items():
            for rid in ids:hits[rid]+=df[f]
        rank={}
        for rid,score in hits.items():
            rec=rows[rid];eid=identifiers(rec["entity"]); bonus=10.0*len(queried_ids & eid)
            rank[rid]=score+bonus
        sect=collections.defaultdict(float)
        for rid,score in rank.items():sect[rows[rid]["path"]]=max(sect[rows[rid]["path"]],score)
        for path,f in self.db.execute(f"SELECT path,feature FROM assoc WHERE feature IN ({marks})",tuple(q)):
            if path in sect:sect[path]+=0.015*df.get(f,0)
        sections=sorted(sect,key=lambda x:(-sect[x],x))[:2]
        sorted_records=sorted((rid for rid in rank if rows[rid]["path"] in sections),key=lambda rid:(-rank[rid],rid))
        picked=[]
        for rid in sorted_records:
            if rank[rid]<1:continue
            if queried_ids and not (identifiers(rows[rid]["entity"]) & queried_ids):continue
            picked.append(rid)
            if len(picked)>=k:break
        def fetch(rid):
            r=self.db.execute("SELECT * FROM records WHERE id=? AND status='verified'",(rid,)).fetchone()
            return dict(r) if r else None
        result=[r for rid in picked if (r:=fetch(rid))]
        frontier=result[:];added=0
        for depth in range(max_hops):
            nxt=[]
            for rec in frontier:
                for target in json.loads(rec['links']):
                    if target not in picked and added<link_budget and (r:=fetch(target)):
                        result.append(r);picked.append(target);nxt.append(r);added+=1
            frontier=nxt
            if not frontier or added>=link_budget:break
        sections=list(dict.fromkeys(sections+[r["path"] for r in result]))
        return {"sections":sections,"records":result,"ms":(time.perf_counter()-start)*1000}
    def close(self): self.db.close()

def evidence(records):
    return "\n".join(f'[{r["id"]}] {r["path"]} | {r["entity"]} | {r["text"]} | источник {r["source"]}; ревизия {r["revision"]}' for r in records) or "(нет проверенных записей)"
def cli():
    p=argparse.ArgumentParser();p.add_argument("--db",default="memory.sqlite3")
    sp=p.add_subparsers(dest="cmd",required=True)
    s=sp.add_parser("write");s.add_argument("json_file")
    s=sp.add_parser("retrieve");s.add_argument("question")
    s=sp.add_parser("revoke");s.add_argument("id")
    sp.add_parser("all")
    a=p.parse_args();m=Memory(a.db)
    try:
        if a.cmd=="write":m.write(json.loads(Path(a.json_file).read_text(encoding="utf-8-sig")));print("OK")
        elif a.cmd=="retrieve":print(json.dumps(m.retrieve(a.question),ensure_ascii=False,indent=2))
        elif a.cmd=="revoke":m.revoke(a.id);print("OK")
        else:print(json.dumps(m.all(),ensure_ascii=False,indent=2))
    finally:m.close()
if __name__=="__main__":cli()
