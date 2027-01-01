"""Association-Lab: sparse cue index, typo resolution, confidence gates and quarantined exchange."""
from __future__ import annotations
import argparse,collections,hashlib,json,math,re,sqlite3,time
from pathlib import Path
VERSION="association-pack/v1"
def tokens(s):return re.findall(r"[a-zа-яё0-9]+(?:-[a-zа-яё0-9]+)*",str(s).casefold().replace("ё","е"))
def norm(s):return " ".join(tokens(s))
def grams(s):return {s[i:i+2] for i in range(len(s)-1)}
def exact_phrase(label,seq):return (" "+label+" ") in (" "+seq+" ")
def digest(payload):return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def dist(a,b):
    # Optimal string alignment: insertion, omission, substitution, adjacent transposition.
    d=[[0]*(len(b)+1) for _ in range(len(a)+1)]
    for i in range(len(a)+1):d[i][0]=i
    for j in range(len(b)+1):d[0][j]=j
    for i in range(1,len(a)+1):
        for j in range(1,len(b)+1):
            d[i][j]=min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(a[i-1]!=b[j-1]))
            if i>1 and j>1 and a[i-1]==b[j-2] and a[i-2]==b[j-1]:d[i][j]=min(d[i][j],d[i-2][j-2]+1)
    return d[-1][-1]
def require_str(x,limit=160):
    if not isinstance(x,str) or not x.strip() or len(x)>limit or not norm(x):raise ValueError("bad text")
    return x
def validate(r):
    if not isinstance(r,dict) or set(r)!={"id","canonical","aliases","groups","source"}:raise ValueError("record schema")
    id=require_str(r["id"],100)
    if not re.fullmatch(r"[A-Za-z0-9:_-]+",id):raise ValueError("bad ID")
    require_str(r["canonical"]);require_str(r["source"],500)
    if not isinstance(r["aliases"],list) or len(r["aliases"])>40:raise ValueError("alias limit")
    for a in r["aliases"]:require_str(a)
    if not isinstance(r["groups"],dict) or len(r["groups"])>16:raise ValueError("group limit")
    for g,a in r["groups"].items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}",g) or g=="name":raise ValueError("bad group")
        if not isinstance(a,list) or not a or len(a)>40:raise ValueError("cue limit")
        for s in a:require_str(s)
    return r

class Assoc:
    def __init__(self,path):
        self.db=sqlite3.connect(path);self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS entities(id TEXT PRIMARY KEY, canonical TEXT NOT NULL, source TEXT NOT NULL, verifier TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cues(id INTEGER PRIMARY KEY, entity TEXT NOT NULL REFERENCES entities(id),
         bucket TEXT NOT NULL, label TEXT NOT NULL, normal TEXT NOT NULL, source TEXT NOT NULL, verifier TEXT NOT NULL,
         UNIQUE(entity,bucket,normal));
        CREATE TABLE IF NOT EXISTS terms(token TEXT NOT NULL, cue INTEGER REFERENCES cues(id), PRIMARY KEY(token,cue));
        CREATE TABLE IF NOT EXISTS alias_grams(gram TEXT NOT NULL,cue INTEGER REFERENCES cues(id), PRIMARY KEY(gram,cue));
        CREATE TABLE IF NOT EXISTS quarantine(digest TEXT PRIMARY KEY,payload TEXT NOT NULL,claimed_sender TEXT NOT NULL,status TEXT NOT NULL);
        """)
    def _add(self,r,verifier):
        old=self.db.execute("SELECT canonical FROM entities WHERE id=?",(r["id"],)).fetchone()
        if old and norm(old[0])!=norm(r["canonical"]):raise ValueError("canonical identity conflict")
        self.db.execute("INSERT OR IGNORE INTO entities VALUES (?,?,?,?)",(r["id"],r["canonical"],r["source"],verifier))
        pairs=[("name",r["canonical"])]+[("name",s) for s in r["aliases"]]+[(g,s) for g,ss in r["groups"].items() for s in ss]
        for g,s in pairs:
            n=norm(s)
            cur=self.db.execute("INSERT OR IGNORE INTO cues(entity,bucket,label,normal,source,verifier) VALUES(?,?,?,?,?,?)",(r["id"],g,s,n,r["source"],verifier))
            if cur.rowcount!=1:continue
            cid=cur.lastrowid
            self.db.executemany("INSERT INTO terms VALUES(?,?)",[(t,cid) for t in set(tokens(s))])
            if g=="name" and len(tokens(s))==1:
                self.db.executemany("INSERT INTO alias_grams VALUES(?,?)",[(v,cid) for v in grams(n)])
    def register(self,r,verifier):
        validate(r);require_str(verifier)
        with self.db:self._add(r,verifier)
    def export(self,ids,sender):
        require_str(sender)
        if not isinstance(ids,list) or not ids:raise ValueError("explicit IDs required")
        records=[]
        for id in dict.fromkeys(ids):
            e=self.db.execute("SELECT * FROM entities WHERE id=?",(id,)).fetchone()
            if not e:raise ValueError("unknown ID")
            # Keep separate records for separate origins: no provenance laundering on re-export.
            origins={e["source"]:{"aliases":[],"groups":collections.defaultdict(list)}}
            for c in self.db.execute("SELECT * FROM cues WHERE entity=? ORDER BY bucket,normal",(id,)):
                a=origins.setdefault(c["source"],{"aliases":[],"groups":collections.defaultdict(list)})
                if c["bucket"]=="name":
                    if norm(c["label"])!=norm(e["canonical"]):a["aliases"].append(c["label"])
                else:a["groups"][c["bucket"]].append(c["label"])
            for source,a in origins.items():
                records.append({"id":id,"canonical":e["canonical"],"aliases":a["aliases"],"groups":dict(a["groups"]),"source":source})
        payload={"schema":VERSION,"claimed_sender":sender,"records":records}
        return {"payload":payload,"sha256":digest(payload)}
    def quarantine_pack(self,pack):
        if not isinstance(pack,dict) or set(pack)!={"payload","sha256"}:raise ValueError("pack fields")
        payload=pack["payload"]
        if not isinstance(payload,dict) or set(payload)!={"schema","claimed_sender","records"} or payload["schema"]!=VERSION:raise ValueError("unsupported version")
        if digest(payload)!=pack["sha256"]:raise ValueError("checksum mismatch")
        if len(json.dumps(payload,ensure_ascii=False).encode())>2_000_000:raise ValueError("pack too large")
        require_str(payload["claimed_sender"])
        if not isinstance(payload["records"],list) or not 1<=len(payload["records"])<=100:raise ValueError("record limit")
        for r in payload["records"]:validate(r)
        keys=[]
        with self.db:
            for r in payload["records"]:
                key=digest({"sender":payload["claimed_sender"],"record":r})
                self.db.execute("INSERT OR IGNORE INTO quarantine VALUES (?,?,?,'pending')",(key,json.dumps(r,ensure_ascii=False),payload["claimed_sender"]))
                keys.append(key)
        return keys
    def review(self,key,verifier,approve):
        require_str(verifier)
        row=self.db.execute("SELECT * FROM quarantine WHERE digest=? AND status='pending'",(key,)).fetchone()
        if not row:raise ValueError("unknown or already reviewed")
        with self.db:
            if approve:self._add(validate(json.loads(row["payload"])),verifier)
            self.db.execute("UPDATE quarantine SET status=? WHERE digest=?",("approved" if approve else "rejected",key))
    def resolve(self,q):
        start=time.perf_counter();seq=norm(q);ts=set(tokens(q))
        if not ts or len(seq)>2000:return {"status":"unknown","candidates":[],"reason":"empty or too long"}
        hits=collections.defaultdict(dict);count=self.db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        excluded=set()
        def add(c,score,kind,word=None):
            if c["entity"] in excluded:return
            key=c["bucket"]
            data={"group":key,"cue":c["label"],"match":kind,"query_word":word,"score":score,"source":c["source"],"verifier":c["verifier"]}
            if key not in hits[c["entity"]] or hits[c["entity"]][key]["score"]<score:hits[c["entity"]][key]=data
        marks=",".join("?"*len(ts))
        rows=self.db.execute(f"SELECT DISTINCT c.* FROM cues c JOIN terms t ON c.id=t.cue WHERE t.token IN ({marks})",tuple(ts)).fetchall()
        exact_names=set()
        excluded.update(c["entity"] for c in rows if c["bucket"]=="name" and exact_phrase("не "+c["normal"],seq))
        # Explicit numeric identifiers are never silently corrected.
        numeric={x for x in ts if re.fullmatch(r"[a-zа-я]+-\d+",x)}
        if numeric:
            known={c["normal"] for c in rows if c["bucket"]=="name"}
            if not numeric<=known:return {"status":"unknown","candidates":[],"reason":"unknown exact identifier"}
        for c in rows:
            if c["entity"] in excluded or not exact_phrase(c["normal"],seq):continue
            if c["bucket"]=="name":
                if exact_phrase("не "+c["normal"],seq):continue
                add(c,12.0,"exact_name");exact_names.add(c["entity"])
            else:
                df=self.db.execute("SELECT COUNT(DISTINCT entity) FROM cues WHERE bucket=? AND normal=?",(c["bucket"],c["normal"])).fetchone()[0]
                add(c,1.0+math.log(1+(count+1)/(df+1)),"cue")
        # Fuzzy aliases only. Bigrams index reduces candidate space; no scans over all names.
        if not exact_names and not numeric:
            for word in ts:
                if len(word)<5 or "-" in word:continue
                g=grams(word)
                if not g:continue
                qm=",".join("?"*len(g))
                opts=self.db.execute(f"SELECT c.*, COUNT(*) AS overlap FROM alias_grams a JOIN cues c ON c.id=a.cue WHERE a.gram IN ({qm}) GROUP BY c.id ORDER BY overlap DESC LIMIT 80",tuple(g)).fetchall()
                for c in opts:
                    a=c["normal"]
                    if abs(len(word)-len(a))>1 or len(a)<5 or dist(word,a)!=1:continue
                    add(c,7.0,"typo",word)
        ranking=[]
        for id,groups in hits.items():
            e=self.db.execute("SELECT * FROM entities WHERE id=?",(id,)).fetchone()
            ranking.append({"id":id,"canonical":e["canonical"],"source":e["source"],"score":round(sum(x["score"] for x in groups.values()),4),"matches":list(groups.values()),"independent_groups":len([x for x in groups if x!="name"]),"name_match":groups.get("name",{}).get("match")})
        ranking.sort(key=lambda x:(-x["score"],x["id"]))
        def reply(status,reason,resolved=None):return {"status":status,"resolved":resolved,"reason":reason,"candidates":ranking[:5],"ms":(time.perf_counter()-start)*1000}
        if not ranking:return reply("unknown","no verified association")
        top=ranking[0];runner=ranking[1] if len(ranking)>1 else None;margin=top["score"]-(runner["score"] if runner else 0)
        if len(exact_names)>1 and margin<3:return reply("ambiguous","shared alias or multiple names; ask clarification")
        if top["name_match"]=="exact_name":
            if runner and runner["name_match"]=="exact_name" and margin<3:return reply("ambiguous","overlapping exact aliases")
            return reply("resolved","verified name with corroborating cues" if top["independent_groups"] else "verified name",top["id"])
        if top["name_match"]=="typo":
            if (runner and runner["name_match"]=="typo" and margin<2.2) or (not top["independent_groups"] and len(next(x for x in top["matches"] if x["match"]=="typo")["query_word"])<6):
                return reply("ambiguous","uncertain typo")
            if margin>=2.2:return reply("resolved","unique near-alias",top["id"])
        if top["independent_groups"]>=2 and margin>=2.2:return reply("resolved","intersection of independent cue groups",top["id"])
        return reply("ambiguous" if len(ranking)>1 else "unknown","insufficient discriminating cues")
class Encoder:
    """Stable, local exchange of explicit association observations, not executable instructions."""
    @staticmethod
    def signal(q):
        return {"schema":"association-query/v1","text":require_str(q,2000)}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",default="associations.sqlite3");s=p.add_subparsers(dest="cmd",required=True)
    a=s.add_parser("resolve");a.add_argument("query")
    a=s.add_parser("register");a.add_argument("json_file");a.add_argument("--verifier",required=True)
    a=s.add_parser("export");a.add_argument("sender");a.add_argument("output");a.add_argument("ids",nargs="+")
    a=s.add_parser("import");a.add_argument("file")
    a=s.add_parser("review");a.add_argument("key");a.add_argument("--verifier",required=True);a.add_argument("--approve",action="store_true")
    s.add_parser("pending")
    args=p.parse_args();m=Assoc(args.db)
    if args.cmd=="resolve":o=m.resolve(args.query)
    elif args.cmd=="register":m.register(json.loads(Path(args.json_file).read_text(encoding="utf-8-sig")),args.verifier);o={"status":"registered"}
    elif args.cmd=="export":Path(args.output).write_text(json.dumps(m.export(args.ids,args.sender),ensure_ascii=False,indent=2),encoding="utf8");o={"status":"exported"}
    elif args.cmd=="import":o={"quarantined":m.quarantine_pack(json.loads(Path(args.file).read_text(encoding="utf-8-sig")))}
    elif args.cmd=="review":m.review(args.key,args.verifier,args.approve);o={"status":"approved" if args.approve else "rejected"}
    else:o=[dict(r) for r in m.db.execute("SELECT * FROM quarantine WHERE status='pending'")]
    print(json.dumps(o,ensure_ascii=False,indent=2))
