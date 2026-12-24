import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import routes


def query(src, dst, legs=3, avoid=None):
    item = {"from": src, "to": dst, "max_legs": legs}
    if avoid is not None:
        item["avoid"] = avoid
    return item


class RoutesTest(unittest.TestCase):
    def test_downloads(self):
        for name, digest in [
            ("airports.csv", "903c7169e6d558eefb95295fe2947ec8503135fbb855ea5c737cf4a90ea603ad"),
            ("flights.csv", "f9f66bc27adebf459e39fbdb6d71402c4355584f27ea1062606219d771ea4bcf"),
        ]:
            self.assertEqual(hashlib.sha256(Path(name).read_bytes()).hexdigest(), digest)

    def test_traffic(self):
        self.assertEqual(routes.plan("airports.csv", "flights.csv", [
            query("SEA", "ABE"), query("ABE", "SEA"), query("SEA", "ABE", 1),
            query("SEA", "ABE", 2, ["ORD", "DTW"]), query("JNU", "BOS"),
        ]), [
            dict(path=["SEA", "ORD", "ABE"], cities=["Seattle", "Chicago", "Allentown"], bottleneck=1426),
            dict(path=["ABE", "ORD", "SEA"], cities=["Allentown", "Chicago", "Seattle"], bottleneck=1425),
            None,
            dict(path=["SEA", "ATL", "ABE"], cities=["Seattle", "Atlanta", "Allentown"], bottleneck=852),
            dict(path=["JNU", "SEA", "BOS"], cities=["Juneau", "Seattle", "Boston"], bottleneck=980),
        ])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "queries.json")
            src.write_text(json.dumps([query("SEA", "00M", 4), query("SEA", "BOS")]))
            raw = subprocess.check_output([sys.executable, "routes.py", str(src)], timeout=8)
            self.assertEqual(json.loads(raw), [
                None, dict(path=["SEA", "BOS"], cities=["Seattle", "Boston"], bottleneck=980)
            ])

    def synthetic(self, queries):
        with tempfile.TemporaryDirectory() as tmp:
            airports, flights = Path(tmp, "a.csv"), Path(tmp, "b.csv")
            airports.write_text("iata,name,city,state,country,latitude,longitude\n"
                                + "".join(f'{k},Name,"City, {k}",CA,USA,0,0\n' for k in "SBACT"))
            flights.write_text(
                "origin,destination,count\nS,B,9\nS,A,2\nS,A,5\nA,C,8\nB,C,8\n"
                "C,T,6\nS,A,-5\nS,T,0\nS,X,50\nX,T,50\nT,S,1\nT,C,80\nC,S,90\n")
            return routes.plan(str(airports), str(flights), queries)

    def test_tied_bottleneck_and_duplicates(self):
        def answer(path, count):
            return dict(path=list(path), bottleneck=count, cities=["City, " + k for k in path])
        self.assertEqual(self.synthetic([
            query("S", "T"), query("S", "C"), query("S", "A"), query("T", "S"),
            query("S", "T", avoid=["A"]), query("S", "T", 2)
        ]), [answer("SACT", 6), answer("SBC", 8), answer("SA", 7), answer("TS", 1),
             answer("SBCT", 6), None])

    def test_blocked_unknown_and_zero(self):
        self.assertEqual(self.synthetic([
            query("S", "S", 0), query("T", "S", 0), query("T", "T", 1, ["T"]),
            query("T", "S", avoid=["S"]), query("X", "X"), query("S", "X")
        ]), [dict(path=["S"], cities=["City, S"], bottleneck=0)] + [None] * 5)
