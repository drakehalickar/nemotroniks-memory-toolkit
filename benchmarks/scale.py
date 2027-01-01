"""Synthetic scale pilot, does not read user files. Run from repository root."""
import argparse,json,random,statistics,sys,tempfile,time
from pathlib import Path
from nemotroniks_memory.records import Memory
from nemotroniks_memory.graph import WaveGraph
def pct(a,p):return sorted(a)[min(len(a)-1,int(len(a)*p))]
def doc(i):
    return dict(id=f"SYN-{i}",path=f"Section-{i%100}/Chapter-{i%10}",entity=f"ITEM-{i}",field="limit",revision=1,text=f"Verified fictional item ITEM-{i} has threshold {i*7+11} units. Synthetic laboratory record, monthly validation.",source=f"generated-{i}",status="verified",verified_by="synthetic-fixture",links=[])
def run(n):
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"records.sqlite3";m=Memory(path);start=time.perf_counter()
        for i in range(n):m.write(doc(i))
        build=time.perf_counter()-start
        r=random.Random(454+n);exact=[];broad=[];correct=0
        for i in r.sample(range(n),min(n,50)):
            out=m.retrieve(f"threshold of ITEM-{i}")
            exact.append(out["ms"]);correct+=out["records"][0]["id"]==f"SYN-{i}"
        for j in range(6):
            out=m.retrieve(["fictional laboratory threshold","monthly validation","synthetic item","threshold units","chapter record","verified validation"][j],k=4)
            broad.append(out["ms"])
        unknown=m.retrieve(f"threshold of ITEM-{n+1000}")["records"]==[]
        m.close()
        return {"records":n,"build_seconds":build,"db_bytes":path.stat().st_size,"exact_queries":len(exact),"correct":correct,"unknown_ok":unknown,"exact_p50_ms":statistics.median(exact),"exact_p95_ms":pct(exact,.95),"broad_p50_ms":statistics.median(broad),"broad_p95_ms":pct(broad,.95)}
def graph_run(n=1000):
    g=WaveGraph(":memory:")
    for i in range(n):g.node(f"n{i}",f"Cue{i}","section" if i>=n//2 else "cue","fixture","test")
    for i in range(n):
        for delta in [1,7,31]:
            j=(i+delta)%n
            if i!=j:g.edge(f"n{i}",f"n{j}","related",.7,"fixture","test")
    rows=[]
    for i in range(30):
        r=g.spread([{"node":f"n{i*11}"},{"node":f"n{(i*11+5)%n}"}],max_depth=5,max_visits=300)
        rows.append(r)
    return {"nodes":n,"edges":3*n,"queries":len(rows),"median_ms":statistics.median(x["ms"] for x in rows),"max_visits":max(x["visits"] for x in rows),"truncated":sum(x["truncated"] for x in rows)}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--sizes",nargs="+",type=int,default=[100,1000,10000]);p.add_argument("--output",default="benchmarks/scale-results.json");a=p.parse_args()
    data=[]
    for n in a.sizes:
        r=run(n);print(r,flush=True);data.append(r)
    g=graph_run();print(g,flush=True)
    Path(a.output).write_text(json.dumps({"records":data,"graph":g},indent=2),encoding="utf8")
