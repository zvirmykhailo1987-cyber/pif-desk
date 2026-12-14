# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Screenshots for the README (docs/screenshot-*.png), light mode, 1280 px wide (and the graph at 375 px).

A team workspace is seeded with the synthetic demo products in a temporary database; one draft is written by the FAKE
model of the evals (it adds bad sentences on purpose), so the verifier's struck-through sentences are visible. The
console is served from that database and a headless browser installed on the machine takes the pictures.

    python scripts/screenshots.py [--browser "C:/Program Files/Google/Chrome/Application/chrome.exe"]
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404 - runs this repository's console and a local browser
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from pifdesk import drafting, evals
from pifdesk.desk import Desk
from pifdesk.llm import Gateway
from pifdesk.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
PORT = 8167
LABEL = "Aqua, Sodium Laureth Sulfate, Cocamidopropyl Betaine, Sodium Chloride, Salicylic Acid, Phenoxyethanol, Parfum, Linalool, CI 42090"


def prepare(db: str, tmp: Path) -> dict[str, int]:
    desk = Desk(db)
    desk.ensure_workspace("team", "team")
    desk.seed("team")
    products = desk.products("team")
    noncompliant = next(p["id"] for p in products if p["kind"] == "nail_gel")
    shampoos = [p for p in products if p["kind"] == "shampoo"]
    shampoo = next((p for p in shampoos if "RM-107" in str(p["formula"])), shampoos[0])
    rep = desk.check_product(shampoo, "2026-11-01")
    d = drafting.build_dossier(desk.index, shampoo, rep)
    rules = {s.id: s.sentences for s in drafting.rules_draft(d)}
    gateway = Gateway(evals.fake_drafter(rules, 7), cassette=tmp / "cassette", record=False)
    pl = Pipeline(desk, gateway)
    rid = pl.start("team", shampoo["id"], "2026-11-01", drafter="modello")
    run = pl.advance("team", rid)
    while run["step"] == "resolve":
        pend = run["state"]["pending"][0]
        run = pl.decide_ingredient(
            "team", rid, pend["text"], pend["candidates"][0]["ingredient_id"] if pend["candidates"] else None, "valutatore"
        )
    pl.review_section("team", rid, "A1", "accepted", "", "", "valutatore")
    desk.store.db.close()
    return {"product": noncompliant, "run": rid}


def shoot(browser: str, url: str, out: Path, width: int, height: int, profile: Path) -> None:
    subprocess.run(  # nosec B603 - fixed argv: the local browser, a local URL
        [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", f"--user-data-dir={profile}",
         "--force-prefers-color-scheme=light", "--blink-settings=preferredColorScheme=1", f"--window-size={width},{height}",
         f"--screenshot={out}", url],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    print(out.relative_to(ROOT), out.stat().st_size, "bytes")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", default=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        db = str(tmp / "shots.sqlite")
        ids = prepare(db, tmp)
        env = {
            **os.environ,
            "PIF_DB": db,
            "PIF_DEMO": "0",
            "PIF_COOKIE_SECURE": "0",
            "PYTHONPATH": str(ROOT / "src"),
            "PYTHONUTF8": "1",
        }
        server = subprocess.Popen(  # nosec B603 - this repository's console
            [sys.executable, "-m", "uvicorn", "pifdesk.web:create_app", "--factory", "--host", "127.0.0.1", "--port", str(PORT)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            base = f"http://127.0.0.1:{PORT}"
            for _ in range(60):
                try:
                    if httpx.get(base + "/health", timeout=2).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(1)
            docs = ROOT / "docs"
            shots = [
                ("/", "screenshot-home.png", 1280, 1100),
                (f"/prodotti/{ids['product']}?data=2026-11-01", "screenshot-product.png", 1280, 1100),
                (f"/etichetta?testo={quote(LABEL)}&tipo=shampoo&data=2026-11-01", "screenshot-label.png", 1280, 1900),
                ("/grafo?nodo=ing:114", "screenshot-graph.png", 1280, 1000),
                (f"/bozze/{ids['run']}", "screenshot-draft.png", 1280, 2600),
            ]
            for path, name, w, h in shots:
                shoot(a.browser, base + path, docs / name, w, h, tmp / "profile")
        finally:
            server.terminate()
            server.wait(timeout=20)


if __name__ == "__main__":
    main()
