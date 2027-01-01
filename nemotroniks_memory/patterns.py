"""Packed binary association keys and optional classical Hopfield completion."""
from __future__ import annotations
import random,sqlite3
def bits(s,n=None):
    if not isinstance(s,str) or not s or len(s)>65536 or set(s)-{"0","1"} or (n is not None and len(s)!=n):raise ValueError("invalid bit pattern")
    return int(s,2)
def pack(s):return bits(s).to_bytes((len(s)+7)//8,"big")
def unpack(x,n):return format(int.from_bytes(x,"big"),f"0{n}b")
class PatternStore:
    def __init__(self,path):
        self.db=sqlite3.connect(path);self.db.row_factory=sqlite3.Row;self.db.executescript("""
        CREATE TABLE IF NOT EXISTS pattern_keys(id TEXT PRIMARY KEY, dimension INTEGER NOT NULL, signature BLOB NOT NULL, ref TEXT NOT NULL, source TEXT NOT NULL, verifier TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('verified','revoked')));
        CREATE INDEX IF NOT EXISTS pattern_dim ON pattern_keys(dimension,status);
        """)
    def remember(self,id,signature,ref,source,verifier):
        if any(not isinstance(x,str) or not x.strip() or len(x)>500 for x in (id,ref,source,verifier)):raise ValueError("pattern provenance required")
        with self.db:self.db.execute("INSERT INTO pattern_keys VALUES (?,?,?,?,?,?,'verified')",(id,len(signature),pack(signature),ref,source,verifier))
    def revoke(self,id):
        with self.db:self.db.execute("UPDATE pattern_keys SET status='revoked' WHERE id=?",(id,))
    def match(self,signature,mask=None,*,max_error=.2,margin=.03,limit=5,max_scan=100000):
        n=len(signature);q=bits(signature);mask_int=bits(mask,n) if mask is not None else (1<<n)-1;known=mask_int.bit_count()
        if not known or known<max(1,n//8):return {"status":"unknown","reason":"insufficient observed bits","candidates":[]}
        if not 0<=max_error<=.5 or not 0<=margin<=1 or type(limit) is not int or not 1<=limit<=20 or type(max_scan) is not int or not 1<=max_scan<=100000:raise ValueError("invalid pattern limits")
        count=self.db.execute("SELECT count(*) FROM pattern_keys WHERE dimension=? AND status='verified'",(n,)).fetchone()[0]
        if count>max_scan:return {"status":"budget_exhausted","reason":"too many candidate keys","candidates":[],"count":count}
        candidates=[]
        for r in self.db.execute("SELECT * FROM pattern_keys WHERE dimension=? AND status='verified'",(n,)):
            error=(((int.from_bytes(r["signature"],"big")^q)&mask_int).bit_count()/known)
            candidates.append({"id":r["id"],"ref":r["ref"],"source":r["source"],"error":error,"signature":unpack(r["signature"],n)})
        candidates.sort(key=lambda x:(x["error"],x["id"]))
        if not candidates or candidates[0]["error"]>max_error:return {"status":"unknown","candidates":candidates[:limit],"observed":known}
        if len(candidates)>1 and candidates[1]["error"]-candidates[0]["error"]<=margin:return {"status":"ambiguous","candidates":candidates[:limit],"observed":known}
        return {"status":"resolved","match":candidates[0],"candidates":candidates[:limit],"observed":known}
def hopfield_complete(patterns,cue,seed=1,max_sweeps=20):
    """Exact factorized Hebbian dynamics; not a proof of correctness of reconstruction."""
    n=len(cue);bits(cue)
    if not isinstance(patterns,list) or not 1<=len(patterns)<=256 or n>4096 or type(max_sweeps) is not int or not 1<=max_sweeps<=50:raise ValueError("Hopfield bounds")
    xs=[]
    for p in patterns:bits(p,n);xs.append([1 if x=="1" else -1 for x in p])
    s=[1 if x=="1" else -1 for x in cue];P=len(xs);proj=[sum(v*w for v,w in zip(p,s)) for p in xs];r=random.Random(seed)
    def energy():return -(sum(x*x for x in proj)-P*n)/(2*n)
    energies=[energy()];changes=[]
    for _ in range(max_sweeps):
        order=list(range(n));r.shuffle(order);f=0
        for i in order:
            h=sum(p[i]*d for p,d in zip(xs,proj))-P*s[i];v=1 if h>0 else -1 if h<0 else s[i]
            if v!=s[i]:
                delta=v-s[i]
                for j,p in enumerate(xs):proj[j]+=delta*p[i]
                s[i]=v;f+=1
        energies.append(energy());changes.append(f)
        if not f:break
    return {"pattern":"".join("1" if x==1 else "0" for x in s),"energies":energies,"changes":changes,"converged":changes[-1]==0,"verified":False}
