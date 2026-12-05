"""ORACLE model registry and promotion gate."""
from qe.p06_oracle.governance import Registry

def test_registry_gate(tmp_path):
    r=Registry(tmp_path)
    res={"underlying":"NIFTY","folds":[{}]*13,"models":{"by_horizon":{"5M":{"VOL":{"n":10,"log_loss":1.0,"beats_baseline":True},"META":{"n":10,"log_loss":1.1,"beats_baseline":False}}}}}
    r.add_run("x",res); r.add_run("x",res)
    v=r.view(); print(len(v["challengers"]), [c["gate"] for c in v["challengers"]])
    assert r.request("x","vol-1.0","t")["status"] == "PENDING APPROVAL"
    try: r.request("x","meta-1.0","t")
    except ValueError: pass
    else:
        raise AssertionError("gate not enforced")
