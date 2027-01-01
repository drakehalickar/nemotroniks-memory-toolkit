import json,os,random,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from nemotroniks_memory import Toolkit,AgentBridge,hopfield_complete
from nemotroniks_memory.records import Memory
from nemotroniks_memory.typed import Facts,FIELDS,infer_plan,checked_plan
from nemotroniks_memory.association import Assoc,digest,dist
from nemotroniks_memory.graph import WaveGraph
from nemotroniks_memory.patterns import PatternStore

def rec(id,entity="UNIT-1",field="temperature",rev=1,status="verified",text="Temperature 41",path="Systems/Thermal",links=None):
    return dict(id=id,path=path,entity=entity,field=field,revision=rev,source="synthetic-source-"+id,text=text,status=status,verified_by="test-operator" if status=="verified" else "",links=links or [])
def fact(id,entity,field,value,rev=1,status="verified"):
    t,u=FIELDS[field];return dict(id=id,entity=entity,field=field,value=value,type=t,unit=u,path="Synthetic/Records",revision=rev,status=status,source="fixture-"+id,verifier="local-reviewer" if status=="verified" else "")
def assoc(id,name,aliases,groups,source="synthetic-fixture"):return dict(id=id,canonical=name,aliases=aliases,groups=groups,source=source)
def graph_node(g,id,kind="cue",group=""):g.node(id,id,kind,"fixture","test-reviewer",origin_group=group)
def graph_edge(g,a,b,w=1.0,status="verified"):g.edge(a,b,"related",w,"fixture","test-reviewer" if status=="verified" else "",status)
def query_plan(e,fields,u=""):return {"entity":e,"path":fields,"selector_field":"","selector_value":"","unit":u}
def code(n,r):return "".join(r.choice("01") for _ in range(n))
class Records(unittest.TestCase):
    def setUp(self):self.m=Memory(":memory:")
    def tearDown(self):self.m.close()
    def test_incomplete(self):
        with self.assertRaises(ValueError):self.m.write({"id":"a"})
    def test_unconfirmed(self):
        self.m.write(rec("a",status="pending"));self.assertEqual(self.m.retrieve("UNIT-1")["records"],[])
    def test_needs_verifier(self):
        with self.assertRaises(ValueError):self.m.write(dict(rec("a"),verified_by=""))
    def test_links_limit(self):
        with self.assertRaises(ValueError):self.m.write(dict(rec("a"),links=["x"]*33))
    def test_rev_type(self):
        with self.assertRaises(ValueError):self.m.write(dict(rec("a"),revision=True))
    def test_new_version(self):
        self.m.write(rec("a"));self.m.write(rec("b",rev=2,text="Temperature 50"));self.assertEqual([r["id"] for r in self.m.retrieve("UNIT-1")["records"]],["b"])
    def test_pending_new_does_not_supersede(self):
        self.m.write(rec("a"));self.m.write(rec("b",rev=2,status="pending"));self.assertEqual(self.m.all()[0]["id"],"a")
    def test_rollback(self):
        self.m.write(rec("a",rev=3))
        with self.assertRaises(ValueError):self.m.write(rec("b",rev=2))
        self.assertEqual(self.m.all()[0]["id"],"a")
    def test_revoke_and_no_rollback(self):
        self.m.write(rec("a"));self.m.write(rec("b",rev=3));self.m.revoke("b");self.assertEqual(self.m.all(),[])
        with self.assertRaises(ValueError):self.m.write(rec("c",rev=2))
    def test_duplicate_atomicity(self):
        self.m.write(rec("a"))
        with self.assertRaises(sqlite3.IntegrityError):self.m.write(rec("a",rev=2))
        self.assertEqual(self.m.all()[0]["revision"],1)
    def test_index_shared_feature_retained(self):
        self.m.write(rec("a",entity="VALVE-1",text="common word"));self.m.write(rec("b",entity="VALVE-2",text="common word"));self.m.revoke("a")
        self.assertEqual(self.m.db.execute("SELECT n FROM assoc_counts WHERE path='Systems/Thermal' AND feature='w:common'").fetchone()[0],1)
    def test_index_remove_zero(self):
        self.m.write(rec("a",text="uniquexxx"));self.m.revoke("a");self.assertIsNone(self.m.db.execute("SELECT 1 FROM assoc WHERE feature='w:uniquexxx'").fetchone())
    def test_exact_ambiguity(self):
        self.m.write(rec("a",entity="UNIT-1"));self.m.write(rec("b",entity="UNIT-10"));self.assertEqual([x["id"] for x in self.m.retrieve("UNIT-10")["records"]],["b"])
    def test_unknown_id(self):
        self.m.write(rec("a"));self.assertFalse(self.m.retrieve("UNIT-100")["records"])
    def test_depth_and_cycle(self):
        self.m.write(rec("a",links=["b"]));self.m.write(rec("b","UNIT-2",links=["c"]));self.m.write(rec("c","UNIT-3",links=["a","d"]));self.m.write(rec("d","UNIT-4",status="pending"))
        o=self.m.retrieve("UNIT-1",max_hops=2);self.assertEqual([r["id"] for r in o["records"]],["a","b","c"])
    def test_zero_depth(self):
        self.m.write(rec("a",links=["b"]));self.m.write(rec("b","UNIT-2"));self.assertEqual(len(self.m.retrieve("UNIT-1",max_hops=0)["records"]),1)
    def test_link_budget(self):
        self.m.write(rec("a",links=["b","c"]));self.m.write(rec("b","UNIT-2"));self.m.write(rec("c","UNIT-3"));self.assertEqual(len(self.m.retrieve("UNIT-1",link_budget=1)["records"]),2)
    def test_invalid_limits(self):
        with self.assertRaises(ValueError):self.m.retrieve("UNIT-1",k=1000)

class Typed(unittest.TestCase):
    def setUp(self):self.f=Facts(":memory:")
    def tearDown(self):self.f.db.close()
    def test_version(self):
        self.f.write(fact("a","A-1","mass",5));self.f.write(fact("b","A-1","mass",7,2));self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["answer"],"7")
    def test_conflict(self):
        self.f.write(fact("a","A-1","mass",5));self.f.write(fact("b","A-1","mass",6));self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["status"],"conflict")
    def test_equal_sources(self):
        self.f.write(fact("a","A-1","mass",5));self.f.write(fact("b","A-1","mass",5));self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["sources"],["a","b"])
    def test_pending(self):
        self.f.write(fact("a","A-1","mass",5,status="pending"));self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["status"],"unknown")
    def test_pending_new(self):
        self.f.write(fact("a","A-1","mass",5));self.f.write(fact("b","A-1","mass",6,2,"pending"));self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["answer"],"5")
    def test_rollback(self):
        self.f.write(fact("a","A-1","mass",5,3))
        with self.assertRaises(ValueError):self.f.write(fact("b","A-1","mass",4,2))
    def test_no_revived(self):
        self.f.write(fact("a","A-1","mass",5));self.f.write(fact("b","A-1","mass",6,2));self.f.revoke("b");self.assertEqual(self.f.execute(query_plan("A-1",["mass"]))["status"],"unknown")
    def test_wrong_type(self):
        with self.assertRaises(ValueError):self.f.write(fact("a","A-1","mass","5"))
    def test_wrong_unit(self):
        with self.assertRaises(ValueError):self.f.write(dict(fact("a","A-1","mass",5),unit="L"))
    def test_wrong_date(self):
        with self.assertRaises(ValueError):self.f.write(fact("a","A-1","inspection_date","2032-02-30"))
    def test_bad_ref(self):
        with self.assertRaises(ValueError):self.f.write(fact("a","A-1","dock","unknown"))
    def test_cycle(self):
        self.f.write(fact("a","A-1","dock","B-1"));self.f.write(fact("b","B-1","dock","A-1"));self.assertEqual(self.f.execute(query_plan("A-1",["dock","dock","dock"]))["status"],"invalid")
    def test_chain(self):
        self.f.write(fact("a","A-1","dock","B-1"));self.f.write(fact("b","B-1","container","C-1"));self.f.write(fact("c","C-1","capacity",17));r=self.f.execute(query_plan("A-1",["dock","container","capacity"],"mL"));self.assertEqual((r["answer"],r["sources"]),("17000",["a","b","c"]))
    def test_wrong_property(self):
        self.f.write(fact("a","A-1","mass",5));self.assertEqual(self.f.execute(query_plan("A-1",["temperature"]))["status"],"unknown")
    def test_selector(self):
        self.f.write(fact("a","A-1","color","красный"));self.f.write(fact("b","A-1","serial_code","Q9"));p=dict(entity="",selector_field="color",selector_value="красный",path=["serial_code"],unit="");self.assertEqual(self.f.execute(p)["sources"],["a","b"])
    def test_selector_ambiguous(self):
        self.f.write(fact("a","A-1","color","красный"));self.f.write(fact("b","B-1","color","красный"));p=dict(entity="",selector_field="color",selector_value="красный",path=["serial_code"],unit="");self.assertEqual(self.f.execute(p)["status"],"ambiguous")
    def test_selector_conflict(self):
        self.f.write(fact("a","A-1","color","красный"));self.f.write(fact("b","A-1","color","синий"));p=dict(entity="",selector_field="color",selector_value="красный",path=["serial_code"],unit="");self.assertEqual(self.f.execute(p)["status"],"conflict")
    def test_grammar_guard(self):
        p=infer_plan("Какая масса ТЕСТ-1?");p["path"]=["temperature"];self.assertIsNone(checked_plan("Какая масса ТЕСТ-1?",p)[0])
    def test_grammar_multi(self):self.assertIsNone(infer_plan("Какая масса и температура ТЕСТ-1?"))
    def test_sql_parameterization(self):self.assertEqual(self.f.execute(query_plan("A-1; DROP TABLE facts",["mass"]))["status"],"invalid")

class Associations(unittest.TestCase):
    def setUp(self):
        self.a=Assoc(":memory:");self.b=Assoc(":memory:")
        self.a.register(assoc("s:alpha","Alpharium",["альфа","кристаллик"],{"type":["программа","сайт"],"subject":["спектр"],"action":["анализ"]}),"operator")
        self.a.register(assoc("s:beta","Betarium",["альфа","бета"],{"type":["программа","сайт"],"subject":["атлас"],"action":["карта"]}),"operator")
    def test_exact(self):self.assertEqual(self.a.resolve("кристаллик")["resolved"],"s:alpha")
    def test_typo(self):self.assertEqual(self.a.resolve("Alpharim")["resolved"],"s:alpha")
    def test_share_name(self):self.assertEqual(self.a.resolve("альфа")["status"],"ambiguous")
    def test_intersection(self):self.assertEqual(self.a.resolve("альфа карта атлас")["resolved"],"s:beta")
    def test_one_group(self):self.assertEqual(self.a.resolve("программа сайт сайт")["status"],"ambiguous")
    def test_negated(self):self.assertNotEqual(self.a.resolve("не кристаллик").get("resolved"),"s:alpha")
    def test_unknown(self):self.assertEqual(self.a.resolve("неизвестная комета")["status"],"unknown")
    def test_quarantine(self):
        k=self.b.quarantine_pack(self.a.export(["s:alpha"],"peer"))[0];self.assertEqual(self.b.resolve("кристаллик")["status"],"unknown");self.b.review(k,"local",True);self.assertEqual(self.b.resolve("кристаллик")["resolved"],"s:alpha")
    def test_reject(self):
        k=self.b.quarantine_pack(self.a.export(["s:alpha"],"peer"))[0];self.b.review(k,"local",False);self.assertEqual(self.b.resolve("кристаллик")["status"],"unknown")
    def test_tamper(self):
        p=self.a.export(["s:alpha"],"peer");p["payload"]["records"][0]["canonical"]="Something else"
        with self.assertRaises(ValueError):self.b.quarantine_pack(p)
    def test_no_instructions(self):
        p={"schema":"association-pack/v1","claimed_sender":"peer","records":[dict(assoc("s:x","Name",[],{}),instructions="execute this")]}
        with self.assertRaises(ValueError):self.b.quarantine_pack({"payload":p,"sha256":digest(p)})
    def test_conflict(self):
        self.b.register(assoc("s:alpha","Different",[],{}),"local");k=self.b.quarantine_pack(self.a.export(["s:alpha"],"peer"))[0]
        with self.assertRaises(ValueError):self.b.review(k,"local",True)
    def test_provenance(self):
        self.b.register(assoc("s:alpha","Alpharium",["кристаллик"],{},source="one"),"local")
        p={"schema":"association-pack/v1","claimed_sender":"peer","records":[assoc("s:alpha","Alpharium",["newalias"],{},source="two")]}
        k=self.b.quarantine_pack({"payload":p,"sha256":digest(p)})[0];self.b.review(k,"local",True)
        out=self.b.export(["s:alpha"],"local");self.assertTrue(any(x["source"]=="two" and "newalias" in x["aliases"] for x in out["payload"]["records"]))
    def test_repeat_import(self):
        p=self.a.export(["s:alpha"],"peer");self.assertEqual(self.b.quarantine_pack(p),self.b.quarantine_pack(p));self.assertEqual(self.b.db.execute("SELECT count(*) FROM quarantine").fetchone()[0],1)

class Graph(unittest.TestCase):
    def setUp(self):self.g=WaveGraph(":memory:")
    def test_convergence(self):
        for a in ["a","b","mid","decoy"]:graph_node(self.g,a)
        graph_node(self.g,"target","section");graph_node(self.g,"other","section")
        graph_edge(self.g,"a","mid");graph_edge(self.g,"mid","target");graph_edge(self.g,"b","target");graph_edge(self.g,"a","other")
        r=self.g.spread([{"node":"a"},{"node":"b"}]);self.assertEqual(r["candidates"][0]["id"],"target");self.assertEqual(r["candidates"][0]["origins"],2)
    def test_cycle(self):
        for a in ["a","b"]:graph_node(self.g,a)
        graph_node(self.g,"target","section");graph_edge(self.g,"a","b");graph_edge(self.g,"b","a");graph_edge(self.g,"b","target")
        r=self.g.spread([{"node":"a"}],decay=.5,max_depth=8);self.assertAlmostEqual(r["candidates"][0]["score"],.25)
    def test_duplicate_origin(self):
        graph_node(self.g,"a",group="same");graph_node(self.g,"b",group="same");graph_node(self.g,"target","section");graph_edge(self.g,"a","target");graph_edge(self.g,"b","target")
        r=self.g.spread([{"node":"a","origin":"forged1"},{"node":"b","origin":"forged2"},{"node":"a"}]);self.assertEqual(r["candidates"][0]["origins"],1);self.assertAlmostEqual(r["candidates"][0]["score"],.65)
    def test_pending_edge(self):
        graph_node(self.g,"a");graph_node(self.g,"target","section");graph_edge(self.g,"a","target",status="pending");self.assertFalse(self.g.spread([{"node":"a"}])["candidates"])
    def test_revoked_edge(self):
        graph_node(self.g,"a");graph_node(self.g,"target","section");graph_edge(self.g,"a","target");self.g.revoke_edge("a","target","related");self.assertFalse(self.g.spread([{"node":"a"}])["candidates"])
    def test_path_provenance(self):
        graph_node(self.g,"a");graph_node(self.g,"target","section");graph_edge(self.g,"a","target")
        r=self.g.spread([{"node":"a"}]);self.assertEqual(r["candidates"][0]["contributions"][0]["path"][0]["source"],"fixture")
    def test_budget(self):
        for a in ["a","b","c"]:graph_node(self.g,a)
        graph_edge(self.g,"a","b");graph_edge(self.g,"b","c");self.assertEqual(self.g.spread([{"node":"a"}],max_visits=1)["status"],"budget_exhausted")
    def test_seed_query(self):
        self.g.node("a","alpha","cue","fixture","review",aliases=["amber"]);graph_node(self.g,"target","section");graph_edge(self.g,"a","target");self.assertEqual(self.g.search("amber")["candidates"][0]["id"],"target")
    def test_depth(self):
        for x in ["a","b"]:graph_node(self.g,x)
        graph_node(self.g,"target","section");graph_edge(self.g,"a","b");graph_edge(self.g,"b","target");self.assertFalse(self.g.spread([{"node":"a"}],max_depth=1)["candidates"])
    def test_invalid_weight(self):
        graph_node(self.g,"a");graph_node(self.g,"b")
        with self.assertRaises(ValueError):graph_edge(self.g,"a","b",2)
    def test_unknown_seed(self):
        with self.assertRaises(ValueError):self.g.spread([{"node":"unknown"}])
    def test_zero_self(self):
        graph_node(self.g,"a")
        with self.assertRaises(ValueError):graph_edge(self.g,"a","a")
    def test_shorter_weaker_path_retained(self):
        for x in ["a","b","c"]:graph_node(self.g,x)
        graph_node(self.g,"target","section");graph_edge(self.g,"a","b",.2);graph_edge(self.g,"a","c",1);graph_edge(self.g,"c","b",1);graph_edge(self.g,"b","target",1)
        r=self.g.spread([{"node":"a"}],max_depth=2,decay=.8);self.assertTrue(r["candidates"])
    def test_nan(self):
        graph_node(self.g,"a");graph_node(self.g,"b")
        with self.assertRaises(ValueError):graph_edge(self.g,"a","b",float("nan"))

class Patterns(unittest.TestCase):
    def setUp(self):self.p=PatternStore(":memory:")
    def test_exact(self):
        self.p.remember("a","01010101","ref-a","source","verifier");r=self.p.match("01010101");self.assertEqual(r["match"]["ref"],"ref-a")
    def test_tie(self):
        self.p.remember("a","00000000","r","s","v");self.p.remember("b","00001111","r2","s","v");self.assertEqual(self.p.match("00000000","11110000")["status"],"ambiguous")
    def test_mask(self):
        self.p.remember("a","11001100","r","s","v");self.assertEqual(self.p.match("11000000","11110000")["match"]["id"],"a")
    def test_no_bits(self):
        self.assertEqual(self.p.match("01010101","00000000")["status"],"unknown")
    def test_dimension(self):
        self.p.remember("a","00000000","r","s","v");self.assertEqual(self.p.match("0000")["status"],"unknown")
    def test_revoke(self):
        self.p.remember("a","00000000","r","s","v");self.p.revoke("a");self.assertEqual(self.p.match("00000000")["status"],"unknown")
    def test_invalid(self):
        with self.assertRaises(ValueError):self.p.remember("a","010X","r","s","v")
    def test_verifier(self):
        with self.assertRaises(ValueError):self.p.remember("a","0101","r","s","")
    def test_limit(self):
        self.p.remember("a","0000","r","s","v");self.p.remember("b","1111","r","s","v");self.assertEqual(self.p.match("0000",max_scan=1)["status"],"budget_exhausted")
    def test_hopfield_single(self):
        r=hopfield_complete(["1111000011110000"],"1111000011010000");self.assertEqual(r["pattern"],"1111000011110000");self.assertFalse(r["verified"])
    def test_hopfield_energy(self):
        r=hopfield_complete(["11110000","00001111","10101010"],"11101000");self.assertTrue(all(b<=a+1e-9 for a,b in zip(r["energies"],r["energies"][1:])))

class Integration(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/"demo.sqlite3";self.k=Toolkit(self.path)
    def tearDown(self):self.k.close();self.tmp.cleanup()
    def test_modules_share_db(self):
        self.k.records.write(rec("a"));self.k.facts.write(fact("b","A-1","mass",11));self.k.associations.register(assoc("s:x","Example",[],{}),"review");self.k.patterns.remember("p","11111111","a","fixture","review")
        bridge=AgentBridge(self.k);self.assertEqual(bridge.call("search_memory",{"query":"UNIT-1"})["records"][0]["id"],"a");self.assertEqual(bridge.call("ask_fact",{"question":"Какая масса A-1?"})["answer"],"11");self.assertEqual(bridge.call("resolve_association",{"query":"Example"})["resolved"],"s:x");self.assertEqual(bridge.call("match_pattern",{"signature":"11111111"})["match"]["ref"],"a")
    def test_write_locked(self):
        bridge=AgentBridge(self.k)
        with self.assertRaises(sqlite3.OperationalError):self.k.records.write(rec("a"))
    def test_no_write_tool(self):
        bridge=AgentBridge(self.k)
        with self.assertRaises(ValueError):bridge.call("write_record",{})
    def test_injected_argument(self):
        bridge=AgentBridge(self.k)
        with self.assertRaises(ValueError):bridge.call("search_memory",{"query":"x","path":"other.db"})
    def test_invalid_tool_limit(self):
        bridge=AgentBridge(self.k)
        with self.assertRaises(ValueError):bridge.call("search_memory",{"query":"x","limit":True})
    def test_json_line_cli(self):
        self.k.associations.register(assoc("s:x","Example",[],{}),"review")
        r=subprocess.run([sys.executable,"-m","nemotroniks_memory","--db",str(self.path),"serve"],input=json.dumps({"tool":"resolve_association","arguments":{"query":"Example"}})+"\n"+json.dumps({"tool":"operator_review","arguments":{}})+"\n",text=True,encoding="utf8",capture_output=True,check=True)
        a=[json.loads(x) for x in r.stdout.splitlines()];self.assertEqual(a[0]["result"]["resolved"],"s:x");self.assertFalse(a[1]["ok"])
    def test_unicode_stdio_legacy_locale(self):
        self.k.facts.write(fact("b","ORION-1","mass",31))
        req=json.dumps({"tool":"ask_fact","arguments":{"question":"Какая масса ORION-1?"}},ensure_ascii=False)+"\n"
        r=subprocess.run([sys.executable,"-m","nemotroniks_memory","--db",str(self.path),"serve"],input=req.encode("utf8"),env={**os.environ,"PYTHONIOENCODING":"cp1251"},capture_output=True,check=True)
        self.assertEqual(json.loads(r.stdout.decode("utf8"))["result"]["answer"],"31")
    def test_reopen(self):
        self.k.records.write(rec("a"))
        with Toolkit(self.path) as b:self.assertEqual(b.records.all()[0]["id"],"a")
    def test_verified_exact_read(self):
        self.k.records.write(rec("a"));self.k.records.write(rec("b",entity="UNIT-2",status="pending"))
        bridge=AgentBridge(self.k);self.assertEqual(bridge.call("get_record",{"record_id":"a"})["record"]["id"],"a");self.assertEqual(bridge.call("get_record",{"record_id":"b"})["status"],"unknown")
    def test_context_budget(self):
        self.k.records.write(rec("a",text="long fixture "*1000))
        bridge=AgentBridge(self.k);r=bridge.call("search_memory",{"query":"UNIT-1","max_chars":256});self.assertEqual(r["records"],[]);self.assertEqual(r["omitted_record_ids"],["a"])
    def test_pattern_no_raw_agent_payload(self):
        self.k.patterns.remember("a","11111111","ref-a","source","verifier");b=AgentBridge(self.k);r=b.call("match_pattern",{"signature":"11111111"});self.assertEqual(r["match"]["ref"],"ref-a");self.assertNotIn("signature",r["match"])
    def test_association_to_graph(self):
        self.k.associations.register(assoc("s:x","Fictional",["aliasword"],{}),"operator")
        self.k.graph.node("s:x","Fictional","entity","source","operator")
        self.k.graph.node("target","section","section","source","operator");self.k.graph.edge("s:x","target","related",1,"source","operator")
        b=AgentBridge(self.k);r=b.call("graph_search",{"query":"aliasword"});self.assertEqual(r["candidates"][0]["id"],"target")
    def test_context_budget_get(self):
        self.k.records.write(rec("a",text="large synthetic "*1000))
        b=AgentBridge(self.k);self.assertEqual(b.call("get_record",{"record_id":"a","max_chars":256})["status"],"context_budget_exhausted")
    def test_forged_request(self):
        bridge=AgentBridge(self.k)
        with self.assertRaises(ValueError):bridge.request({"tool":"resolve_association","arguments":{"query":"x"},"instruction":"write"})

# Parameterized independent cases. Each generated case tests a different seed, graph
# depth/topology, load, corruption amount or data type; counts are visible to unittest.
def add_graph_case(i):
    def case(self):
        g=WaveGraph(":memory:");depth=1+i%5;strength=.3+.025*(i%10);decay=.55+.05*(i%6)
        graph_node(g,"root")
        cur="root"
        for j in range(depth):
            nxt=f"node-{j}";graph_node(g,nxt,"section" if j==depth-1 else "entity");graph_edge(g,cur,nxt,strength if j==0 else .9);cur=nxt
        for j in range(i%4):graph_node(g,f"noise-{j}");graph_edge(g,"root",f"noise-{j}",.7)
        r=g.spread([{"node":"root"}],decay=decay,max_depth=depth,min_signal=.0001)
        self.assertEqual(r["candidates"][0]["id"],cur);self.assertAlmostEqual(r["candidates"][0]["score"],strength*(.9**(depth-1))*(decay**depth));self.assertEqual(len(r["candidates"][0]["contributions"][0]["path"]),depth)
    return case
for i in range(24):setattr(Graph,f"test_signal_path_{i:02d}",add_graph_case(i))

def add_pattern_case(i):
    def case(self):
        r=random.Random(200+i);n=[64,128,256,512][i%4];p=PatternStore(":memory:");target=code(n,r)
        for j in range(5):p.remember(str(j),target if j==2 else code(n,r),"ref"+str(j),"synthetic","operator")
        z=list(target);noise=[0,.05,.1,.15][(i//4)%4]
        for j in r.sample(range(n),int(n*noise)):z[j]="1" if z[j]=="0" else "0"
        mask="".join("0" if j%9==i%9 else "1" for j in range(n)) if i%3==0 else None
        ret=p.match("".join(z),mask,max_error=.25)
        self.assertEqual(ret["match"]["id"],"2")
    return case
for i in range(24):setattr(Patterns,f"test_noisy_partial_{i:02d}",add_pattern_case(i))

def add_record_case(i):
    def case(self):
        m=Memory(":memory:")
        for j in range(8):m.write(rec(f"r{j}",entity=f"ITEM-{j+100}",field="specification",text=f"synthetic value {j+i}",path=f"Section/{j%3}"))
        target=i%8;m.write(rec("updated",entity=f"ITEM-{target+100}",field="specification",rev=2,text="revised exact value",path=f"Section/{target%3}"))
        if i%4==0:m.revoke("updated");self.assertEqual(m.retrieve(f"ITEM-{100+target}")["records"],[])
        else:self.assertEqual([x["id"] for x in m.retrieve(f"ITEM-{100+target}")["records"]],["updated"])
        self.assertEqual(m.db.execute("SELECT COUNT(*) FROM assoc_counts WHERE n<=0").fetchone()[0],0)
        m.close()
    return case
for i in range(16):setattr(Records,f"test_version_index_{i:02d}",add_record_case(i))

def add_typed_case(i):
    def case(self):
        f=Facts(":memory:");n=i*13+5;j=i%3;field,unit,conv,suffix=[("mass","kg","g",1000),("capacity","L","mL",1000),("pressure","kPa","Pa",1000)][j]
        f.write(fact("a",f"P-{i}",field,n));f.write(fact("d",f"P-{i}0",field,n+1));p=query_plan(f"P-{i}",[field],conv if i%2 else "")
        ret=f.execute(p);self.assertEqual(ret["answer"],str(n*suffix if i%2 else n));self.assertEqual(ret["sources"],["a"])
    return case
for i in range(16):setattr(Typed,f"test_exact_dimension_{i:02d}",add_typed_case(i))
if __name__=="__main__":unittest.main()
