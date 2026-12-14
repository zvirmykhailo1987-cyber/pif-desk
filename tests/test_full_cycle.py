# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""One product through every surface: the console over HTTP (create, check, draft, confirm, review, export, log), the
JSON API, the MCP tools and the command line must tell the same story."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pifdesk import cli, mcp_server, web
from pifdesk.desk import Desk

# a shampoo for children under 3: the salicylic-acid warning applies (its footnote E0029 limits it to such products)
FORMULA = "Aqua; 97,4; solvente\nSalicylic Acid; 1,5; antiforfora\nClorphenesin; 0,2; conservante\nRM-101; 0,9\n"
LABEL = "Shampoo Ciclo\nIngredienti: Aqua, Salicylic Acid, Phenoxyethanol"


def test_full_cycle_over_http(desk: Desk) -> None:
    c = TestClient(web.create_app(desk), base_url="https://testserver")
    home = c.get("/")
    assert home.status_code == 200 and "Scrivania PIF" in home.text
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/prodotti/nuovo").text).group(1)  # type: ignore[union-attr]
    live = c.post(
        "/api/check",
        json={"formula": FORMULA, "kind": "shampoo", "label": LABEL, "date": "2026-11-01", "children_u3": True},
        headers={"x-csrf-token": tok},
    ).json()
    r = c.post("/prodotti/nuovo", data={"csrf": tok, "name": "Shampoo Ciclo", "kind": "shampoo", "children_u3": "1", "formula": FORMULA, "label_it": LABEL,
                                        "inci_label": "Aqua, Salicylic Acid, Phenoxyethanol"}, follow_redirects=False)  # fmt: skip
    pid = int(r.headers["location"].rsplit("/", 1)[-1])
    page = c.get(f"/prodotti/{pid}?data=2026-11-01").text
    assert "Avvertenza o etichetta" in page and "Non determinabile" in page  # the missing warning and the doubtful name
    assert live["status"] == "non_conforme" and {f["cls"] for f in live["findings"]} >= {"missing_warning", "unknown"}

    run = c.post(f"/prodotti/{pid}/bozza", data={"csrf": tok, "data": "2026-11-01"}, follow_redirects=False).headers["location"]
    pending = c.get(run).text
    assert "Ingredienti da confermare" in pending and "Clorphenesin" in pending
    choice = re.search(r'<option value="(\d+)">Chlorphenesin', pending).group(1)  # type: ignore[union-attr]
    c.post(f"{run}/ingrediente", data={"csrf": tok, "text": "Clorphenesin", "choice": choice})
    drafted = c.get(run).text
    assert "Relazione sulla sicurezza" in drafted and "A10. Informazioni sul prodotto cosmetico" in drafted
    assert "Scartata dal verificatore" not in drafted  # the rules drafter's sentences all pass the verifier
    for sid in [f"A{i}" for i in range(1, 11)]:
        assert (
            c.post(f"{run}/sezione/{sid}", data={"csrf": tok, "decision": "accepted"}, follow_redirects=False).status_code == 303
        )
    done = c.get(run).text
    assert '<li class="now">Conclusa</li>' in done

    html = c.get(f"{run}/bozza.html")
    assert (
        html.headers["content-disposition"].startswith("attachment")
        and "BOZZA — non è una valutazione della sicurezza" in html.text
    )
    docx = c.get(f"{run}/bozza.docx")
    with zipfile.ZipFile(io.BytesIO(docx.content)) as z:
        doc = z.read("word/document.xml").decode()
        assert "Shampoo Ciclo" in doc and "BOZZA" in z.read("word/header1.xml").decode()
    log = c.get("/registro").text
    assert "Catena integra" in log and "sezione.accepted" in log and "bozza.esportata" in log and "ingrediente.confermato" in log

    # the same product seen through the MCP tools and the command line
    over = mcp_server.check_formula(
        FORMULA.replace("Clorphenesin", "Chlorphenesin"), "shampoo", "2026-11-01", label_it=LABEL, children_under_3=True
    )
    # III/98 excludes products for children under 3 and its warning applies; chlorphenesin 0,2 % is under its 0,3 % limit
    assert {f["cls"] for f in over["findings"] if f["cls"] != "info"} == {"missing_warning", "condition"}
    assert any(f["entry"] == "III/98" for f in over["findings"])


def test_mcp_tools(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "_desk", desk)
    look = mcp_server.lookup_ingredient("TPO")
    assert look["status"] == "certain" and any(e["entry"] == "II/1731" and e["cmr"] for e in look["entries"])
    assert mcp_server.lookup_ingredient("Nothing at all")["status"] == "none"
    assert "error" in mcp_server.check_formula("Aqua; 100", "unicorn")
    assert mcp_server.check_formula("Aqua; 100", "shampoo", "not-a-date")["status"] == "nessun_problema_rilevato"
    lim = mcp_server.explain_limit("v", "29")
    assert lim["entry"] == "V/29" and lim["data"]["conditions"][0]["max_text"] == "1,0 %"
    assert mcp_server.explain_limit("III", "311", "2025-01-15")["valid_to"] == "2026-05-18"
    assert "error" in mcp_server.explain_limit("III", "311")
    hits = mcp_server.search_regulation("per quanto tempo va conservato il fascicolo informativo", k=3, mode="weird")
    assert hits[0]["id"].endswith("art11.1")
    assert mcp_server.graph_neighbors("entry:II/1731")["nodes"] and "error" in mcp_server.graph_neighbors("x:y")
    assert mcp_server.law_version_at("2025-03-01")["in_force"]["celex"] == "02009R1223-20240424"
    assert mcp_server._date("2026-02-30") != "2026-02-30"


def test_mcp_server_lists_its_read_only_tools() -> None:
    import asyncio

    tools = asyncio.run(mcp_server.server.list_tools())
    names = sorted(t.name for t in tools)
    assert names == [
        "check_formula",
        "explain_limit",
        "graph_neighbors",
        "law_version_at",
        "lookup_ingredient",
        "search_regulation",
    ]
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, desk: Desk) -> None:
    monkeypatch.setattr(cli, "Desk", lambda db=":memory:": desk if db == ":memory:" else Desk(db))
    f = tmp_path / "formula.txt"
    f.write_text("Aqua; 98,8\nPhenoxyethanol; 1,2; conservante\n", encoding="utf-8")
    assert cli.main(["check", str(f), "--kind", "face_cream", "--date", "2026-11-01"]) == 1
    assert "Oltre il limite" in capsys.readouterr().out
    assert cli.main(["check", "Aqua; 100", "--kind", "face_cream", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "nessun_problema_rilevato"
    cli.main(["label", "Aqua, Glycerin, Phenoxyethanol", "--kind", "face_cream", "--assume", "Phenoxyethanol <= 1"])
    assert json.loads(capsys.readouterr().out)["rows"][2]["max_pct"] == "1.0000"
    cli.main(["ingredient", "Phenoxyethanl"])
    assert json.loads(capsys.readouterr().out)["status"] == "doubtful"
    cli.main(["ask", "Per quanto tempo va conservato il fascicolo informativo?"])
    assert "art11.1" in capsys.readouterr().out
    cli.main(["law", "2025-01-15"])
    assert "02009R1223-20240424" in capsys.readouterr().out
    out = tmp_path / "bozza.docx"
    assert cli.main(["draft", "Aqua; 99,8\nChlorphenesn; 0,2; conservante", "--kind", "shampoo", "--out", str(out)]) == 0
    assert zipfile.is_zipfile(out) and "status da_verificare" in capsys.readouterr().out
    cli.main(["draft", "Aqua; 100", "--kind", "shampoo", "--out", str(tmp_path / "b.html")])
    assert "BOZZA" in (tmp_path / "b.html").read_text(encoding="utf-8")
    capsys.readouterr()
    cli.main(["load", "--db", str(tmp_path / "x.sqlite")])
    assert json.loads(capsys.readouterr().out)["versions"] == 2
