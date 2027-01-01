"""Operator CLI and read-only JSON lines agent interface."""
import argparse,json,sys
from pathlib import Path
from .api import Toolkit,AgentBridge,TOOLS
def read_file(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def emit(x):print(json.dumps(x,ensure_ascii=False,default=str),flush=True)
def serve(k):
    bridge=AgentBridge(k)
    for line in sys.stdin:
        try:emit({"ok":True,"result":bridge.request(json.loads(line))})
        except (ValueError,TypeError,KeyError) as e:emit({"ok":False,"error":str(e)})
        except Exception:emit({"ok":False,"error":"internal tool error"})
def main():
    # JSON-lines protocol is UTF-8 even on legacy Windows code pages.
    if hasattr(sys.stdin,"reconfigure"):sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    p=argparse.ArgumentParser();p.add_argument("--db",default="nemotroniks.sqlite3")
    sub=p.add_subparsers(dest="cmd",required=True);sub.add_parser("init");sub.add_parser("tools");sub.add_parser("serve")
    x=sub.add_parser("call");x.add_argument("tool");x.add_argument("arguments")
    for name in ("write-record","write-fact","register-association","graph-node","graph-edge","remember-pattern"):
        x=sub.add_parser(name);x.add_argument("file")
        if name=="register-association":x.add_argument("--verifier",required=True)
    x=sub.add_parser("export-associations");x.add_argument("output");x.add_argument("sender");x.add_argument("ids",nargs="+")
    x=sub.add_parser("import-associations");x.add_argument("file")
    x=sub.add_parser("review-association");x.add_argument("digest");x.add_argument("--verifier",required=True);x.add_argument("--approve",action="store_true")
    sub.add_parser("pending-associations")
    a=p.parse_args()
    if a.cmd=="tools":emit(TOOLS);return
    if a.cmd in ("serve","call") and not Path(a.db).is_file():p.error("initialize database first")
    with Toolkit(a.db) as k:
        if a.cmd=="init":emit({"ok":True})
        elif a.cmd=="call":emit({"ok":True,"result":AgentBridge(k).call(a.tool,json.loads(a.arguments))})
        elif a.cmd=="serve":serve(k)
        elif a.cmd=="write-record":k.records.write(read_file(a.file));emit({"ok":True})
        elif a.cmd=="write-fact":k.facts.write(read_file(a.file));emit({"ok":True})
        elif a.cmd=="register-association":k.associations.register(read_file(a.file),a.verifier);emit({"ok":True})
        elif a.cmd=="graph-node":k.graph.node(**read_file(a.file));emit({"ok":True})
        elif a.cmd=="graph-edge":k.graph.edge(**read_file(a.file));emit({"ok":True})
        elif a.cmd=="remember-pattern":k.patterns.remember(**read_file(a.file));emit({"ok":True})
        elif a.cmd=="export-associations":
            Path(a.output).write_text(json.dumps(k.associations.export(a.ids,a.sender),ensure_ascii=False,indent=2),encoding="utf8");emit({"ok":True})
        elif a.cmd=="import-associations":emit({"quarantined":k.associations.quarantine_pack(read_file(a.file))})
        elif a.cmd=="review-association":k.associations.review(a.digest,a.verifier,a.approve);emit({"ok":True})
        elif a.cmd=="pending-associations":emit([dict(r) for r in k.associations.db.execute("SELECT * FROM quarantine WHERE status='pending'")])
if __name__=="__main__":main()
