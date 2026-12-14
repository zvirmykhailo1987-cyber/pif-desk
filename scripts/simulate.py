# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""A month of use, simulated: a small cosmetics lab with two formulators and one safety assessor, 22 working days.

Every day the formulators enter new SYNTHETIC formulas (the seeded generator, a new seed per day: some with faults),
check them, run label analyses on competitors' labels and ask questions on the regulation; the assessor confirms the
doubtful ingredient names (choosing the code's first suggestion, as a hurried person would), reviews the drafted sections
(accepts most, edits some, rejects a few: fixed shares) and exports the dossiers. All in one SQLite file, as in
production; the audit chain is verified at the end. Writes docs/simulation.json; --check compares a re-run with it.

    python scripts/simulate.py          # writes docs/simulation.json
    python scripts/simulate.py --check  # must match docs/simulation.json (timings ignored)

Numbers are counts of what the code did and what people had to decide. No time saved is claimed: nobody's minutes were
measured.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from pifdesk import audit, export
from pifdesk.desk import Desk
from pifdesk.pipeline import Pipeline
from pifdesk.synth import generate as gen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "simulation.json"
DAYS = 22
QUESTIONS = [
    "Per quanto tempo va conservato il fascicolo informativo?",
    "Qual è la concentrazione massima di fenossietanolo?",
    "Chi firma la parte B della relazione sulla sicurezza?",
    "Il piritione di zinco è ammesso?",
    "Qual è il prezzo medio di uno shampoo?",
]


def month(seed: int = 7) -> dict[str, Any]:
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        desk = Desk(str(Path(tmp) / "lab.sqlite"))
        ws = desk.new_workspace("team", seed=False)
        pl = Pipeline(desk)
        c: Counter[str] = Counter()
        findings: Counter[str] = Counter()
        statuses: Counter[str] = Counter()
        decisions: Counter[str] = Counter()
        check_ms: list[float] = []
        run_ms: list[float] = []
        per_day: list[dict[str, Any]] = []
        for day in range(DAYS):
            date = f"2026-11-{(day % 28) + 1:02d}"
            products = gen.generate(seed * 1000 + day, rng.randint(3, 7), date=date)
            day_c: Counter[str] = Counter()
            for p in products:
                pid = desk.add_product(ws, p.name, p.kind, p.lines, p.label_it, p.inci_label,
                                       {"children_u3": p.children_u3, "spray": p.spray, "professional": p.professional})  # fmt: skip
                t0 = time.perf_counter()
                rep = desk.check_product(desk.product(ws, pid), date)  # type: ignore[arg-type]
                check_ms.append((time.perf_counter() - t0) * 1000)
                statuses[rep.status] += 1
                findings.update(f.cls for f in rep.findings)
                c["formulas_checked"] += 1
                day_c["formulas"] += 1
                if rep.status == "non_conforme" and rng.random() < 0.5:
                    c["sent_back_to_formulator"] += 1  # fixed first, drafted another day
                    continue
                t0 = time.perf_counter()
                rid = pl.start(ws, pid, date, actor="formulatore")
                run = pl.advance(ws, rid)
                while run["step"] == "resolve":
                    pend = run["state"]["pending"][0]
                    choice = pend["candidates"][0]["ingredient_id"] if pend["candidates"] else None
                    decisions["ingredient_confirmed" if choice else "ingredient_unidentified"] += 1
                    run = pl.decide_ingredient(ws, rid, pend["text"], choice, "valutatore")
                for s in run["state"]["sections"]:
                    r = rng.random()
                    decision = "accepted" if r < 0.75 else ("edited" if r < 0.95 else "rejected")
                    decisions[f"section_{decision}"] += 1
                    run = pl.review_section(ws, rid, s["id"], decision, "Testo rivisto dal valutatore." if decision == "edited" else "",
                                            "", "valutatore")  # fmt: skip
                run_ms.append((time.perf_counter() - t0) * 1000)
                kept = sum(1 for s in run["state"]["sections"] for x in s["sentences"] if x["kept"])
                dropped = sum(1 for s in run["state"]["sections"] for x in s["sentences"] if not x["kept"])
                c["sentences_kept"] += kept
                c["sentences_dropped"] += dropped
                export.to_docx(run)
                audit.append(desk.store, ws, "valutatore", "bozza.esportata", {"run": rid, "format": "docx"})
                c["dossiers_drafted"] += 1
                day_c["dossiers"] += 1
            for _ in range(rng.randint(0, 2)):
                p = rng.choice(products)
                desk.label(p.inci_label, p.kind, "", date)
                c["labels_analysed"] += 1
            for q in rng.sample(QUESTIONS, rng.randint(1, 2)):
                a = desk.answer(q)
                c["questions"] += 1
                c["questions_refused"] += int(a.refused)
            per_day.append({"day": day + 1, **dict(day_c)})
        chain = audit.verify(desk.store, ws)
        db_rows = {
            t: int(desk.store.one(f"SELECT count(*) FROM {t} WHERE ws = ?", (ws,))[0]) for t in ("product", "run", "audit")
        }  # type: ignore[index]  # nosec B608
        desk.store.db.close()
    return {
        "what": "SYNTHETIC month: generated formulas, a scripted assessor (first suggestion, fixed shares of accept/edit/reject). "
        "Counts of work done and decisions left to people; no time saved is claimed.",
        "days": DAYS,
        "counts": dict(c),
        "statuses": dict(statuses),
        "findings_by_class": dict(sorted(findings.items())),
        "human_decisions": dict(sorted(decisions.items())),
        "audit": {"ok": chain["ok"], "rows": chain["rows"]},
        "rows": db_rows,
        "per_day": per_day,
        "latency": {
            "check_median_ms": round(statistics.median(check_ms), 2),
            "run_median_ms": round(statistics.median(run_ms), 1) if run_ms else None,
        },
    }


def strip(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k != "latency"}
    return x


def main() -> None:
    res = month()
    if "--check" in sys.argv:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        if strip(old) != strip(res):
            sys.exit("simulation differs from docs/simulation.json")
        print("simulation matches docs/simulation.json")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "per_day"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
