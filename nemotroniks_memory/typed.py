"""TypedFactTool: deterministic, source-bound reads, no model generated factual answer."""
from __future__ import annotations
import argparse, datetime, decimal, json, re, sqlite3
from pathlib import Path
FIELDS={
 "temperature":("integer","C"), "mass":("integer","kg"),"capacity":("integer","L"),
 "access_code":("string",""),"serial_code":("string",""),"firmware":("string",""),
 "probe":("ref",""),"inspection_date":("date",""),"dock":("ref",""),"container":("ref",""),
 "color":("string",""),"owner":("string",""),"pressure":("integer","kPa")
}
DESC={
 "temperature":"температура, нагрев, температурный порог",
 "mass":"масса, вес",
 "capacity":"объём, вместимость, литры",
 "access_code":"код допуска/доступа",
 "serial_code":"серийный/буквенный код",
 "firmware":"версия прошивки",
 "probe":"подключённый зонд или датчик, ссылка на прибор",
 "inspection_date":"дата поверки",
 "dock":"подключённый док, ссылка",
 "container":"контейнер дока, ссылка",
 "color":"цвет метки, фильтр",
 "owner":"владелец",
 "pressure":"давление"
}
def norm(s):return str(s).casefold().replace("ё","е").strip()
def eid(s):return norm(s)
def explicit_ids(q):return set(re.findall(r"\b[а-яёa-z]+-\d+\b",norm(q)))
def unknown(status,detail,source_ids=None):
    return {"status":status,"answer":"UNKNOWN" if status!="ambiguous" and status!="conflict" else status.upper(),"unit":"","sources":source_ids or [],"detail":detail}

class Facts:
    def __init__(self,path):
        self.db=sqlite3.connect(path);self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY, entity TEXT NOT NULL, field TEXT NOT NULL,
           value TEXT NOT NULL, type TEXT NOT NULL, unit TEXT NOT NULL, path TEXT NOT NULL,
           revision INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('verified','pending','revoked','superseded')),
           source TEXT NOT NULL, verifier TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS heads(entity TEXT NOT NULL, field TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY(entity,field));
        CREATE INDEX IF NOT EXISTS facts_lookup ON facts(entity,field,status,revision);
        CREATE INDEX IF NOT EXISTS fact_filter ON facts(field,value,status);
        """)
    def write(self,r):
        need={"id","entity","field","value","type","unit","path","revision","status","source"}
        if not need<=set(r):raise ValueError("missing fields")
        if r["field"] not in FIELDS or tuple((r["type"],r["unit"]))!=FIELDS[r["field"]]:raise ValueError("wrong type or unit")
        if type(r["revision"]) is not int or r["revision"]<1:raise ValueError("bad revision")
        v=r["value"]
        if r["type"]=="integer" and type(v) is not int:raise ValueError("integer required")
        if r["type"] in ("date","ref","string") and (not isinstance(v,str) or not v.strip()):raise ValueError("value must be string")
        if r["type"]=="date":datetime.date.fromisoformat(v)
        if r["type"]=="ref":
            if not re.fullmatch(r"[а-яёa-z]+-\d+",eid(v)):raise ValueError("invalid ref")
            v=eid(v)
        if r["field"]=="color":v=norm(v)
        if r["status"]=="verified" and not r.get("verifier"):raise ValueError("verifier required")
        if not r["source"] or not r["path"]:raise ValueError("source and path required")
        entity=eid(r["entity"]);field=r["field"];rev=r["revision"]
        if not re.fullmatch(r"[а-яёa-z]+-\d+",entity):raise ValueError("bad entity")
        with self.db:
            if r["status"]=="verified":
                head=self.db.execute("SELECT version FROM heads WHERE entity=? AND field=?",(entity,field)).fetchone()
                if head and rev<head[0]:raise ValueError("rollback prohibited")
                if head and rev>head[0]:self.db.execute("UPDATE facts SET status='superseded' WHERE entity=? AND field=? AND status='verified'",(entity,field))
                self.db.execute("INSERT INTO heads VALUES (?,?,?) ON CONFLICT(entity,field) DO UPDATE SET version=excluded.version",(entity,field,rev))
            self.db.execute("INSERT INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?)",(r["id"],entity,field,json.dumps(v,ensure_ascii=False),r["type"],r["unit"],r["path"],rev,r["status"],r["source"],r.get("verifier","")))
    def revoke(self,id):
        with self.db:self.db.execute("UPDATE facts SET status='revoked' WHERE id=?",(id,))
    def facts(self,entity,field):
        return [dict(r) for r in self.db.execute("SELECT f.* FROM facts f JOIN heads h ON f.entity=h.entity AND f.field=h.field AND f.revision=h.version WHERE f.entity=? AND f.field=? AND f.status='verified' ORDER BY f.id",(eid(entity),field))]
    def execute(self,plan):
        if not isinstance(plan,dict):return unknown("invalid","plan must be object")
        root=plan.get("entity","");sel=plan.get("selector_field","");val=plan.get("selector_value","");path=plan.get("path",[])
        if not isinstance(root,str) or not isinstance(sel,str) or not isinstance(val,str) or not isinstance(path,list) or not 1<=len(path)<=4 or any(not isinstance(f,str) or f not in FIELDS for f in path):
            return unknown("invalid","invalid plan schema")
        proof=[];trace=[]
        if sel:
            if root or sel!="color" or norm(val) not in {"красный","фиолетовый","синий","зеленый","желтый","белый","черный"}:return unknown("invalid","invalid selector")
            candidates=[r["entity"] for r in self.db.execute("SELECT DISTINCT entity FROM facts WHERE field=? AND value=? AND status='verified'",(sel,json.dumps(norm(val),ensure_ascii=False)))]
            matches=[];conflicting=[]
            for candidate in candidates:
                a=self.facts(candidate,sel)
                vals={json.loads(x['value']) for x in a}
                if len(vals)>1 and norm(val) in vals:conflicting.extend(x['id'] for x in a)
                if len(vals)==1 and norm(val) in vals:matches.append((candidate,a))
            if conflicting:return unknown('conflict','selector has conflicting verified values',conflicting)
            if len(matches)!=1:
                return unknown("ambiguous" if matches else "unknown","selector not unique" if matches else "selector not found", [r["id"] for _,rs in matches for r in rs])
            root,rs=matches[0];proof.extend(r["id"] for r in rs);trace.append({"entity":root,"field":sel,"value":norm(val),"sources":[x["id"] for x in rs]})
        elif not re.fullmatch(r"[а-яёa-z]+-\d+",eid(root)):return unknown("invalid","exact entity required")
        current=eid(root);visited=set()
        for i,field in enumerate(path):
            if (current,field) in visited:return unknown("invalid","cycle",proof)
            visited.add((current,field));recs=self.facts(current,field)
            if not recs:return unknown("unknown",f"no verified {current}/{field}",proof)
            values={(x["value"],x["type"],x["unit"]) for x in recs};ids=[x["id"] for x in recs];proof+=ids
            if len(values)!=1:return unknown("conflict",f"conflicting confirmed values of {current}/{field}",proof)
            v=json.loads(recs[0]["value"]);kind=recs[0]["type"];unit=recs[0]["unit"]
            trace.append({"entity":current,"field":field,"value":v,"type":kind,"unit":unit,"sources":ids,"source_records":[{"id":x["id"],"source":x["source"],"revision":x["revision"],"path":x["path"]} for x in recs]})
            if i<len(path)-1:
                if kind!="ref":return unknown("invalid","cannot traverse a non-reference",proof)
                current=eid(v)
        # Convert units only by explicit declared conversion; raw evidence retains original quantity.
        req=plan.get("unit","")
        if req and req!=unit:
            conversion={("L","mL"):1000,("kg","g"):1000,("kPa","Pa"):1000}
            if (unit,req) not in conversion or kind!="integer":return unknown("unsupported","unit mismatch",proof)
            v=v*conversion[(unit,req)];unit=req
        return {"status":"ok","answer":str(v).upper() if kind=="ref" else str(v),"unit":unit,"sources":list(dict.fromkeys(proof)),"trace":trace}

COLORS={"красн":"красный","фиолетов":"фиолетовый","син":"синий","зелен":"зеленый","желт":"желтый","бел":"белый","черн":"черный"}
def infer_terminal(q):
    s=norm(q)
    # A request for multiple unrelated values exceeds this atomic tool's contract.
    found=[]
    for field,pattern in [
      ("temperature",r"температур|нагрев"),("mass",r"масс|весит|вес "),
      ("capacity",r"объем|вместимост|литр|миллилитр"),("pressure",r"давлен"),
      ("inspection_date",r"поверк|откалибр"),("firmware",r"прошивк"),
      ("owner",r"владел"),("serial_code",r"серийн|буквенн"),
      ("access_code",r"\bкод\b|допуск|доступ")
    ]:
        if re.search(pattern,s):found.append(field)
    if "serial_code" in found and "access_code" in found:found.remove("access_code")
    if len(found)==1:return found[0]
    if len(found)>1:return None
    if re.search("зонд|датчик",s):return "probe"
    if re.search("контейнер",s):return "container"
    if re.search(r"\bдок",s):return "dock"
    return None
def infer_plan(q):
    ids=explicit_ids(q);s=norm(q);field=infer_terminal(q)
    if not field:return None
    root="";sel="";val=""
    if len(ids)==1:root=next(iter(ids))
    elif not ids and "метк" in s:
        colors=[v for prefix,v in COLORS.items() if re.search(r"\b"+prefix,s)]
        if len(colors)!=1:return None
        sel="color";val=colors[0]
    else:return None
    path=[]
    if field=="inspection_date" and re.search("зонд|датчик",s):path.append("probe")
    if field=="capacity" and re.search(r"\bдок",s):path.append("dock")
    if field=="capacity" and re.search("контейнер",s) and "dock" in path:path.append("container")
    path.append(field)
    unit=""
    if "миллилитр" in s or re.search(r"\bмл\b",s):unit="mL"
    elif "грамм" in s and "килограмм" not in s:unit="g"
    elif "паскал" in s and "килопаскал" not in s:unit="Pa"
    return {"entity":root,"selector_field":sel,"selector_value":val,"path":path,"unit":unit}
def checked_plan(q,plan):
    wanted=explicit_ids(q)
    # Ground and verify independently when the controlled vocabulary provides a complete plan.
    expected=infer_plan(q)
    if expected is None:return None,"outside controlled query grammar"
    if not isinstance(plan,dict):return None,"invalid model plan"
    normalized={"entity":eid(plan.get("entity","")),"selector_field":norm(plan.get("selector_field","")),"selector_value":norm(plan.get("selector_value","")),"path":plan.get("path",[]),"unit":plan.get("unit","")}
    if normalized!=expected:return None,"model plan differs from independently parsed entity/property/path/unit"
    return normalized,None
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",default="facts.sqlite3");sub=p.add_subparsers(dest="cmd",required=True)
    w=sub.add_parser("write");w.add_argument("record_json")
    a=sub.add_parser("ask");a.add_argument("question")
    x=sub.add_parser("execute");x.add_argument("plan_json")
    r=sub.add_parser("revoke");r.add_argument("id")
    args=p.parse_args();m=Facts(args.db)
    if args.cmd=="write":m.write(json.loads(Path(args.record_json).read_text(encoding="utf-8-sig")));print("OK")
    elif args.cmd=="revoke":m.revoke(args.id);print("OK")
    elif args.cmd=="ask":plan=infer_plan(args.question);print(json.dumps(m.execute(plan) if plan else unknown("unsupported","no unambiguous plan"),ensure_ascii=False,indent=2))
    else:print(json.dumps(m.execute(json.loads(Path(args.plan_json).read_text(encoding="utf-8-sig"))),ensure_ascii=False,indent=2))
