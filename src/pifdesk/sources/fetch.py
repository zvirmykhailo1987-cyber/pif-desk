# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Fetch the open EU documents listed in ``data/SOURCES.md`` into ``data/raw/`` (git-ignored).

Two public interfaces of the Publications Office are used:

* the Cellar **SPARQL** endpoint, to list the consolidated versions of Regulation (EC) No 1223/2009;
* the Cellar **REST** interface (content negotiation on a work URI), to get one version as XHTML.

Each download is capped in size, identified with a plain client name, done once (a cached file is reused), and
recorded with its size and SHA-256 in ``data/eu/fetched.json``. The EUR-Lex web site answers programs with a bot
challenge; it is not used and the challenge is not worked around.

    python -m pifdesk.sources.fetch            # fetch what is missing
    python -m pifdesk.sources.fetch --versions # only print the consolidated versions known to Cellar
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from pifdesk.paths import EU, RAW

USER_AGENT = "pif-desk-build/0.1 (open-data research; reads public EU documents once)"
SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"
CELLAR = "http://publications.europa.eu/resource/cellar/"
# (CELEX of the consolidated version, language) -> Cellar work id
REGULATION_VERSIONS = {
    ("02009R1223-20260518", "eng"): "9382f98e-9b27-11f1-b25c-01aa75ed71a1",
    ("02009R1223-20240424", "eng"): "9113aba6-2425-11ef-a195-01aa75ed71a1",
    ("02009R1223-20260518", "ita"): "9382f98e-9b27-11f1-b25c-01aa75ed71a1",
}
SCCS = {
    "SCCS/1601/18": "https://ec.europa.eu/health/system/files/2021-08/sccs_o_223_0.pdf",
    "SCCS/1575/16": "https://ec.europa.eu/health/system/files/2021-08/sccs_o_195.pdf",
}
CAP_XHTML = 40 * 1024 * 1024
CAP_PDF = 10 * 1024 * 1024

VERSIONS_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT DISTINCT ?work ?celex WHERE {
  ?work cdm:resource_legal_id_celex ?celex .
  FILTER(STRSTARTS(STR(?celex), "02009R1223"))
} ORDER BY ?celex"""


class TooLarge(RuntimeError):
    """The server sent more than the cap allows."""


def parse_versions(payload: dict[str, Any]) -> list[dict[str, str]]:
    """SPARQL JSON results -> [{celex, date, cellar}], oldest first, only well-formed consolidated CELEX numbers."""
    out = []
    for b in payload.get("results", {}).get("bindings", []):
        celex = str(b.get("celex", {}).get("value", ""))
        work = str(b.get("work", {}).get("value", ""))
        if len(celex) != 19 or not celex.startswith("02009R1223-") or not celex[11:].isdigit():
            continue
        d = celex[11:]
        out.append({"celex": celex, "date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "cellar": work.rsplit("/", 1)[-1]})
    out.sort(key=lambda r: r["celex"])
    return out


def list_versions(client: httpx.Client) -> list[dict[str, str]]:
    r = client.get(SPARQL, params={"query": VERSIONS_QUERY}, headers={"Accept": "application/sparql-results+json"})
    r.raise_for_status()
    return parse_versions(r.json())


def download(client: httpx.Client, url: str, target: Path, cap: int, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """Stream ``url`` to ``target`` (reused if present), refusing more than ``cap`` bytes."""
    if target.exists():
        data = target.read_bytes()
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "cached": True}
    digest, n = hashlib.sha256(), 0
    part = target.with_suffix(target.suffix + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    with client.stream("GET", url, headers=headers or {}) as r:
        r.raise_for_status()
        with part.open("wb") as fh:
            for chunk in r.iter_bytes():
                n += len(chunk)
                if n > cap:
                    fh.close()
                    part.unlink()
                    raise TooLarge(f"{url}: more than {cap} bytes")
                digest.update(chunk)
                fh.write(chunk)
    part.replace(target)
    return {"bytes": n, "sha256": digest.hexdigest(), "cached": False}


def fetch_all(client: httpx.Client, raw: Path = RAW, pause_s: float = 3.0) -> dict[str, Any]:
    log: dict[str, Any] = {"fetched_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": {}}
    try:
        log["versions"] = list_versions(client)
    except httpx.HTTPError as exc:
        log["versions_error"] = f"{type(exc).__name__}: {exc}"[:200]
    for (celex, lang), cellar in REGULATION_VERSIONS.items():
        name = f"{celex}.xhtml" if lang == "eng" else f"{celex}.{lang}.xhtml"
        try:
            log["files"][name] = {
                "source": CELLAR + cellar,
                **download(
                    client,
                    CELLAR + cellar,
                    raw / name,
                    CAP_XHTML,
                    {"Accept": "application/xhtml+xml", "Accept-Language": lang},
                ),
            }
        except (httpx.HTTPError, TooLarge) as exc:
            log["files"][name] = {"source": CELLAR + cellar, "error": f"{type(exc).__name__}: {exc}"[:200]}
        time.sleep(pause_s)
    for ref, url in SCCS.items():
        name = ref.replace("/", "_") + ".pdf"
        try:
            log["files"][name] = {"source": url, **download(client, url, raw / name, CAP_PDF)}
        except (httpx.HTTPError, TooLarge) as exc:
            log["files"][name] = {"source": url, "error": f"{type(exc).__name__}: {exc}"[:200]}
        time.sleep(pause_s)
    return log


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--versions", action="store_true")
    args = ap.parse_args()
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=120, follow_redirects=True) as client:
        if args.versions:
            for v in list_versions(client):
                print(v["celex"], v["date"], v["cellar"])
            return
        log = fetch_all(client)
    EU.mkdir(parents=True, exist_ok=True)
    (EU / "fetched.json").write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8")
    for name, f in log["files"].items():
        print(name, f.get("bytes", f.get("error")))


if __name__ == "__main__":
    main()
