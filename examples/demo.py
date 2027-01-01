"""An entirely fictional small dataset, in a host-selected new SQLite database."""
import argparse,json
from pathlib import Path
from nemotroniks_memory import Toolkit,AgentBridge
def seed(k):
    k.associations.register({"id":"demo:orion","canonical":"Orion Archive","aliases":["звездный архив","орий"],"groups":{"type":["библиотека","архив"],"topic":["звезды","созвездия"],"purpose":["каталог","поиск"]},"source":"synthetic-demo"},"demo-operator")
    k.associations.register({"id":"demo:libra","canonical":"Libra Archive","aliases":["либра"],"groups":{"type":["библиотека","архив"],"topic":["книги"],"purpose":["каталог","поиск"]},"source":"synthetic-demo"},"demo-operator")
    k.records.write({"id":"D1","entity":"ORION-1","field":"reference","path":"Research/Star catalog","text":"Fictional Orion catalog section has 31 entries.","revision":1,"status":"verified","source":"demo-record","verified_by":"demo-operator","links":[]})
    k.facts.write({"id":"F1","entity":"ORION-1","field":"mass","type":"integer","value":31,"unit":"kg","path":"Research/Instrument","revision":1,"status":"verified","source":"demo-fact","verifier":"demo-operator"})
    k.graph.node("a","звезды","cue","demo","operator",origin_group="subject")
    k.graph.node("b","каталог","cue","demo","operator",origin_group="purpose")
    k.graph.node("c","астрономия","entity","demo","operator")
    k.graph.node("target","Research/Star catalog","section","demo","operator",ref="D1")
    k.graph.node("other","Library/Books","section","demo","operator")
    k.graph.edge("a","c","related",.9,"demo","operator")
    k.graph.edge("c","target","indicates",.9,"demo","operator")
    k.graph.edge("b","target","indicates",.9,"demo","operator")
    k.graph.edge("b","other","indicates",.9,"demo","operator")
    k.patterns.remember("key1","1011001010110010","D1","demo-pattern","operator")
    k.patterns.remember("key2","0010110000101100","F1","demo-pattern","operator")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",default="demo.sqlite3");a=p.parse_args()
    if Path(a.db).exists():raise SystemExit("Select a new demo database; existing data untouched.")
    with Toolkit(a.db) as k:
        seed(k);bridge=AgentBridge(k)
        for name,args in [
            ("resolve_association",{"query":"звездный архив"}),
            ("search_memory",{"query":"ORION-1 catalog"}),
            ("ask_fact",{"question":"Какая масса ORION-1?"}),
            ("graph_search",{"query":"звезды каталог"}),
            ("match_pattern",{"signature":"1011001010110011","max_error":.2})
        ]:print(json.dumps({"tool":name,"result":bridge.call(name,args)},ensure_ascii=False))
