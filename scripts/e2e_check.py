# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""End to end against a RUNNING console (a local process or the container), plus the MCP server over stdio and the CLI.

    python scripts/e2e_check.py --url http://127.0.0.1:8165                       # writes evals/results/e2e.json
    python scripts/e2e_check.py --url http://127.0.0.1:8166 --name container     # writes evals/results/e2e-container.json

The console is driven as a person would: a new session, pages, the JSON API, a new formula, a draft, a confirmation, the
assessor's review, both exports, the audit log; then a burst of requests. No model is called anywhere.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import re
import statistics
import subprocess  # nosec B404 - runs this repository's own CLI
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8", "PIF_MODEL_CALLS": "0"}
results: list[dict[str, Any]] = []


def check(name: str, ok: bool, info: str = "", skipped: bool = False) -> bool:
    results.append({"check": name, "ok": bool(ok), "skipped": skipped, "info": info})
    print(f"{'SKIP' if skipped else 'PASS' if ok else 'FAIL'}  {name}" + (f"  ({info})" if info else ""), flush=True)
    return ok


def web(base: str) -> None:
    c = httpx.Client(base_url=base, timeout=60, follow_redirects=False)
    latest = json.loads((ROOT / "evals/results/latest.json").read_text(encoding="utf-8"))
    pages = ["/", "/prodotti", "/prodotti?data=2025-01-15", "/prodotti/nuovo", "/etichetta", "/ingredienti?q=Phenoxyethanl", "/allegati/III/98",
             "/allegati/II/1731", "/cerca?q=per+quanto+tempo+va+conservato+il+PIF", "/grafo?nodo=entry:II/1731", "/legge?data=2025-01-15",
             "/registro", "/qualita", "/stato", "/health"]  # fmt: skip
    bad = []
    for p in pages:
        r = c.get(p)
        csp = r.headers.get("content-security-policy", "")
        if r.status_code != 200 or "frame-ancestors 'none'" not in csp:
            bad.append(f"{p}:{r.status_code}")
        scripted = p.startswith(("/prodotti/nuovo", "/grafo"))
        if ("script-src 'none'" in csp) == scripted and p != "/health":
            bad.append(f"{p}:csp")
        # resources the page would load or link to (addresses printed as text, such as the sources on /stato, are fine)
        urls = set(re.findall(r'(?:src|href|action)="(https?://[\w.-]+/)', r.text))
        if urls:
            bad.append(f"{p}:external {sorted(urls)[:2]}")
    check(f"{len(pages)} pages answer with headers, CSP and no third-party resource or link", not bad, ", ".join(bad))
    check(
        "an unknown page is a designed 404",
        c.get("/nessuna/pagina").status_code == 404 and "Torna alla panoramica" in c.get("/nessuna/pagina").text,
    )

    js = c.get("/static/pif.js").content
    page = c.get("/grafo").text
    sri = re.search(r'integrity="([^"]+)"', page)
    check(
        "the one script is served with a matching sha384",
        bool(sri) and sri.group(1) == "sha384-" + base64.b64encode(hashlib.sha384(js).digest()).decode(),
    )  # type: ignore[union-attr]

    overlaps = []
    for node in ("ing:114", "entry:II/1731", "entry:III/98", "act:32021R0850", "op:SCCS/1601/18", "cas:69-72-7"):
        html = c.get("/grafo", params={"nodo": node}).text
        vb = re.search(r'<svg class="graph" viewBox="0 0 (\d+) (\d+)"', html)
        texts = re.findall(r'<text x="([\d.]+)" y="([\d.]+)">([^<]*)</text>', html)
        if not vb or not texts:
            overlaps.append(f"{node}: no graph")
            continue
        w, h = float(vb.group(1)), float(vb.group(2))
        boxes = [
            (float(x), float(y) - 0.8 * 13, float(x) + len(t.replace("&amp;", "&")) * 7.8, float(y) + 0.25 * 13)
            for x, y, t in texts
        ]
        for i, a in enumerate(boxes):
            if a[0] < 0 or a[2] > w or a[1] < 0 or a[3] > h:
                overlaps.append(f"{node}: outside")
            overlaps += [
                f"{node}: overlap" for b in boxes[i + 1 :] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
            ]
    check("graph labels never overlap and stay inside the drawing (6 nodes)", not overlaps, ", ".join(sorted(set(overlaps))[:4]))

    q = c.get("/qualita").text
    m = latest["checks"]["micro"]["rules"]
    check(
        "quality page shows the committed eval numbers",
        f"{m['tp']}<small>di {latest['checks']['truth_findings']}</small>" in q,
        f"{m['tp']}/{latest['checks']['truth_findings']}",
    )

    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/prodotti/nuovo").text).group(1)  # type: ignore[union-attr]
    formula = "Aqua; 97,4; solvente\nSalicylic Acid; 1,5; antiforfora\nClorphenesin; 0,2; conservante\nRM-101; 0,9\n"
    api = c.post(
        "/api/check",
        json={"formula": formula, "kind": "shampoo", "date": "2026-11-01", "children_u3": True},
        headers={"x-csrf-token": tok},
    )
    check("live check API", api.status_code == 200 and api.json()["status"] == "non_conforme", api.json().get("status", ""))
    r = c.post(
        "/prodotti/nuovo", data={"csrf": tok, "name": "E2E Shampoo", "kind": "shampoo", "formula": formula, "label_it": "E2E"}
    )
    pid = r.headers.get("location", "").rsplit("/", 1)[-1]
    check("a new formula is saved", r.status_code == 303 and pid.isdigit(), pid)
    run = c.post(f"/prodotti/{pid}/bozza", data={"csrf": tok, "data": "2026-11-01"}).headers.get("location", "")
    pend = c.get(run).text
    choice = re.search(r'<option value="(\d+)">Chlorphenesin', pend)
    check("the doubtful name waits for a person", bool(choice) and "Ingredienti da confermare" in pend)
    c.post(f"{run}/ingrediente", data={"csrf": tok, "text": "Clorphenesin", "choice": choice.group(1) if choice else ""})
    for i in range(1, 11):
        c.post(f"{run}/sezione/A{i}", data={"csrf": tok, "decision": "accepted"})
    done = c.get(run).text
    check("the assessor reviews every section and the run ends", '<li class="now">Conclusa</li>' in done)
    h = c.get(f"{run}/bozza.html")
    d = c.get(f"{run}/bozza.docx")
    with zipfile.ZipFile(io.BytesIO(d.content)) as z:
        docx_ok = "BOZZA" in z.read("word/header1.xml").decode()
    check(
        "both exports carry the draft stamp",
        "BOZZA — non è una valutazione della sicurezza" in h.text and docx_ok,
        f"html {len(h.text)} B, docx {len(d.content)} B",
    )
    check("the audit chain is intact", "Catena integra" in c.get("/registro").text)
    other = httpx.Client(base_url=base, timeout=30)
    check("another session cannot see it", other.get(f"/prodotti/{pid}").status_code == 404 and other.get(run).status_code == 404)

    pool = httpx.Client(base_url=base, timeout=60, cookies=c.cookies, limits=httpx.Limits(max_connections=8))
    burst = ["/", "/prodotti", "/allegati/V/29", "/cerca?q=fenossietanolo", "/health", "/api/search?q=pif", "/grafo?nodo=ing:114"]

    def hit(i: int) -> float:
        t0 = time.perf_counter()
        resp = pool.get(burst[i % len(burst)])
        assert resp.status_code == 200, resp.status_code
        return (time.perf_counter() - t0) * 1000

    t0 = time.perf_counter()
    with ThreadPoolExecutor(8) as ex:
        ms = sorted(ex.map(hit, range(200)))
    wall = time.perf_counter() - t0
    check("load: 200 requests, 8 at a time, all 200", len(ms) == 200,
          f"median {statistics.median(ms):.0f} ms, p95 {ms[int(0.95 * len(ms)) - 1]:.0f} ms, {200 / wall:.0f} req/s")  # fmt: skip


async def mcp() -> None:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "pifdesk.mcp_server"], env=ENV, cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        tools = sorted(t.name for t in (await s.list_tools()).tools)
        check("MCP lists six read-only tools over stdio", len(tools) == 6, ", ".join(tools))
        res = await s.call_tool("law_version_at", {"date_": "2025-01-15"})
        text = "".join(getattr(c, "text", "") for c in res.content)
        check("MCP law_version_at answers", "02009R1223-20240424" in text)
        res = await s.call_tool("lookup_ingredient", {"name": "TPO"})
        text = "".join(getattr(c, "text", "") for c in res.content)
        check("MCP lookup_ingredient finds the Annex II entry", "II/1731" in text)


def cli() -> None:
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "pifdesk.cli", *args],
            env=ENV,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )  # nosec B603

    r = run("check", "Aqua; 98,8\nPhenoxyethanol; 1,2; conservante", "--kind", "face_cream", "--date", "2026-11-01")
    check(
        "CLI check exits 1 on a finding",
        r.returncode == 1 and "Oltre il limite" in r.stdout,
        r.stdout.splitlines()[0] if r.stdout else r.stderr[-200:],
    )
    r = run("ask", "Per quanto tempo va conservato il fascicolo informativo?")
    check("CLI ask answers with a citation", r.returncode == 0 and "art11.1" in r.stdout)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--name", default="")
    ap.add_argument("--skip-local", action="store_true", help="only the web checks (MCP and CLI run on this machine)")
    a = ap.parse_args()
    web(a.url)
    if a.skip_local:
        check("MCP over stdio and CLI", True, "run against the local process, not the container", skipped=True)
    else:
        asyncio.run(mcp())
        cli()
    out = {"url": a.url, "measured_at": datetime.now(UTC).isoformat(timespec="seconds"), "passed": sum(r["ok"] for r in results),
           "checks": len(results), "results": results}  # fmt: skip
    name = f"e2e-{a.name}.json" if a.name else "e2e.json"
    (ROOT / "evals" / "results" / name).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    failed = [r for r in results if not r["ok"]]
    print(f"{out['passed']} of {out['checks']} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
