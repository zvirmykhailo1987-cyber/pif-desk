# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The graph ingredient ↔ CAS/EC ↔ annex entry ↔ amending act ↔ SCCS opinion ↔ product, kept in plain SQLite tables and
walked by code. Node ids are typed strings: ``ing:114``, ``cas:69-72-7``, ``ec:200-712-3``, ``entry:III/98``,
``act:32021R0850``, ``op:SCCS/1601/18``, ``prod:7``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pifdesk.store import Store

MAX_NODES = 80


@dataclass
class Graph:
    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[dict[str, str]] = field(default_factory=list)

    def node(self, nid: str, kind: str, label: str, **extra: Any) -> None:
        self.nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label[:80], **extra})

    def edge(self, a: str, b: str, rel: str) -> None:
        e = {"from": a, "to": b, "rel": rel}
        if e not in self.edges:
            self.edges.append(e)

    def as_json(self) -> dict[str, Any]:
        return {"nodes": list(self.nodes.values()), "edges": self.edges}


def neighbors(store: Store, nid: str, ws: str | None = None) -> Graph:
    """The node and its direct neighbours (one step), bounded to MAX_NODES."""
    g = Graph()
    kind, _, key = nid.partition(":")
    if kind == "ing" and key.isdigit():
        add_ingredient(store, g, int(key), ws)
    elif kind in ("cas", "ec"):
        for r in store.q(
            "SELECT DISTINCT ingredient_id FROM ident WHERE kind = ? AND key = ? AND ingredient_id IS NOT NULL", (kind, key)
        ):
            add_ingredient(store, g, int(r["ingredient_id"]), ws, center=False)
        g.node(nid, kind, key)
    elif kind == "entry" and "/" in key:
        annex, ref = key.split("/", 1)
        e = store.entry(annex, ref)
        if e is not None:
            g.node(nid, "entry", f"All. {annex}/{ref} {e.name}", annex=annex)
            for h in store.entry_history(annex, ref):
                if h.act_celex:
                    g.node(f"act:{h.act_celex}", "act", h.act_title or h.act_celex, cmr=h.cmr)
                    g.edge(nid, f"act:{h.act_celex}", f"modificata da (versione dal {h.valid_from})")
            for r in store.q(
                "SELECT i.id, i.name FROM ingredient_entry ie JOIN ingredient i ON i.id = ie.ingredient_id WHERE ie.entry_id = ?",
                (e.entry_id,),
            ):
                g.node(f"ing:{r['id']}", "ingredient", r["name"])
                g.edge(f"ing:{r['id']}", nid, "voce")
    elif kind == "act":
        a = store.one("SELECT * FROM act WHERE celex = ?", (key,))
        if a is not None:
            g.node(nid, "act", a["title"] or key, cmr=bool(a["cmr"]))
            for r in store.q(
                "SELECT DISTINCT e.annex, e.ref FROM entry_version ev JOIN entry e ON e.id = ev.entry_id WHERE ev.act_celex = ?"
                " ORDER BY e.annex, e.ref LIMIT ?",
                (key, MAX_NODES),
            ):
                g.node(f"entry:{r['annex']}/{r['ref']}", "entry", f"All. {r['annex']}/{r['ref']}", annex=r["annex"])
                g.edge(f"entry:{r['annex']}/{r['ref']}", nid, "modificata da")
    elif kind == "op":
        o = store.one("SELECT * FROM opinion WHERE ref = ?", (key,))
        if o is not None:
            g.node(nid, "opinion", f"{key} — {o['substance']}")
            for r in store.q(
                "SELECT i.id, i.name FROM ingredient_opinion io JOIN ingredient i ON i.id = io.ingredient_id WHERE io.opinion = ?",
                (key,),
            ):
                g.node(f"ing:{r['id']}", "ingredient", r["name"])
                g.edge(f"ing:{r['id']}", nid, "parere SCCS")
    elif kind == "prod" and key.isdigit() and ws is not None:
        p = store.one("SELECT * FROM product WHERE id = ? AND ws = ?", (int(key), ws))
        if p is not None:
            g.node(nid, "product", p["name"])
            for name, iid in json.loads(p["formula"]).get("resolved", {}).items():
                if iid:
                    g.node(f"ing:{iid}", "ingredient", name)
                    g.edge(nid, f"ing:{iid}", "formula")
    if len(g.nodes) > MAX_NODES:
        keep = set(list(g.nodes)[:MAX_NODES])
        g.nodes = {k: v for k, v in g.nodes.items() if k in keep}
        g.edges = [e for e in g.edges if e["from"] in keep and e["to"] in keep]
    return g


def add_ingredient(store: Store, g: Graph, iid: int, ws: str | None, center: bool = True) -> None:
    ing = store.ingredient(iid)
    if ing is None:
        return
    nid = f"ing:{iid}"
    g.node(nid, "ingredient", ing["name"], origin=ing["origin"], center=center)
    for r in store.idents(iid):
        if r["kind"] in ("cas", "ec"):
            g.node(f"{r['kind']}:{r['value']}", r["kind"], r["value"])
            g.edge(nid, f"{r['kind']}:{r['value']}", r["kind"].upper())
    for r in store.q(
        "SELECT e.annex, e.ref, ev.act_celex, ev.valid_from, ev.valid_to, a.title, a.cmr FROM ingredient_entry ie"
        " JOIN entry e ON e.id = ie.entry_id JOIN entry_version ev ON ev.entry_id = e.id"
        " LEFT JOIN act a ON a.celex = ev.act_celex WHERE ie.ingredient_id = ? ORDER BY e.annex, e.ref, ev.valid_from",
        (iid,),
    ):
        en = f"entry:{r['annex']}/{r['ref']}"
        g.node(en, "entry", f"All. {r['annex']}/{r['ref']}", annex=r["annex"], current=r["valid_to"] is None)
        g.edge(nid, en, "voce")
        if r["act_celex"]:
            g.node(f"act:{r['act_celex']}", "act", r["title"] or r["act_celex"], cmr=bool(r["cmr"]))
            g.edge(en, f"act:{r['act_celex']}", f"modificata da (dal {r['valid_from']})")
    for o in store.opinions_of(iid):
        g.node(f"op:{o['ref']}", "opinion", f"{o['ref']} — {o['substance']}")
        g.edge(nid, f"op:{o['ref']}", "parere SCCS")
    if ws is not None:
        for p in store.q("SELECT id, name, formula FROM product WHERE ws = ?", (ws,)):
            if iid in json.loads(p["formula"]).get("resolved", {}).values():
                g.node(f"prod:{p['id']}", "product", p["name"])
                g.edge(f"prod:{p['id']}", nid, "formula")
