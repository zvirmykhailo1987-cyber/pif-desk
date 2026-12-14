# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Command line.

pif-desk check formula.txt --kind face_cream [--date 2026-11-01] [--label label.txt] [--inci "Aqua, ..."] [--json]
pif-desk label "Aqua, Glycerin, Salicylic Acid, Phenoxyethanol" --kind face_cream [--assume "Phenoxyethanol <= 1"]
pif-desk ingredient "Phenoxyethanl" [--cas 122-99-6]
pif-desk ask "Per quanto tempo va conservato il PIF?"
pif-desk law 2025-01-15
pif-desk draft formula.txt --kind shampoo --out bozza.html   # rules drafter; .docx works too
pif-desk load [--db pif.sqlite]                               # incremental load of data/eu into a database file
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from pifdesk import export, producttype
from pifdesk.checks import CLASS_IT
from pifdesk.desk import Desk
from pifdesk.pipeline import Pipeline


def read_arg(value: str) -> str:
    p = Path(value)
    if len(value) < 300 and p.is_file():
        return p.read_text(encoding="utf-8")
    return value


def out(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, indent=1, ensure_ascii=False, default=str) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pif-desk", description="Draft PIF assistant on open EU data (rules first; a person decides)."
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check a formula against Annexes II-VI")
    c.add_argument("formula")
    c.add_argument("--kind", required=True, choices=sorted(producttype.KINDS))
    c.add_argument("--date", default=date.today().isoformat())
    c.add_argument("--label", default="")
    c.add_argument("--inci", default="")
    c.add_argument("--children-u3", action="store_true")
    c.add_argument("--professional", action="store_true")
    c.add_argument("--spray", action="store_true")
    c.add_argument("--json", action="store_true")
    lb = sub.add_parser("label", help="feasible concentrations from an INCI list")
    lb.add_argument("text")
    lb.add_argument("--kind", default="face_cream", choices=sorted(producttype.KINDS))
    lb.add_argument("--assume", default="")
    lb.add_argument("--date", default=date.today().isoformat())
    ig = sub.add_parser("ingredient", help="identify an ingredient")
    ig.add_argument("name")
    ig.add_argument("--cas", default="")
    ask = sub.add_parser("ask", help="a question on the regulation, answered with a verified citation or refused")
    ask.add_argument("question")
    lw = sub.add_parser("law", help="the consolidated version in force on a date")
    lw.add_argument("date")
    dr = sub.add_parser("draft", help="write the draft dossier with the rules drafter")
    dr.add_argument("formula")
    dr.add_argument("--kind", required=True, choices=sorted(producttype.KINDS))
    dr.add_argument("--name", default="Prodotto")
    dr.add_argument("--date", default=date.today().isoformat())
    dr.add_argument("--label", default="")
    dr.add_argument("--inci", default="")
    dr.add_argument("--out", required=True, type=Path)
    ld = sub.add_parser("load", help="load data/eu into a SQLite file (incremental)")
    ld.add_argument("--db", default="pif.sqlite")
    a = ap.parse_args(argv)

    if a.cmd == "load":
        d = Desk(a.db)
        out({"db": a.db, "loads": [dict(r) for r in d.store.q("SELECT * FROM load_log")], **d.store.counts()})
        return 0
    d = Desk()
    if a.cmd == "check":
        rep = d.check_text(read_arg(a.formula), a.kind, {"children_u3": a.children_u3, "spray": a.spray, "professional": a.professional},
                           read_arg(a.label), read_arg(a.inci), a.date)  # fmt: skip
        if a.json:
            out(rep.as_json())
        else:
            sys.stdout.write(f"{rep.status} ({rep.law}, {rep.date})\n")
            for f in rep.findings:
                sys.stdout.write(f"  [{CLASS_IT[f.cls]}] {f.ingredient} {f.entry} {f.message}\n")
        return 1 if rep.status == "non_conforme" else 0
    if a.cmd == "label":
        out(d.label(read_arg(a.text), a.kind, a.assume.replace(";", "\n"), a.date))
        return 0
    if a.cmd == "ingredient":
        out(d.resolver.resolve(a.name, a.cas).as_json())
        return 0
    if a.cmd == "ask":
        out(d.answer(a.question).as_json())
        return 0
    if a.cmd == "law":
        out(d.law_version_at(a.date))
        return 0
    # draft
    from pifdesk.checks import parse_lines

    ws = d.new_workspace("cli", seed=False)
    lines = [
        {"text": x.text, "pct": "" if x.pct is None else str(x.pct), "function": x.function}
        for x in parse_lines(read_arg(a.formula))
    ]
    pid = d.add_product(
        ws,
        a.name,
        a.kind,
        lines,
        read_arg(a.label),
        read_arg(a.inci),
        {"children_u3": False, "spray": False, "professional": False},
    )
    pl = Pipeline(d)
    rid = pl.start(ws, pid, a.date, "regole", "cli")
    run = pl.advance(ws, rid)
    while run["step"] == "resolve":  # the command line cannot ask: doubtful names stay unidentified (never 'compliant')
        run = pl.decide_ingredient(ws, rid, run["state"]["pending"][0]["text"], None, "cli")
    data = export.to_docx(run) if a.out.suffix == ".docx" else export.to_html(run).encode("utf-8")
    a.out.write_bytes(data)
    sys.stdout.write(f"{a.out}: {len(data)} bytes, status {run['state']['report']['status']}, step {run['step']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
