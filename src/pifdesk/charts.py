# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Geometry of the charts drawn as SVG on the server (the templates draw them; the CSP allows no inline style)."""

from __future__ import annotations

import math
import re
from typing import Any


def nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    exp = float(10 ** math.floor(math.log10(v)))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp  # pragma: no cover - the loop always returns


def hbars(rows: list[tuple[str, float, str]], unit: str = "", width: int = 560, label_w: int = 170) -> dict[str, Any]:
    """Horizontal bars with a scale: rows = (label, value, css class)."""
    vmax = nice_max(max((r[1] for r in rows), default=0))
    bw = width - label_w - 56
    rh = 30
    h = 28 + len(rows) * rh
    ticks = [{"x": round(label_w + bw * t / 4, 1), "v": fmt(vmax * t / 4)} for t in range(5)]
    bars = []
    for i, (label, value, cls) in enumerate(rows):
        w = bw * value / vmax if vmax else 0
        bars.append({"y": 6 + i * rh, "w": round(w, 1), "label": label[:30], "value": fmt(value), "cls": cls})
    return {"w": width, "h": h, "x0": label_w, "bars": bars, "ticks": ticks, "base": h - 20, "unit": unit}


def intervals(rows: list[dict[str, Any]], width: int = 720, label_w: int = 190, cap: float | None = None) -> dict[str, Any]:
    """Feasible concentration ranges on a log-free linear % axis, with each ingredient's limit as a tick."""
    top = cap or nice_max(max((float(r["max_value"]) for r in rows), default=1))
    bw = width - label_w - 70
    rh = 26
    h = 34 + len(rows) * rh

    def x(v: float) -> float:
        return round(label_w + bw * min(v, top) / top, 1)

    out = []
    for i, r in enumerate(rows):
        lo, hi = float(r["min_value"]), float(r["max_value"])
        lim = r.get("limit_value")
        out.append(
            {
                "y": 8 + i * rh,
                "x1": x(lo),
                "x2": max(x(hi), x(lo) + 2),
                "label": f"{r['position']}. {r['name']}"[:30],
                "text": f"{fmt(lo)}–{fmt(hi)} %",
                "lim": x(float(lim)) if lim is not None else None,
                "cls": {"vietato": "stop", "supera certamente": "stop", "potrebbe superare": "warn"}.get(
                    r.get("flag", ""), "base"
                ),
            }
        )
    ticks = [{"x": x(top * t / 5), "v": fmt(top * t / 5)} for t in range(6)]
    return {"w": width, "h": h, "x0": label_w, "rows": out, "ticks": ticks, "base": h - 22, "top": fmt(top)}


# The graph is drawn as an indented tree: one row per node, so no two labels can share a line, and every label is cut to
# the width left on its row (full text in <title> and in the side panel). The same algorithm is in static/pif.js.
TREE_W, TREE_ROW, TREE_TOP, TREE_X0, TREE_INDENT, TREE_FONT = 400, 26, 20, 14, 22, 13
CHAR_W = 0.6 * TREE_FONT  # a conservative average advance of IBM Plex Sans
KIND_ORDER = {"ingredient": 0, "entry": 1, "act": 2, "opinion": 3, "cas": 4, "ec": 4, "product": 5}


def short_label(node: dict[str, Any]) -> str:
    """An amending act by its number ('Reg. (UE) 2021/850'); anything else by its own label."""
    label = str(node.get("label", ""))
    if node.get("kind") == "act":
        m = re.search(r"\b(\d{4}/\d{1,4})\b", label) or re.search(r"\bNo (\d{1,4}/\d{4})\b", label)
        if m:
            return f"Reg. (UE) {m.group(1)}"
    return label


def tree(graph: dict[str, Any], center: str, width: int = TREE_W) -> dict[str, Any]:
    nodes = {n["id"]: n for n in graph["nodes"]}
    adj: dict[str, set[str]] = {k: set() for k in nodes}
    for e in graph["edges"]:
        if e["from"] in adj and e["to"] in adj:
            adj[e["from"]].add(e["to"])
            adj[e["to"]].add(e["from"])
    rows: list[tuple[str, int, str | None]] = []
    seen = {center} if center in nodes else set()

    def key(nid: str) -> tuple[int, str, str]:
        n = nodes[nid]
        return (KIND_ORDER.get(str(n.get("kind")), 9), short_label(n).lower(), nid)

    def visit(nid: str, depth: int) -> None:
        kids = sorted((k for k in adj[nid] if k not in seen), key=key) if depth < 3 else []
        seen.update(kids)
        for k in kids:
            rows.append((k, depth + 1, nid))
            visit(k, depth + 1)

    if center in nodes:
        rows.append((center, 0, None))
        visit(center, 0)
    for nid in sorted((k for k in nodes if k not in seen), key=key):  # not reachable from the centre: listed flat
        rows.append((nid, 1, None))
    pos: dict[str, tuple[float, float]] = {}
    out_nodes = []
    for i, (nid, depth, _parent) in enumerate(rows):
        x, y = TREE_X0 + depth * TREE_INDENT, TREE_TOP + i * TREE_ROW
        pos[nid] = (x, y)
        lx = x + 12
        room = max(4, int((width - 4 - lx) / CHAR_W))
        full = short_label(nodes[nid])
        text = full if len(full) <= room else full[: room - 1].rstrip() + "…"
        out_nodes.append({**nodes[nid], "x": x, "y": y, "lx": lx, "text": text, "full": str(nodes[nid].get("label", "")),
                          "center": nid == center})  # fmt: skip
    lines = []
    for nid, _depth, parent in rows:
        if parent is None:
            continue
        (px, py), (cx, cy) = pos[parent], pos[nid]
        rel = next((e["rel"] for e in graph["edges"] if {e["from"], e["to"]} == {nid, parent}), "")
        lines.append({"d": f"M{px},{py} V{cy} H{cx}", "rel": rel})
    return {"w": width, "h": TREE_TOP + len(rows) * TREE_ROW, "nodes": out_nodes, "lines": lines, "font": TREE_FONT}


def label_boxes(layout: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    """(left, top, right, bottom) of every label, as drawn: baseline at y + 4."""
    f = layout["font"]
    return [(n["lx"], n["y"] + 4 - 0.8 * f, n["lx"] + len(n["text"]) * CHAR_W, n["y"] + 4 + 0.25 * f) for n in layout["nodes"]]


def fmt(v: float) -> str:
    if v == int(v):
        return f"{int(v)}"
    return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")
