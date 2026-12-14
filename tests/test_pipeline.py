# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The run as a state machine: waits for people, survives a crash between steps, and logs every decision in a chain."""

from __future__ import annotations

import sqlite3
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from pifdesk import audit, export
from pifdesk.desk import Desk
from pifdesk.pipeline import Pipeline, StepError, step_label

FORMULA = [
    {"text": "Aqua", "pct": "97.7", "function": "solvente"},
    {"text": "Salicylic Acid", "pct": "1.5", "function": "antiforfora"},
    {"text": "Chlorphenesn", "pct": "0.2", "function": "conservante"},
    {"text": "RM-101", "pct": "0.6", "function": ""},
]
FLAGS = {"children_u3": True, "spray": False, "professional": False}  # children: the salicylic-acid warning applies


def make(desk: Desk, ws: str) -> int:
    return desk.add_product(
        ws, "Shampoo <b>Prova</b>", "shampoo", FORMULA, "Shampoo\nIngredienti: Aqua", "Aqua, Salicylic Acid", FLAGS
    )


def test_full_run_with_both_human_steps(desk: Desk, ws: str) -> None:
    pl = Pipeline(desk)
    rid = pl.start(ws, make(desk, ws), "2026-11-01")
    run = pl.advance(ws, rid)
    assert run["step"] == "resolve" and run["status"] == "waiting"
    pending = run["state"]["pending"]
    assert [p["text"] for p in pending] == ["Chlorphenesn"] and pending[0]["candidates"][0]["name"] == "Chlorphenesin"
    with pytest.raises(StepError):
        pl.review_section(ws, rid, "A1", "accepted", "", "", "x")
    with pytest.raises(StepError, match="non in attesa"):
        pl.decide_ingredient(ws, rid, "Aqua", None, "x")
    with pytest.raises(StepError, match="sconosciuto"):
        pl.decide_ingredient(ws, rid, "Chlorphenesn", 10**9, "x")
    run = pl.decide_ingredient(ws, rid, "Chlorphenesn", pending[0]["candidates"][0]["ingredient_id"], "valutatore")
    assert run["step"] == "review" and run["status"] == "waiting"
    rep = run["state"]["report"]
    assert {f["cls"] for f in rep["findings"]} >= {"missing_warning"}
    with pytest.raises(StepError, match="non attende"):
        pl.decide_ingredient(ws, rid, "Chlorphenesn", None, "x")
    with pytest.raises(StepError, match="sconosciuta"):
        pl.review_section(ws, rid, "Z9", "accepted", "", "", "x")
    with pytest.raises(StepError, match="non valida"):
        pl.review_section(ws, rid, "A1", "approved", "", "", "x")
    with pytest.raises(StepError, match="vuoto"):
        pl.review_section(ws, rid, "A1", "edited", "  ", "", "x")
    for i, s in enumerate(run["state"]["sections"]):
        decision = ("accepted", "edited", "rejected")[i % 3]
        run = pl.review_section(
            ws, rid, s["id"], decision, "Testo del valutatore." if decision == "edited" else "", "nota", "valutatore"
        )
    assert run["step"] == "done" and run["status"] == "done"
    html = export.to_html(run)
    assert html.count("BOZZA — non è una valutazione della sicurezza") == 2 and "&lt;b&gt;Prova&lt;/b&gt;" in html
    assert "Sezione respinta" in html and "Testo del valutatore." in html
    docx = export.to_docx(run)
    assert docx == export.to_docx(run)  # deterministic bytes
    with zipfile.ZipFile(BytesIO(docx)) as z:
        assert "BOZZA" in z.read("word/header1.xml").decode() and "&lt;b&gt;Prova" in z.read("word/document.xml").decode()
    chain = audit.verify(desk.store, ws)
    assert chain["ok"] and chain["rows"] >= 14
    actions = [e["action"] for e in audit.entries(desk.store, ws)]
    assert "ingrediente.confermato" in actions and "sezione.rejected" in actions and actions[-1] == "spazio.creato"
    assert step_label("review") == "Revisione del valutatore" and step_label("zzz") == "zzz"


def test_unidentifiable_name_stays_unknown(desk: Desk, ws: str) -> None:
    pl = Pipeline(desk)
    rid = pl.start(ws, make(desk, ws), "2026-11-01")
    pl.advance(ws, rid)
    run = pl.decide_ingredient(ws, rid, "Chlorphenesn", None, "valutatore")
    assert any(f["cls"] == "unknown" and "Chlorphenesn" in f["ingredient"] for f in run["state"]["report"]["findings"])
    assert run["state"]["report"]["status"] != "nessun_problema_rilevato"


def test_crash_between_steps_and_recovery_from_the_database_file(tmp_path: Path) -> None:
    db = str(tmp_path / "pif.sqlite")
    d1 = Desk(db)
    ws = d1.new_workspace("team", seed=False)
    pid = d1.add_product(
        ws,
        "Crema",
        "face_cream",
        [{"text": "Aqua", "pct": "99", "function": ""}, {"text": "Glycerin", "pct": "1", "function": ""}],
        "",
        "",
        FLAGS,
    )
    crashing = Pipeline(d1, crash_before="draft")
    rid = crashing.start(ws, pid, "2026-11-01")
    with pytest.raises(StepError, match="simulated crash"):
        crashing.advance(ws, rid)
    row = crashing.run_row(ws, rid)
    assert row["step"] == "draft" and row["status"] == "running" and "sources" in row["state"]  # last checkpoint kept
    d1.store.db.close()  # the process dies
    d2 = Desk(db)  # a new process on the same file: the reference data is not loaded twice
    assert d2.store.counts()["versions"] == 2 and len(d2.store.q("SELECT * FROM load_log")) == 2
    resumed = Pipeline(d2).resume_all()
    assert resumed == 1
    row = Pipeline(d2).run_row(ws, rid)
    assert row["step"] == "review" and len(row["state"]["sections"]) == 10
    steps = [x["step"] for x in row["state"]["log"]]
    assert steps.count("draft") == 1 and steps.count("check") == 1  # nothing redone twice that had finished
    assert audit.verify(d2.store, ws)["ok"]
    with pytest.raises(KeyError):
        Pipeline(d2).run_row(ws, 10**6)
    with pytest.raises(KeyError):
        Pipeline(d2).start(ws, 10**6, "2026-11-01")


def test_audit_log_is_append_only_and_tampering_is_detected(desk: Desk, ws: str) -> None:
    audit.append(desk.store, ws, "a", "x", {"k": 1})
    audit.append(desk.store, ws, "b", "y", {"k": 2})
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        desk.store.db.execute("UPDATE audit SET actor = 'mallory' WHERE ws = ?", (ws,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        desk.store.db.execute("DELETE FROM audit WHERE ws = ?", (ws,))
    copy = sqlite3.connect(":memory:")
    desk.store.db.backup(copy)
    copy.execute("DROP TRIGGER audit_no_update")
    copy.execute("UPDATE audit SET payload = '{\"k\": 9}' WHERE ws = ? AND action = 'x'", (ws,))
    copy.row_factory = sqlite3.Row
    from pifdesk.store import Store

    tampered = Store.__new__(Store)
    tampered.db, tampered.lock = copy, desk.store.lock
    res = audit.verify(tampered, ws)
    assert not res["ok"] and res["broken_at"] is not None


def test_empty_formula_is_refused(desk: Desk, ws: str) -> None:
    pid = desk.add_product(ws, "Vuoto", "shampoo", [], "", "", FLAGS)
    pl = Pipeline(desk)
    rid = pl.start(ws, pid, "2026-11-01")
    with pytest.raises(StepError, match="vuota"):
        pl.advance(ws, rid)
    with pytest.raises(ValueError):
        desk.add_product(ws, "X", "unicorn_cream", [], "", "", FLAGS)


def test_workspaces_expire_and_are_isolated(desk: Desk) -> None:
    from datetime import timedelta

    a, b = desk.new_workspace("demo"), desk.new_workspace("demo")
    assert len(desk.products(a)) == 10 and {p["id"] for p in desk.products(a)}.isdisjoint({p["id"] for p in desk.products(b)})
    pid = desk.products(a)[0]["id"]
    assert desk.product(b, pid) is None
    assert desk.expire(timedelta(seconds=-1)) >= 2
    assert not desk.touch(a) and desk.products(a) == []
    desk.ensure_workspace("team-x")
    desk.ensure_workspace("team-x")
    assert desk.touch("team-x")


def test_the_chain_checks_each_link_and_the_run_waits_for_every_section(desk: Desk, ws: str) -> None:
    from pifdesk.store import Store

    audit.append(desk.store, ws, "a", "x", {"k": 1})
    audit.append(desk.store, ws, "b", "y", {"k": 2})
    copy = sqlite3.connect(":memory:")
    desk.store.db.backup(copy)
    copy.execute("DROP TRIGGER audit_no_update")
    copy.execute("UPDATE audit SET prev = ? WHERE ws = ? AND action = 'y'", ("f" * 64, ws))
    copy.row_factory = sqlite3.Row
    tampered = Store.__new__(Store)
    tampered.db, tampered.lock = copy, desk.store.lock
    assert not audit.verify(tampered, ws)["ok"]

    pid = desk.add_product(ws, "Crema", "face_cream", [{"text": "Aqua", "pct": "100", "function": ""}], "", "", FLAGS)
    pl = Pipeline(desk)
    rid = pl.start(ws, pid, "2026-11-01")
    run = pl.advance(ws, rid)
    run = pl.review_section(ws, rid, "A1", "accepted", "", "", "valutatore")
    assert run["step"] == "review" and run["status"] == "waiting"
