# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The console, in Italian: products and their checks, the draft dossier with its citations and the assessor's review,
the label reverse-engineering, ingredients and annex entries with their versions, the graph, the law at a date, the
audit log, the measured quality.

    uvicorn pifdesk.web:create_app --factory --port 8165

Demo mode (``PIF_DEMO=1``, the default) gives every visitor an isolated workspace with synthetic products, deleted after
``PIF_DEMO_TTL_HOURS`` without use. Without demo mode one shared workspace ``team`` is used and there are no accounts:
put the console behind your own authentication. Nothing is ever sent outside: the exports are downloads.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from collections import Counter, OrderedDict, deque
from datetime import date as Date
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from pifdesk import __version__, audit, charts, export, graph, producttype
from pifdesk.checks import CLASS_IT, CLASSES
from pifdesk.desk import Desk, default_db
from pifdesk.paths import EVALS
from pifdesk.pipeline import STEPS, Pipeline, StepError, step_label
from pifdesk.units import show

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
JS = (HERE / "static" / "pif.js").read_bytes()
JS_SRI = "sha384-" + base64.b64encode(hashlib.sha384(JS).digest()).decode()
CSS_V = hashlib.sha256((HERE / "static" / "app.css").read_bytes()).hexdigest()[:10]
COOKIE = "pif_ws"
MAX_BODY = int(os.environ.get("PIF_MAX_BODY", str(256 * 1024)))
MAX_UPLOAD = 64 * 1024
STATUS_IT = {
    "non_conforme": "Non conforme",
    "da_verificare": "Da verificare",
    "nessun_problema_rilevato": "Nessun problema rilevato",
}
STATUS_CLS = {"non_conforme": "stop", "da_verificare": "warn", "nessun_problema_rilevato": "ok"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def today() -> str:
    return Date.today().isoformat()


def valid_date(s: str) -> str:
    if not DATE_RE.match(s or ""):
        return today()
    try:
        Date.fromisoformat(s)
    except ValueError:
        return today()
    return s


templates.env.globals.update(
    CLASS_IT=CLASS_IT, STATUS_IT=STATUS_IT, STATUS_CLS=STATUS_CLS, KINDS=producttype.KINDS, step_label=step_label, STEPS=STEPS
)
templates.env.filters.update(pct=lambda v: show(v) if v is not None else "—")


class Limiter:
    """Per-address sliding window, bounded memory."""

    def __init__(self, per: int, window_s: int, max_keys: int = 10_000) -> None:
        self.per, self.window_s, self.max_keys = per, window_s, max_keys
        self.hits: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self.lock:
            q = self.hits.pop(key, deque())
            while q and now - q[0] > self.window_s:
                q.popleft()
            self.hits[key] = q
            while len(self.hits) > self.max_keys:
                self.hits.popitem(last=False)
            if len(q) >= self.per:
                return False
            q.append(now)
            return True


class BodyLimit:
    """Refuse a request whose body is larger than MAX_BODY, whatever Content-Length says."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
            await JSONResponse({"error": "richiesta troppo grande"}, status_code=413)(scope, receive, send)
            return
        seen = 0

        async def limited() -> Any:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > MAX_BODY:
                    raise HTTPException(413, "richiesta troppo grande")
            return msg

        await self.app(scope, limited, send)


def create_app(desk: Desk | None = None) -> FastAPI:
    app = FastAPI(title="pif-desk", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    app.add_middleware(BodyLimit)
    d = desk or Desk(default_db())
    pipeline = Pipeline(d, d.gateway)
    demo = os.environ.get("PIF_DEMO", "1") == "1"
    secure = os.environ.get("PIF_COOKIE_SECURE", "1") == "1"
    max_demo = int(os.environ.get("PIF_MAX_DEMO", "500"))
    key = secrets.token_bytes(32)
    post_limit = Limiter(int(os.environ.get("PIF_POSTS_PER_10MIN", "120")), 600)
    ws_limit = Limiter(int(os.environ.get("PIF_WORKSPACES_PER_HOUR", "30")), 3600)
    if not demo:
        d.ensure_workspace("team", "team")
    quality = load_quality()

    def ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    def csrf_for(ws: str) -> str:
        return hmac.new(key, ws.encode(), "sha256").hexdigest()[:32]

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Any:
        request.state.nonce = ""
        resp = await call_next(request)
        nonce = request.state.nonce
        script = f"'nonce-{nonce}'" if nonce else "'none'"
        resp.headers["Content-Security-Policy"] = (
            f"default-src 'none'; style-src 'self'; img-src 'self' data:; font-src 'self'; script-src {script}; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not request.url.path.startswith("/static"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def workspace(request: Request, create: bool = True) -> tuple[str, bool]:
        """(workspace id, new?). In demo mode a visitor without a valid cookie gets a fresh workspace."""
        if not demo:
            return "team", False
        known = getattr(request.state, "ws", None)
        if known is not None:
            return known  # type: ignore[no-any-return]
        got = resolve_ws(request, create)
        request.state.ws = got
        return got

    def resolve_ws(request: Request, create: bool) -> tuple[str, bool]:
        ws = request.cookies.get(COOKIE, "")
        if re.fullmatch(r"demo-[A-Za-z0-9_-]{20,40}", ws) and d.touch(ws):
            return ws, False
        if not create:
            raise HTTPException(401, "Sessione scaduta: ricarica la pagina per aprirne una nuova.")
        if not ws_limit.allow(ip(request)):
            raise HTTPException(429, "Troppe nuove sessioni da questo indirizzo: riprova più tardi.")
        d.expire()
        if d.demo_count() >= max_demo:
            raise HTTPException(503, "Troppe sessioni demo aperte in questo momento: riprova tra poco.")
        return d.new_workspace("demo"), True

    def page(request: Request, name: str, status: int = 200, script: bool = False, **ctx: Any) -> HTMLResponse:
        ws, new = workspace(request)
        if script:
            request.state.nonce = secrets.token_urlsafe(16)
        base = {
            "path": request.url.path,
            "version": __version__,
            "css_v": CSS_V,
            "demo": demo,
            "csrf": csrf_for(ws),
            "nonce": request.state.nonce,
            "js_sri": JS_SRI,
            "script": script,
            "today": today(),
        }
        ctx = {**base, **{k: (v(ws) if callable(v) and k.startswith("ws_") else v) for k, v in ctx.items()}}
        resp = templates.TemplateResponse(request, name, ctx, status_code=status)
        if new:
            resp.set_cookie(COOKIE, ws, httponly=True, samesite="strict", secure=secure, max_age=86400)
        return resp

    def check_post(request: Request, ws: str, token: str) -> None:
        if not hmac.compare_digest(csrf_for(ws).encode(), (token or "").encode()):
            raise HTTPException(403, "Il modulo è scaduto: ricarica la pagina e riprova.")
        if not post_limit.allow(ip(request)):
            raise HTTPException(429, "Troppe operazioni in poco tempo: riprova tra qualche minuto.")

    def ws_post(request: Request, token: str) -> str:
        ws, _ = workspace(request, create=False)
        check_post(request, ws, token)
        return ws

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        msg = exc.detail if exc.detail not in ("Not Found", "Method Not Allowed") else "Qui non c'è nessuna pagina."
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": msg}, status_code=exc.status_code)
        try:
            return page(request, "errore.html", status=exc.status_code, code=exc.status_code, message=msg)
        except HTTPException:
            return HTMLResponse(
                f"<!doctype html><title>{exc.status_code}</title><p>{exc.status_code}</p>", status_code=exc.status_code
            )

    @app.exception_handler(RequestValidationError)
    async def bad_input(request: Request, exc: RequestValidationError) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "parametro non valido"}, status_code=400)
        return page(request, "errore.html", status=400, code=400, message="Parametro non valido.")

    # ── pages ─────────────────────────────────────────────────────────────────────────────────────────────────────

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        ws, _ = workspace(request)
        rows = []
        counts: Counter[str] = Counter()
        for p in d.products(ws):
            rep = d.check_product(p, today())
            rows.append({"p": p, "status": rep.status, "counts": rep.counts()})
            counts.update({k: v for k, v in rep.counts().items() if v})
        runs = d.store.q(
            "SELECT r.*, p.name FROM run r JOIN product p ON p.id = r.product_id WHERE r.ws = ? ORDER BY r.id DESC LIMIT 6", (ws,)
        )
        bars = charts.hbars(
            [(CLASS_IT[c], float(counts.get(c, 0)), "stop" if c not in ("unknown", "info") else "warn") for c in CLASSES], ""
        )
        return page(request, "home.html", rows=rows, runs=runs, bars=bars, ref=d.store.counts(), quality=quality,
                    statuses=Counter(r["status"] for r in rows))  # fmt: skip

    @app.get("/prodotti", response_class=HTMLResponse)
    def products(request: Request, data: str = "") -> HTMLResponse:
        ws, _ = workspace(request)
        when = valid_date(data)
        rows = [{"p": p, "report": d.check_product(p, when)} for p in d.products(ws)]
        return page(request, "prodotti.html", rows=rows, when=when)

    @app.get("/prodotti/nuovo", response_class=HTMLResponse)
    def new_product(request: Request, da: int = 0) -> HTMLResponse:
        ws, _ = workspace(request)
        src = d.product(ws, da) if da else None
        formula = (
            "\n".join(f"{x['text']}; {x['pct']}; {x['function']}".rstrip("; ") for x in src["formula"]["lines"])
            if src
            else (
                "# nome o codice materia prima ; % p/p ; funzione\nAqua; 84,7; solvente\nGlycerin; 4; umettante\nRM-106; 5\n"
                "Caprylic/Capric Triglyceride; 5; emolliente\nSalicylic Acid; 0,5; esfoliante\nRM-101; 0,8"
            )
        )
        return page(request, "nuovo.html", script=True, formula=formula, src=src, error=None, materials=materials_view())

    def materials_view() -> list[dict[str, Any]]:
        from pifdesk.synth.world import RAW_MATERIALS, SUPPLIERS

        return [{"code": k, **v, "supplier": SUPPLIERS[v["supplier"]]} for k, v in RAW_MATERIALS.items()]

    @app.post("/prodotti/nuovo")
    async def create_product(
        request: Request,
        csrf: str = Form(""),
        name: str = Form(""),
        kind: str = Form(""),
        formula: str = Form(""),
        label_it: str = Form(""),
        inci_label: str = Form(""),
        children_u3: str = Form(""),
        professional: str = Form(""),
        spray: str = Form(""),
        file: UploadFile | None = None,
    ) -> Response:
        ws = ws_post(request, csrf)
        if file is not None and file.filename:
            raw = await file.read(MAX_UPLOAD + 1)
            if len(raw) > MAX_UPLOAD:
                raise HTTPException(413, "Il file supera 64 kB.")
            try:
                formula = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(400, "Il file non è testo UTF-8.") from exc
        from pifdesk.checks import parse_lines

        lines = parse_lines(formula)
        error = ""
        if not name.strip():
            error = "Serve un nome del prodotto."
        elif kind not in producttype.KINDS:
            error = "Scegli il tipo di prodotto."
        elif not lines:
            error = "La formula è vuota."
        if error:
            return page(
                request, "nuovo.html", status=400, script=True, formula=formula, src=None, error=error, materials=materials_view()
            )
        pid = d.add_product(
            ws, name.strip(), kind, [{"text": x.text, "pct": "" if x.pct is None else str(x.pct), "function": x.function} for x in lines],
            label_it, inci_label, {"children_u3": children_u3 == "1", "spray": spray == "1", "professional": professional == "1"},
        )  # fmt: skip
        return RedirectResponse(f"/prodotti/{pid}", status_code=303)

    @app.get("/prodotti/{pid}", response_class=HTMLResponse)
    def product(request: Request, pid: int, data: str = "") -> HTMLResponse:
        ws, _ = workspace(request)
        p = d.product(ws, pid)
        if p is None:
            raise HTTPException(404, "Nessun prodotto con questo numero in questa sessione.")
        when = valid_date(data)
        rep = d.check_product(p, when)
        runs = d.store.q("SELECT * FROM run WHERE ws = ? AND product_id = ? ORDER BY id DESC", (ws, pid))
        return page(request, "prodotto.html", p=p, rep=rep, when=when, runs=runs, law=d.store.law_at(when))

    @app.post("/prodotti/{pid}/bozza")
    def start_run(
        request: Request, pid: int, csrf: str = Form(""), data: str = Form(""), drafter: str = Form("regole")
    ) -> Response:
        ws = ws_post(request, csrf)
        if d.product(ws, pid) is None:
            raise HTTPException(404, "Prodotto non trovato.")
        rid = pipeline.start(ws, pid, valid_date(data), "modello" if drafter == "modello" else "regole")
        pipeline.advance(ws, rid)
        return RedirectResponse(f"/bozze/{rid}", status_code=303)

    def run_of(ws: str, rid: int) -> dict[str, Any]:
        try:
            return pipeline.run_row(ws, rid)
        except KeyError as exc:
            raise HTTPException(404, "Nessuna bozza con questo numero in questa sessione.") from exc

    @app.get("/bozze/{rid}", response_class=HTMLResponse)
    def run_page(request: Request, rid: int) -> HTMLResponse:
        ws, _ = workspace(request)
        run = run_of(ws, rid)
        st = run["state"]
        kept = sum(1 for s in st.get("sections", []) for x in s["sentences"] if x["kept"])
        dropped = sum(1 for s in st.get("sections", []) for x in s["sentences"] if not x["kept"])
        return page(request, "bozza.html", run=run, st=st, kept=kept, dropped=dropped, step_i=STEPS.index(run["step"]))

    @app.post("/bozze/{rid}/ingrediente")
    def decide(request: Request, rid: int, csrf: str = Form(""), text: str = Form(""), choice: str = Form("")) -> Response:
        ws = ws_post(request, csrf)
        run_of(ws, rid)
        iid = int(choice) if choice.isdigit() else None
        try:
            pipeline.decide_ingredient(ws, rid, text[:200], iid, "valutatore")
        except StepError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/bozze/{rid}", status_code=303)

    @app.post("/bozze/{rid}/sezione/{sid}")
    def review(
        request: Request,
        rid: int,
        sid: str,
        csrf: str = Form(""),
        decision: str = Form(""),
        text: str = Form(""),
        note: str = Form(""),
    ) -> Response:
        ws = ws_post(request, csrf)
        run_of(ws, rid)
        try:
            pipeline.review_section(ws, rid, sid[:8], decision, text, note, "valutatore")
        except StepError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/bozze/{rid}#{quote(sid[:8])}", status_code=303)

    @app.get("/bozze/{rid}/bozza.html")
    def export_html(request: Request, rid: int) -> Response:
        ws, _ = workspace(request, create=False)
        run = run_of(ws, rid)
        if not run["state"].get("sections"):
            raise HTTPException(409, "La bozza non è ancora stata scritta.")
        audit.append(d.store, ws, "persona", "bozza.esportata", {"run": rid, "format": "html"})
        return HTMLResponse(export.to_html(run), headers={"Content-Disposition": f'attachment; filename="bozza-pif-{rid}.html"'})

    @app.get("/bozze/{rid}/bozza.docx")
    def export_docx(request: Request, rid: int) -> Response:
        ws, _ = workspace(request, create=False)
        run = run_of(ws, rid)
        if not run["state"].get("sections"):
            raise HTTPException(409, "La bozza non è ancora stata scritta.")
        audit.append(d.store, ws, "persona", "bozza.esportata", {"run": rid, "format": "docx"})
        return Response(
            export.to_docx(run),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="bozza-pif-{rid}.docx"'},
        )

    @app.get("/etichetta", response_class=HTMLResponse)
    def label_form(request: Request, testo: str = "", tipo: str = "shampoo", ipotesi: str = "", data: str = "") -> HTMLResponse:
        """With ``testo`` the result is computed too (read-only, so a link can be shared); without it, the empty form."""
        if testo.strip():
            if not post_limit.allow(ip(request)):
                raise HTTPException(429, "Troppe operazioni in poco tempo: riprova tra qualche minuto.")
            return label_page(request, testo, tipo, ipotesi, data)
        sample = "Aqua, Sodium Laureth Sulfate, Cocamidopropyl Betaine, Sodium Chloride, Salicylic Acid, Phenoxyethanol, Parfum, Linalool, CI 42090"
        return page(request, "etichetta.html", text=sample, kind="shampoo", assumptions="", result=None, chart=None, when=today())

    def label_page(request: Request, text: str, kind: str, assumptions: str, data: str) -> HTMLResponse:
        when = valid_date(data)
        result = d.label(text[:5000], kind, assumptions[:2000], when)
        rows = result["rows"]
        for r in rows:
            lim = [x for x in r["limits"] if "%" in x]
            nums = [float(m.replace(",", ".")) for x in lim for m in re.findall(r":\s*([\d,]+)\s*%", x)]
            r["limit_value"] = min(nums) if nums else None
        chart = charts.intervals(rows) if rows else None
        return page(
            request, "etichetta.html", text=text, kind=kind, assumptions=assumptions, result=result, chart=chart, when=when
        )

    @app.post("/etichetta", response_class=HTMLResponse)
    def label_post(
        request: Request,
        csrf: str = Form(""),
        text: str = Form(""),
        kind: str = Form(""),
        assumptions: str = Form(""),
        data: str = Form(""),
    ) -> HTMLResponse:
        ws_post(request, csrf)
        return label_page(request, text, kind, assumptions, data)

    @app.get("/ingredienti", response_class=HTMLResponse)
    def ingredients(request: Request, q: str = "") -> HTMLResponse:
        q = q.strip()[:120]
        res = d.resolver.resolve(q) if q else None
        rows = []
        if q:
            like = f"%{q}%"
            rows = d.store.q(
                "SELECT DISTINCT i.id, i.name, i.origin FROM ident x JOIN ingredient i ON i.id = x.ingredient_id"
                " WHERE x.value LIKE ? COLLATE NOCASE ORDER BY i.name LIMIT 50",
                (like,),
            )
        return page(request, "ingredienti.html", q=q, res=res, rows=rows)

    @app.get("/ingredienti/{iid}", response_class=HTMLResponse)
    def ingredient(request: Request, iid: int, data: str = "") -> HTMLResponse:
        ing = d.store.ingredient(iid)
        if ing is None:
            raise HTTPException(404, "Ingrediente non trovato.")
        when = valid_date(data)
        entries = d.store.entries_of(iid, when)
        history = {f"{e.annex}/{e.ref}": d.store.entry_history(e.annex, e.ref) for e in d.store.entries_of(iid, "9999-12-31")}
        for r in d.store.q(
            "SELECT DISTINCT e.annex, e.ref FROM ingredient_entry ie JOIN entry e ON e.id = ie.entry_id WHERE ie.ingredient_id = ?",
            (iid,),
        ):
            history.setdefault(f"{r['annex']}/{r['ref']}", d.store.entry_history(r["annex"], r["ref"]))
        g = graph.neighbors(d.store, f"ing:{iid}")
        return page(request, "ingrediente.html", ing=ing, idents=d.store.idents(iid), entries=entries, history=history, when=when,
                    opinions=d.store.opinions_of(iid), layout=charts.tree(g.as_json(), f"ing:{iid}"))  # fmt: skip

    @app.get("/allegati/{annex}/{ref}", response_class=HTMLResponse)
    def entry(request: Request, annex: str, ref: str) -> HTMLResponse:
        if annex not in ("II", "III", "IV", "V", "VI") or not re.fullmatch(r"\d{1,4}[a-z]?", ref):
            raise HTTPException(404, "Voce non trovata.")
        hist = d.store.entry_history(annex, ref)
        if not hist:
            raise HTTPException(404, "Questa voce non è nella parte degli allegati caricata.")
        ings = d.store.q(
            "SELECT i.id, i.name FROM ingredient_entry ie JOIN ingredient i ON i.id = ie.ingredient_id WHERE ie.entry_id = ?",
            (hist[0].entry_id,),
        )
        return page(request, "voce.html", hist=hist, cur=hist[-1], ings=ings)

    @app.get("/cerca", response_class=HTMLResponse)
    def search(request: Request, q: str = "", modo: str = "hybrid") -> HTMLResponse:
        q = q.strip()[:300]
        modo = modo if modo in ("hybrid", "bm25", "ngram") else "hybrid"
        hits = d.index.search(q, k=10, mode=modo) if q else []
        ans = d.answer(q) if q else None
        return page(request, "cerca.html", q=q, hits=hits, ans=ans, modo=modo)

    @app.get("/grafo", response_class=HTMLResponse)
    def graph_page(request: Request, nodo: str = "ing:114") -> HTMLResponse:
        ws, _ = workspace(request)
        nodo = nodo[:80]
        g = graph.neighbors(d.store, nodo, ws)
        if not g.nodes:
            raise HTTPException(404, "Nodo non trovato.")
        return page(request, "grafo.html", script=True, nodo=nodo, layout=charts.tree(g.as_json(), nodo), g=g.as_json())

    @app.get("/legge", response_class=HTMLResponse)
    def law(request: Request, data: str = "") -> HTMLResponse:
        when = valid_date(data) if data else today()
        return page(
            request,
            "legge.html",
            info=d.law_version_at(when),
            when=when,
            acts=d.store.q("SELECT * FROM act ORDER BY oj_date DESC LIMIT 20"),
        )

    @app.get("/registro", response_class=HTMLResponse)
    def log(request: Request) -> HTMLResponse:
        ws, _ = workspace(request)
        return page(request, "registro.html", rows=audit.entries(d.store, ws, 300), chain=audit.verify(d.store, ws))

    @app.get("/qualita", response_class=HTMLResponse)
    def quality_page(request: Request) -> HTMLResponse:
        return page(request, "qualita.html", qr=quality, bars=quality_bars(quality))

    @app.get("/stato", response_class=HTMLResponse)
    def status(request: Request) -> HTMLResponse:
        return page(
            request, "stato.html", ref=d.store.counts(), loads=d.store.q("SELECT * FROM load_log ORDER BY load_id"),
            versions=d.store.loaded_versions(), opinions=d.store.q("SELECT * FROM opinion"), fetched=load_json(d, "fetched.json"),
            model=(d.gateway.provider.name if d.gateway and d.gateway.provider else "nessuno"), demo_n=d.demo_count(),
            audits=[(v["celex"], d.store.coverage(v["celex"]), d.store.audit_of(v["celex"])) for v in d.store.q(
                "SELECT celex FROM law_version ORDER BY version_date DESC")],
        )  # fmt: skip

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__, **d.store.counts()}

    # ── JSON API ──────────────────────────────────────────────────────────────────────────────────────────────────

    @app.post("/api/check")
    async def api_check(request: Request) -> JSONResponse:
        ws, _ = workspace(request, create=False)
        check_post(request, ws, request.headers.get("x-csrf-token", ""))
        try:
            body = json.loads(await request.body())
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse({"error": "JSON non valido"}, status_code=400)
        if not isinstance(body, dict) or body.get("kind") not in producttype.KINDS:
            return JSONResponse({"error": "tipo di prodotto mancante o sconosciuto"}, status_code=400)
        rep = d.check_text(
            str(body.get("formula", ""))[:20000], body["kind"],
            {k: bool(body.get(k)) for k in ("children_u3", "spray", "professional")},
            str(body.get("label", ""))[:5000], str(body.get("inci", ""))[:5000], valid_date(str(body.get("date", ""))),
        )  # fmt: skip
        out = rep.as_json()
        for f in out["findings"]:
            f["cls_it"] = CLASS_IT[f["cls"]]
        return JSONResponse(out)

    @app.get("/api/graph")
    def api_graph(request: Request, node: str = "") -> JSONResponse:
        ws, _ = workspace(request, create=False) if demo and request.cookies.get(COOKIE) else ("team" if not demo else "", False)
        g = graph.neighbors(d.store, node[:80], ws or None)
        if not g.nodes:
            return JSONResponse({"error": "nodo non trovato"}, status_code=404)
        return JSONResponse(g.as_json())

    @app.get("/api/search")
    def api_search(q: str = "", k: int = 8) -> list[dict[str, Any]]:
        return [
            {"id": h.doc.id, "title": h.doc.title, "why": h.why, "score": h.score}
            for h in d.index.search(q[:300], k=min(max(1, k), 20))
        ]

    @app.get("/api/law")
    def api_law(date: str = "") -> dict[str, Any]:
        if not DATE_RE.match(date):
            raise HTTPException(400, "data nel formato AAAA-MM-GG")
        return d.law_version_at(valid_date(date))

    @app.get("/api/ingredient")
    def api_ingredient(q: str = "", cas: str = "") -> dict[str, Any]:
        return d.resolver.resolve(q[:200], cas[:20]).as_json()

    return app


def load_quality() -> dict[str, Any]:
    path = EVALS / "results" / "latest.json"
    if not path.exists():
        return {}
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def load_json(d: Desk, name: str) -> Any:
    from pifdesk.paths import EU

    path = EU / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def quality_bars(q: dict[str, Any]) -> dict[str, Any] | None:
    checks = q.get("checks", {}).get("per_class", {})
    if not checks:
        return None
    rows = []
    for cls, m in checks.items():
        r = m.get("rules", {}).get("recall")
        if r is not None and not math.isnan(r):
            rows.append((CLASS_IT.get(cls, cls), round(100 * r, 1), "acc"))
    return charts.hbars(rows, " %")


def main() -> None:
    import uvicorn

    uvicorn.run("pifdesk.web:create_app", factory=True, host="127.0.0.1", port=int(os.environ.get("PORT", "8165")))


if __name__ == "__main__":
    main()
