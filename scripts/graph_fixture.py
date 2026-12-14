# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Write tests/js/graphs.json: real graph neighbourhoods of the demo products and their server-side tree layout.

The Python tests (tests/test_graph_layout.py) and the JavaScript tests (tests/js/pif.test.mjs) both check that their layout
of each graph equals the expected one and that no two labels intersect.

    python scripts/graph_fixture.py
"""

from __future__ import annotations

import json
from pathlib import Path

from pifdesk import charts, graph
from pifdesk.desk import Desk

ROOT = Path(__file__).resolve().parents[1]


def demo_nodes(desk: Desk) -> list[str]:
    """Every node one step around the ingredients of the demo products, and the ingredients themselves."""
    ws = desk.new_workspace("demo")
    ids: set[str] = set()
    for p in desk.products(ws):
        for iid in p["formula"]["resolved"].values():
            if iid:
                g = graph.neighbors(desk.store, f"ing:{iid}", ws)
                ids |= {n["id"] for n in g.nodes.values()}
        ids.add(f"prod:{p['id']}")
    desk.drop_workspace(ws)
    return sorted(i for i in ids if not i.startswith("prod:"))


def main() -> None:
    desk = Desk()
    cases = []
    for nid in demo_nodes(desk):
        g = graph.neighbors(desk.store, nid).as_json()
        if g["nodes"]:
            cases.append({"center": nid, "graph": g, "layout": charts.tree(g, nid)})
    out = ROOT / "tests" / "js" / "graphs.json"
    out.write_text(json.dumps(cases, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(cases), "graphs written to", out.relative_to(ROOT))


if __name__ == "__main__":
    main()
