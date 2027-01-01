"""Bounded spreading activation; associations are hypotheses, not verified factual answers."""
from __future__ import annotations
import collections,heapq,math,re,sqlite3,time
from .association import norm,tokens,exact_phrase,require_str
KINDS={"cue","section","entity","fact","procedure","pattern"}
EDGE_KINDS={"related","contains","indicates","linked","supports","alias","depends_on"}
class WaveGraph:
    def __init__(self,path):
        self.db=sqlite3.connect(path);self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS graph_nodes(id TEXT PRIMARY KEY,label TEXT NOT NULL,kind TEXT NOT NULL,origin_group TEXT NOT NULL,source TEXT NOT NULL,verifier TEXT NOT NULL,ref TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS graph_cues(node TEXT NOT NULL REFERENCES graph_nodes(id),phrase TEXT NOT NULL,PRIMARY KEY(node,phrase));
        CREATE TABLE IF NOT EXISTS graph_terms(token TEXT NOT NULL,node TEXT NOT NULL,phrase TEXT NOT NULL,PRIMARY KEY(token,node,phrase));
        CREATE TABLE IF NOT EXISTS graph_edges(a TEXT NOT NULL REFERENCES graph_nodes(id),b TEXT NOT NULL REFERENCES graph_nodes(id),kind TEXT NOT NULL,weight REAL NOT NULL,status TEXT NOT NULL CHECK(status IN ('verified','pending','revoked')),source TEXT NOT NULL,verifier TEXT NOT NULL,PRIMARY KEY(a,b,kind));
        CREATE INDEX IF NOT EXISTS graph_from ON graph_edges(a,status);
        """)
    def node(self,id,label,kind,source,verifier,aliases=(),origin_group="",ref=""):
        for x in [id,label,source,verifier]:require_str(x,300)
        if kind not in KINDS or not isinstance(aliases,(list,tuple)) or len(aliases)>32:raise ValueError("bad node")
        if not isinstance(origin_group,str) or len(origin_group)>100 or not isinstance(ref,str) or len(ref)>300:raise ValueError("bad node metadata")
        with self.db:
            self.db.execute("INSERT INTO graph_nodes VALUES (?,?,?,?,?,?,?)",(id,label,kind,origin_group or id,source,verifier,ref))
            for alias in set([label,*aliases]):
                require_str(alias);phrase=norm(alias)
                self.db.execute("INSERT OR IGNORE INTO graph_cues VALUES (?,?)",(id,phrase))
                self.db.executemany("INSERT OR IGNORE INTO graph_terms VALUES (?,?,?)",[(t,id,phrase) for t in set(tokens(alias))])
    def edge(self,a,b,kind,weight,source,verifier="",status="verified"):
        if kind not in EDGE_KINDS or a==b or type(weight) not in (int,float) or not math.isfinite(weight) or not 0<weight<=1:raise ValueError("invalid edge")
        require_str(source,300)
        if status=="verified":require_str(verifier,300)
        with self.db:self.db.execute("INSERT INTO graph_edges VALUES (?,?,?,?,?,?,?)",(a,b,kind,float(weight),status,source,verifier))
    def revoke_edge(self,a,b,kind):
        with self.db:self.db.execute("UPDATE graph_edges SET status='revoked' WHERE a=? AND b=? AND kind=?",(a,b,kind))
    def seed_query(self,q,max_seeds=12):
        if not isinstance(q,str) or not q.strip() or len(q)>2000:raise ValueError("invalid query")
        ts=set(tokens(q))
        if not ts:return []
        marks=",".join("?"*len(ts));seq=norm(q);hit={}
        for r in self.db.execute(f"SELECT DISTINCT n.*,t.phrase FROM graph_terms t JOIN graph_nodes n ON n.id=t.node WHERE t.token IN ({marks})",tuple(sorted(ts))):
            if exact_phrase(r["phrase"],seq) and not exact_phrase("не "+r["phrase"],seq):
                # A repeated alias of one conceptual group counts only once at a node.
                hit[r["id"]]={"node":r["id"],"origin":r["origin_group"],"strength":1.0}
        if len(hit)>max_seeds:raise ValueError("too many query seeds; split request")
        return list(sorted(hit.values(),key=lambda s:s["node"]))
    def spread(self,seeds,*,decay=.65,max_depth=4,max_visits=500,target_kind="section",min_signal=.05,top_k=5):
        start=time.perf_counter()
        if target_kind not in KINDS or type(max_depth) is not int or not 0<=max_depth<=8 or type(max_visits) is not int or not 1<=max_visits<=5000 or type(top_k) is not int or not 1<=top_k<=20 or not isinstance(decay,(float,int)) or not 0<decay<1 or not isinstance(min_signal,(float,int)) or not 0<min_signal<=1:raise ValueError("invalid graph limits")
        if not isinstance(seeds,list) or len(seeds)>16:raise ValueError("seed limit")
        # One maximum path contribution per origin/node, NOT a sum over cyclic paths.
        best={};paths={};states={};queue=[];seen_seeds=set()
        for seed in seeds:
            node=seed.get("node");strength=seed.get("strength",1.0)
            if not isinstance(node,str) or type(strength) not in (int,float) or not math.isfinite(strength) or not 0<strength<=1:raise ValueError("bad seed")
            row=self.db.execute("SELECT origin_group FROM graph_nodes WHERE id=?",(node,)).fetchone()
            if not row:raise ValueError("unknown seed")
            origin=row["origin_group"] # caller cannot invent duplicate independent origins
            key=(origin,node)
            if strength>best.get(key,0):
                best[key]=strength;paths[key]=[];states[(origin,node,0)]=strength;heapq.heappush(queue,(-strength,0,origin,node,node,[]))
            seen_seeds.add(node)
        visits=0;edge_scan=0;max_edges=max_visits*32;truncated=False
        while queue and visits<max_visits and not truncated:
            neg,depth,origin,node,root,path=heapq.heappop(queue);score=-neg
            if score<states.get((origin,node,depth),0):continue
            visits+=1
            if depth>=max_depth:continue
            # Paths are bounded and each transition's weight <=1, decay<1.
            for edge in self.db.execute("SELECT * FROM graph_edges WHERE a=? AND status='verified' ORDER BY weight DESC,b,kind",(node,)):
                edge_scan+=1
                if edge_scan>max_edges:truncated=True;break
                dst=edge["b"];value=score*float(edge["weight"])*decay
                if dst==root or any(e["to"]==dst for e in path):continue
                if value<min_signal or value<=states.get((origin,dst,depth+1),0):continue
                states[(origin,dst,depth+1)]=value
                e={"from":node,"to":dst,"kind":edge["kind"],"weight":edge["weight"],"source":edge["source"],"verifier":edge["verifier"]}
                if value>best.get((origin,dst),0):best[(origin,dst)]=value;paths[(origin,dst)]=path+[e]
                heapq.heappush(queue,(-value,depth+1,origin,dst,root,path+[e]))
        by=collections.defaultdict(list)
        for (origin,node),score in best.items():
            by[node].append({"origin":origin,"activation":score,"path":paths[(origin,node)]})
        result=[]
        for node,contrib in by.items():
            row=self.db.execute("SELECT * FROM graph_nodes WHERE id=?",(node,)).fetchone()
            if row["kind"]==target_kind:
                result.append({"id":node,"label":row["label"],"ref":row["ref"],"source":row["source"],"score":sum(x["activation"] for x in contrib),"origins":len(contrib),"contributions":sorted(contrib,key=lambda x:x["origin"])})
        result.sort(key=lambda x:(-x["score"],-x["origins"],x["id"]))
        truncated=truncated or bool(queue)
        # Never label a partial search as certain. Rank results only.
        return {"status":"budget_exhausted" if truncated else "candidates" if result else "unknown","candidates":result[:top_k],"visits":visits,"edges_scanned":min(edge_scan,max_edges),"seeds":len(seen_seeds),"truncated":truncated,"ms":(time.perf_counter()-start)*1000}
    def search(self,q,**kwargs):return self.spread(self.seed_query(q),**kwargs)
