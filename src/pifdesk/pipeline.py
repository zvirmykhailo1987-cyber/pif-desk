# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The dossier run as an explicit state machine, checkpointed after every step in one SQLite row.

    intake → resolve ─(doubtful names: wait for a person)→ check → retrieve → draft → verify → review ─(assessor)→ done

Why not a graph framework: seven steps in a line, two places where a person decides, and one checkpoint row are easier to
read, test and recover as plain code (DESIGN.md). Each step reads the state, returns the new state, and the row is
committed before the next step starts; a process that dies in the middle of a step leaves the previous checkpoint, and
``advance`` started again (by any process) redoes only the unfinished step. Steps are deterministic, so redoing one gives
the same result.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pifdesk import audit, drafting
from pifdesk.checks import Line, expand
from pifdesk.llm import Gateway
from pifdesk.producttype import Product
from pifdesk.resolve import CERTAIN, DOUBTFUL
from pifdesk.store import now
from pifdesk.synth.world import RAW_MATERIALS
from pifdesk.textnorm import fold

if TYPE_CHECKING:
    from pifdesk.desk import Desk

STEPS = ("intake", "resolve", "check", "retrieve", "draft", "verify", "review", "done")
WAITING = {"resolve": "attende la conferma degli ingredienti", "review": "attende il valutatore"}


class StepError(RuntimeError):
    pass


@dataclass
class Pipeline:
    desk: Desk
    gateway: Gateway | None = None
    crash_before: str = ""  # tests only: raise before running this step, as a killed process would stop

    def run_row(self, ws: str, run_id: int) -> dict[str, Any]:
        r = self.desk.store.one("SELECT * FROM run WHERE id = ? AND ws = ?", (run_id, ws))
        if r is None:
            raise KeyError(run_id)
        return {**dict(r), "state": json.loads(r["state"])}

    def start(self, ws: str, product_id: int, date: str, drafter: str = "regole", actor: str = "persona") -> int:
        p = self.desk.product(ws, product_id)
        if p is None:
            raise KeyError(product_id)
        state = {"product": p, "date": date, "drafter": drafter, "decisions": {}, "reviews": {}, "log": []}
        with self.desk.store.tx() as db:
            cur = db.execute(
                "INSERT INTO run(ws, product_id, at_date, step, status, state, updated) VALUES (?,?,?,?,?,?,?)",
                (ws, product_id, date, "intake", "running", json.dumps(state, ensure_ascii=False), now()),
            )
            run_id = int(cur.lastrowid or 0)
        audit.append(
            self.desk.store, ws, actor, "bozza.avviata", {"run": run_id, "product": product_id, "date": date, "drafter": drafter}
        )
        return run_id

    def save(self, ws: str, run_id: int, step: str, status: str, state: dict[str, Any]) -> None:
        with self.desk.store.tx() as db:
            db.execute(
                "UPDATE run SET step = ?, status = ?, state = ?, updated = ? WHERE id = ? AND ws = ?",
                (step, status, json.dumps(state, ensure_ascii=False, default=str), now(), run_id, ws),
            )

    def advance(self, ws: str, run_id: int) -> dict[str, Any]:
        """Run steps until the run waits for a person or is done."""
        row = self.run_row(ws, run_id)
        step, state = row["step"], row["state"]
        steps: dict[str, Callable[[dict[str, Any]], tuple[str, str]]] = {
            "intake": self.intake,
            "resolve": self.resolve,
            "check": self.check,
            "retrieve": self.retrieve,
            "draft": self.draft,
            "verify": self.verify_step,
            "review": self.review,
        }
        for _ in range(len(STEPS) + 2):
            if step == "done":
                break
            if self.crash_before == step:
                raise StepError(f"simulated crash before {step}")
            nxt, status = steps[step](state)
            state["log"].append({"step": step, "at": now(), "next": nxt})
            self.save(ws, run_id, nxt, status, state)
            if status == "waiting":
                return self.run_row(ws, run_id)
            step = nxt
        return self.run_row(ws, run_id)

    # ── steps ─────────────────────────────────────────────────────────────────────────────────────────────────────

    def lines(self, state: dict[str, Any]) -> list[Line]:
        return [
            Line(x["text"], Decimal(x["pct"]) if x.get("pct") not in (None, "") else None, x.get("function", ""), x.get("cas", ""),
                 x.get("material", ""))
            for x in state["product"]["formula"]["lines"]
        ]  # fmt: skip

    def intake(self, state: dict[str, Any]) -> tuple[str, str]:
        if not state["product"]["formula"]["lines"]:
            raise StepError("formula vuota")
        return "resolve", "running"

    def resolve(self, state: dict[str, Any]) -> tuple[str, str]:
        contributions, _ = expand(self.lines(state), RAW_MATERIALS)
        pending = []
        for c in contributions:
            res = self.desk.resolver.resolve(c.text, c.cas)
            if res.status == DOUBTFUL and fold(c.text) not in state["decisions"]:
                pending.append(res.as_json())
        uniq = {p["text"]: p for p in pending}
        state["pending"] = list(uniq.values())
        if state["pending"]:
            return "resolve", "waiting"
        return "check", "running"

    def check(self, state: dict[str, Any]) -> tuple[str, str]:
        p = state["product"]
        confirmed = {k: v for k, v in state["decisions"].items() if v}
        report = self.desk.checker.check(
            Product(p["kind"], **p["flags"]), self.lines(state), materials=RAW_MATERIALS, label_it=p["label_it"],
            inci_label=p["inci_label"], date=state["date"], confirmed=confirmed,
        )  # fmt: skip
        state["report"] = report.as_json()
        state["_report_obj"] = None
        return "retrieve", "running"

    def report_obj(self, state: dict[str, Any]) -> Any:
        p = state["product"]
        confirmed = {k: v for k, v in state["decisions"].items() if v}
        return self.desk.checker.check(
            Product(p["kind"], **p["flags"]), self.lines(state), materials=RAW_MATERIALS, label_it=p["label_it"],
            inci_label=p["inci_label"], date=state["date"], confirmed=confirmed,
        )  # fmt: skip

    def retrieve(self, state: dict[str, Any]) -> tuple[str, str]:
        d = drafting.build_dossier(self.desk.index, state["product"], self.report_obj(state))
        state["sources"] = d.sources
        state["titles"] = d.titles
        return "draft", "running"

    def dossier(self, state: dict[str, Any]) -> drafting.Dossier:
        d = drafting.Dossier(state["product"], self.report_obj(state))
        d.sources, d.titles = dict(state["sources"]), dict(state["titles"])
        return d

    def draft(self, state: dict[str, Any]) -> tuple[str, str]:
        d = self.dossier(state)
        if state["drafter"] == "modello" and self.gateway is not None:
            sections, usage = drafting.model_draft(self.gateway, d, f"{state['product']['code']}:{state['date']}")
            state["usage"] = usage
        else:
            sections = drafting.rules_draft(d)
        state["sections"] = [s.as_json() for s in sections]
        return "verify", "running"

    def verify_step(self, state: dict[str, Any]) -> tuple[str, str]:
        d = self.dossier(state)
        sections = [
            drafting.Section(
                s["id"], s["title"],
                [drafting.Sentence(x["text"], [drafting.Citation(**c) for c in x["citations"]]) for x in s["sentences"]],
                s["silent"], s["drafter"],
            )
            for s in state["sections"]
        ]  # fmt: skip
        drafting.verify(sections, d)
        state["sections"] = [s.as_json() for s in sections]
        state["checklist"] = drafting.checklist(d, sections)
        return "review", "running"

    def review(self, state: dict[str, Any]) -> tuple[str, str]:
        if all(s["id"] in state["reviews"] for s in state["sections"]):
            return "done", "done"
        return "review", "waiting"

    # ── decisions of people ───────────────────────────────────────────────────────────────────────────────────────

    def decide_ingredient(self, ws: str, run_id: int, text: str, ingredient_id: int | None, actor: str) -> dict[str, Any]:
        row = self.run_row(ws, run_id)
        if row["step"] != "resolve":
            raise StepError("questa bozza non attende conferme di ingredienti")
        state = row["state"]
        if text not in {p["text"] for p in state.get("pending", [])}:
            raise StepError("ingrediente non in attesa")
        if ingredient_id is not None and self.desk.store.ingredient(ingredient_id) is None:
            raise StepError("ingrediente sconosciuto")
        state["decisions"][fold(text)] = ingredient_id
        self.save(ws, run_id, "resolve", "running", state)
        audit.append(self.desk.store, ws, actor, "ingrediente.confermato" if ingredient_id else "ingrediente.non_identificato",
                     {"run": run_id, "text": text, "ingredient_id": ingredient_id})  # fmt: skip
        return self.advance(ws, run_id)

    def review_section(self, ws: str, run_id: int, sid: str, status: str, text: str, note: str, actor: str) -> dict[str, Any]:
        row = self.run_row(ws, run_id)
        if row["step"] not in ("review", "done"):
            raise StepError("la bozza non è ancora pronta per la revisione")
        state = row["state"]
        if sid not in {s["id"] for s in state["sections"]}:
            raise StepError("sezione sconosciuta")
        if status not in ("accepted", "edited", "rejected"):
            raise StepError("decisione non valida")
        if status == "edited" and not text.strip():
            raise StepError("il testo modificato è vuoto")
        state["reviews"][sid] = {"status": status, "text": text[:8000], "note": note[:500], "by": actor, "at": now()}
        self.save(ws, run_id, "review", "running", state)
        audit.append(self.desk.store, ws, actor, f"sezione.{status}", {"run": run_id, "section": sid, "note": note[:500],
                     "text_sha": __import__("hashlib").sha256(text.encode()).hexdigest()[:16] if text else ""})  # fmt: skip
        return self.advance(ws, run_id)

    def resume_all(self) -> int:
        """Advance every run left 'running' (after a crash). Returns how many were resumed."""
        n = 0
        for r in self.desk.store.q("SELECT id, ws FROM run WHERE status = 'running'"):
            self.advance(r["ws"], r["id"])
            n += 1
        return n


def step_label(step: str) -> str:
    return {
        "intake": "Acquisizione", "resolve": "Identificazione ingredienti", "check": "Controlli sugli allegati",
        "retrieve": "Ricerca delle fonti", "draft": "Stesura", "verify": "Verifica delle citazioni",
        "review": "Revisione del valutatore", "done": "Conclusa",
    }.get(step, step)  # fmt: skip


__all__ = ["CERTAIN", "STEPS", "WAITING", "Pipeline", "StepError", "step_label"]
