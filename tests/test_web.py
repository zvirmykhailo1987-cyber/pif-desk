# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The console under hostile or odd input: headers, CSP and the one script, escaping, CSRF, limits, isolation."""

from __future__ import annotations

import base64
import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from pifdesk import web
from pifdesk.desk import Desk


def client(desk: Desk) -> TestClient:
    return TestClient(web.create_app(desk), base_url="https://testserver")


def token(c: TestClient, path: str = "/etichetta") -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', c.get(path).text)
    assert m
    return m.group(1)


def test_headers_csp_and_the_hashed_module(desk: Desk) -> None:
    c = client(desk)
    for path in ("/", "/prodotti", "/nope", "/api/search?q=x", "/static/app.css"):
        r = c.get(path)
        csp = r.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in csp and "default-src 'none'" in csp and r.headers["x-frame-options"] == "DENY"
        if not path.startswith("/static"):
            assert r.headers["cache-control"] == "no-store"
    plain = c.get("/prodotti")
    assert "script-src 'none'" in plain.headers["content-security-policy"] and "<script" not in plain.text
    for path in ("/prodotti/nuovo", "/grafo"):
        r = c.get(path)
        nonce = re.search(r"'nonce-([^']+)'", r.headers["content-security-policy"]).group(1)  # type: ignore[union-attr]
        tag = re.search(r'<script type="module" src="/static/pif.js[^"]*" nonce="([^"]+)" integrity="([^"]+)"', r.text)
        assert tag and tag.group(1) == nonce
        js = c.get("/static/pif.js").content
        assert tag.group(2) == "sha384-" + base64.b64encode(hashlib.sha384(js).digest()).decode()
    assert c.get("/health").json()["ok"]


def test_user_text_is_escaped(desk: Desk) -> None:
    c = client(desk)
    tok = token(c)
    evil = "<script>alert(1)</script><img src=x onerror=alert(2)>"
    r = c.post(
        "/prodotti/nuovo",
        data={"csrf": tok, "name": evil, "kind": "shampoo", "formula": f"{evil}; 100", "label_it": evil},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert "<script>alert" not in r.text and "<img src=x" not in r.text and "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text
    lab = c.post(
        "/etichetta", data={"csrf": tok, "text": evil + ", Aqua", "kind": "shampoo", "assumptions": evil, "data": "2026-11-01"}
    )
    assert "<script>alert" not in lab.text
    s = c.get("/cerca", params={"q": evil})
    assert "<script>alert" not in s.text


def test_csrf_is_required_everywhere(desk: Desk) -> None:
    c = client(desk)
    c.get("/")
    assert c.post("/etichetta", data={"csrf": "forged", "text": "Aqua"}).status_code == 403
    assert c.post("/prodotti/nuovo", data={"name": "x"}).status_code == 403
    assert c.post("/api/check", json={"kind": "shampoo", "formula": "Aqua; 100"}).status_code == 403
    other = client(desk)
    other_tok = token(other)
    assert c.post("/etichetta", data={"csrf": other_tok, "text": "Aqua"}).status_code == 403  # a token of another session
    fresh = client(desk)
    assert fresh.post("/etichetta", data={"csrf": "x"}).status_code == 401  # no session at all


def test_sessions_are_isolated(desk: Desk) -> None:
    a, b = client(desk), client(desk)
    tok = token(a, "/prodotti/nuovo")
    r = a.post(
        "/prodotti/nuovo",
        data={"csrf": tok, "name": "Solo mia", "kind": "face_cream", "formula": "Aqua; 100"},
        follow_redirects=False,
    )
    pid = r.headers["location"].rsplit("/", 1)[-1]
    run = a.post(f"/prodotti/{pid}/bozza", data={"csrf": tok, "data": "2026-11-01"}, follow_redirects=False).headers["location"]
    assert a.get(f"/prodotti/{pid}").status_code == 200 and a.get(run).status_code == 200
    assert b.get(f"/prodotti/{pid}").status_code == 404 and b.get(run).status_code == 404
    assert "Solo mia" not in b.get("/prodotti").text
    assert b.get(run + "/bozza.docx").status_code in (401, 404)
    assert "Solo mia" not in b.get("/registro").text


def test_limits(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIF_POSTS_PER_10MIN", "2")
    monkeypatch.setenv("PIF_WORKSPACES_PER_HOUR", "2")
    c = client(desk)
    tok = token(c)
    codes = [c.post("/etichetta", data={"csrf": tok, "text": "Aqua", "kind": "shampoo"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    client_app = web.create_app(desk)
    clients = [TestClient(client_app, base_url="https://testserver") for _ in range(3)]
    assert [x.get("/").status_code for x in clients] == [200, 200, 429]
    big = c.post("/etichetta", content=b"x" * (web.MAX_BODY + 10), headers={"content-type": "application/x-www-form-urlencoded"})
    assert big.status_code == 413
    lying = c.post("/etichetta", content=b"x", headers={"content-length": "abc", "content-type": "text/plain"})
    assert lying.status_code in (400, 413)


def test_upload_limits_and_validation(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "MAX_BODY", 1024 * 1024)
    c = client(desk)
    tok = token(c, "/prodotti/nuovo")
    form = {"csrf": tok, "name": "Da file", "kind": "face_cream", "formula": ""}
    ok = c.post(
        "/prodotti/nuovo",
        data=form,
        files={"file": ("f.txt", b"Aqua; 99\nGlycerin; 1", "text/plain")},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert c.post("/prodotti/nuovo", data=form, files={"file": ("f.txt", b"A; 1\n" * 20000, "text/plain")}).status_code == 413
    assert c.post("/prodotti/nuovo", data=form, files={"file": ("f.txt", b"\xff\xfe\x00bad", "text/plain")}).status_code == 400
    for bad in ({"name": ""}, {"kind": "unicorn"}, {"formula": "# only a comment"}):
        r = c.post("/prodotti/nuovo", data={**form, "formula": "Aqua; 100", **bad})
        assert r.status_code == 400 and 'class="note stop"' in r.text


def test_odd_parameters_and_errors(desk: Desk) -> None:
    c = client(desk)
    tok = token(c)
    for path in ("/prodotti?data=2026-02-30", "/prodotti?data=<x>", "/legge?data=1900-01-01", "/cerca?modo=evil&q=pif", "/ingredienti?q=" + "a" * 500,
                 "/ingredienti/114?data=zz", "/grafo?nodo=cas:69-72-7", "/grafo?nodo=op:SCCS/1601/18", "/grafo?nodo=entry:III/98"):  # fmt: skip
        assert c.get(path).status_code == 200, path
    for path, code in (("/prodotti/999999", 404), ("/bozze/999999", 404), ("/ingredienti/999999", 404), ("/allegati/IX/1", 404),
                       ("/allegati/II/99999", 404), ("/grafo?nodo=zz", 404), ("/prodotti/abc", 400), ("/api/law?date=bad", 400),
                       ("/api/graph?node=nothing", 404), ("/no/such/page", 404)):  # fmt: skip
        r = c.get(path)
        assert r.status_code == code, path
    assert c.get("/api/graph?node=nothing").json() == {"error": "nodo non trovato"}
    assert c.post("/api/check", content=b"{not json", headers={"x-csrf-token": tok}).status_code == 400
    assert c.post("/api/check", json={"kind": "unicorn"}, headers={"x-csrf-token": tok}).status_code == 400
    assert c.post("/api/check", json=[1, 2], headers={"x-csrf-token": tok}).status_code == 400
    assert c.post("/prodotti/999999/bozza", data={"csrf": tok}).status_code == 404
    pid = re.findall(r'href="/prodotti/(\d+)', c.get("/prodotti").text)[0]
    run = c.post(f"/prodotti/{pid}/bozza", data={"csrf": tok}, follow_redirects=False).headers["location"]
    assert c.post(run + "/ingrediente", data={"csrf": tok, "text": "x", "choice": "1"}).status_code == 409
    assert c.post(run + "/sezione/A1", data={"csrf": tok, "decision": "maybe"}).status_code == 409
    assert c.get("/api/ingredient?q=TPO").json()["status"] == "certain"
    assert len([h for h in c.get("/api/search?q=pif&k=500").json() if h["why"] != "grafo"]) <= 20
    assert c.get("/api/law?date=2025-01-15").json()["in_force"]["celex"] == "02009R1223-20240424"


def test_demo_cap_and_team_mode(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIF_MAX_DEMO", "0")
    assert TestClient(web.create_app(desk), base_url="https://testserver").get("/").status_code == 503
    monkeypatch.setenv("PIF_DEMO", "0")
    c = TestClient(web.create_app(desk), base_url="https://testserver")
    assert c.get("/").status_code == 200 and "pif_ws" not in c.cookies
    tok = token(c, "/prodotti/nuovo")
    assert (
        c.post(
            "/prodotti/nuovo",
            data={"csrf": tok, "name": "Squadra", "kind": "shampoo", "formula": "Aqua; 100"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert c.get("/api/graph?node=ing:114").status_code == 200


def test_export_before_drafting_is_refused(desk: Desk, ws: str) -> None:
    from pifdesk.pipeline import Pipeline

    c = client(desk)
    c.get("/")
    sid = c.cookies["pif_ws"]
    pid = desk.add_product(
        sid,
        "X",
        "shampoo",
        [{"text": "Chlorphenesn", "pct": "100", "function": "conservante"}],
        "",
        "",
        {"children_u3": False, "spray": False, "professional": False},
    )
    pl = Pipeline(desk)
    rid = pl.start(sid, pid, "2026-11-01")
    pl.advance(sid, rid)  # waits for a person at the identification step
    page = c.get(f"/bozze/{rid}")
    assert page.status_code == 200 and "Ingredienti da confermare" in page.text
    assert c.get(f"/bozze/{rid}/bozza.html").status_code == 409 and c.get(f"/bozze/{rid}/bozza.docx").status_code == 409
    tok = token(c)
    r = c.post(f"/bozze/{rid}/ingrediente", data={"csrf": tok, "text": "Chlorphenesn", "choice": ""}, follow_redirects=False)
    assert r.status_code == 303 and c.get(f"/bozze/{rid}/bozza.docx").status_code == 200


def test_declared_body_length_is_refused_before_reading() -> None:
    import asyncio

    called = []

    async def inner(scope, receive, send):  # type: ignore[no-untyped-def]
        called.append(True)

    sent: list[dict[str, object]] = []

    async def receive():  # type: ignore[no-untyped-def]
        return {"type": "http.request", "body": b"x", "more_body": False}

    async def send(msg):  # type: ignore[no-untyped-def]
        sent.append(msg)

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [(b"content-length", str(web.MAX_BODY + 1).encode())]}
    asyncio.run(web.BodyLimit(inner)(scope, receive, send))
    assert not called and sent[0]["status"] == 413


def test_label_result_by_link(desk: Desk) -> None:
    c = client(desk)
    r = c.get("/etichetta", params={"testo": "Aqua, Glycerin, Salicylic Acid", "tipo": "face_cream", "data": "2026-11-01"})
    assert r.status_code == 200 and "Intervalli possibili" in r.text and "potrebbe superare" in r.text
    assert "Intervalli possibili" not in c.get("/etichetta").text


def test_the_limit_of_the_checks_is_shown(desk: Desk) -> None:
    c = client(desk)
    tok = token(c, "/prodotti/nuovo")
    r = c.post("/prodotti/nuovo", data={"csrf": tok, "name": "Con EDTA", "kind": "face_cream",
                                        "formula": "Aqua; 99.9\nDisodium EDTA; 0.1"}, follow_redirects=False)  # fmt: skip
    page = c.get(r.headers["location"]).text
    assert "data-coverage" in page and "Limite dei controlli" in page and "Disodium EDTA" in page
    live = c.post("/api/check", json={"kind": "face_cream", "formula": "Aqua; 99.9\nDisodium EDTA; 0.1"},
                  headers={"x-csrf-token": tok}).json()  # fmt: skip
    assert "Disodium EDTA" in live.get("coverage_note", "")
    stato = c.get("/stato").text
    assert "Copertura degli allegati" in stato and "02009R1223-20260518" in stato and "1760" in stato
