# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Ingestion on hand-made inputs (no network): the Cellar XHTML parser, the fetcher, the SCCS chunker, the slice; the
Terraform files (parsed, not applied: no terraform binary, no AWS account); the evaluation helpers."""

from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import Any

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from pifdesk import evals
from pifdesk.desk import Desk
from pifdesk.sources import eurlex, fetch, sccs
from pifdesk.sources import slice as slicer

ROOT = Path(__file__).resolve().parents[1]

XHTML = """<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>Consolidated TEXT: 32009R1223 — EN — 18.05.2026</title></head><body>
<p class="hd-modifiers">Amended by:</p>
<table><tr><td><p class="arrow"><a title="32021R0850">►M40</a></p></td><td><p class="title-fam-member-star"><a>COMMISSION REGULATION (EU) 2021/850 of 26 May 2021</a></p></td><td><p class="toc-1">L 188</p></td><td><p class="toc-2">44</p></td><td><p class="toc-2">28.5.2021</p></td></tr>
<tr><td><p class="arrow"><a title="32021R0850">►M40</a></p></td><td/></tr></table>
<div class="eli-subdivision" id="art_11"><p class="title-article-norm">Article 11</p><div class="eli-title"><p class="stitle-article-norm">Product information file</p></div>
<div class="norm"><span class="no-parag">1. </span><p class="norm">The file shall be kept for ten years.</p></div>
<div class="norm"><span class="no-parag">►C2 2. </span><p class="norm">It shall contain a description.</p></div></div>
<div class="eli-subdivision" id="art_3"><p class="title-article-norm">Article 3</p><p class="stitle-article-norm">Safety</p><p class="norm">A cosmetic product shall be safe.</p></div>
<p class="title-annex-1">ANNEX I</p><p class="title-gr-seq-level-1">PART A – <span>Safety information</span></p>
<p class="title-gr-seq-level-2">1. <span>Composition</span></p><p class="norm">Qualitative and quantitative composition.</p>
<p class="title-gr-seq-level-1">PART B – <span>Assessment</span></p><p class="title-gr-seq-level-2">1. Conclusion</p><p class="norm">Statement on safety.</p>
<p class="title-annex-1">Preamble to Annexes II to VI</p>
<div class="grid-container grid-list"><div class="list grid-list-column-1"><span>(a) </span></div><div class="grid-list-column-2"><p class="norm">'Rinse-off product' means a product removed after application.</p></div></div>
<p class="title-annex-1">ANNEX III</p>
<table>
<tr><td><p class="tbl-norm">Reference number</p></td><td><p>Chemical name/INN</p></td><td><p>Name of Common Ingredients Glossary</p></td><td><p>CAS number</p></td><td><p>EC number</p></td><td><p>Product type, body parts</p></td><td><p>Maximum concentration in ready for use preparation</p></td><td><p>Other</p></td><td><p>Wording of conditions of use and warnings</p></td></tr>
<tr><td colspan="9"><p class="modref"><a title="32021R0850: REPLACED">▼M40</a></p></td></tr>
<tr><td><p class="tbl-norm">98</p></td><td><p class="tbl-norm">Benzoic acid, 2-hydroxy- <a href="#E1">(<span>9</span>)</a></p></td><td><p>Salicylic acid</p></td><td><p>69-72-7</p></td><td><p>200-712-3</p></td>
<td><p>(a) Rinse-off hair products</p><p>(b) Other products</p></td><td><p>(a) 3,0 %</p><p>(b) 2,0 %</p></td><td><p>(a) (b)</p><p>Not to be used in oral products.</p></td><td><p>Not to be used for children under 3 years of age</p></td></tr>
<tr><td colspan="9"><p class="modref"><a title="32009R1223">▼B</a></p></td></tr>
<tr><td rowspan="3"><p>99</p></td><td rowspan="3"><p>Inorganic sulfites</p></td><td rowspan="3"><p class="normal"> </p></td><td rowspan="3"/><td rowspan="3"/><td><p>(a) Oxidative hair dye products</p></td><td><p>(a) 0,67 % (as free SO2)</p></td><td rowspan="3"><p>For purposes other than inhibiting micro-organisms</p></td><td rowspan="3"/></tr>
<tr><td colspan="9"><p class="modref"><a title="32013R0344">▼M1</a></p></td></tr>
<tr><td><p>(b) Hair straightening products</p></td><td><p>(b) 6,7 %</p></td></tr>
<tr><td><p>a</p></td><td><p>b</p></td></tr>
</table>
<p class="title-annex-1">ANNEX II</p>
<table><tr><td><p>Reference number</p></td><td><p>Chemical name/INN</p></td><td><p>CAS number</p></td><td><p>EC number</p></td></tr>
<tr><td><p>1731</p></td><td><p>diphenyl(2,4,6-trimethylbenzoyl)phosphine oxide; INCI: Trimethylbenzoyl Diphenylphosphine Oxide</p></td><td><p>75980-60-8</p></td><td><p>278-355-8</p></td></tr></table>
</body></html>"""


def write(tmp: Path, name: str, text: str) -> Path:
    p = tmp / name
    p.write_text(text, encoding="utf-8")
    return p


def test_parser_on_a_hand_made_consolidated_text(tmp_path: Path) -> None:
    p = eurlex.parse(write(tmp_path, "x.xhtml", XHTML))
    assert p.version_date == "2026-05-18"
    assert [(a.marker, a.celex, a.oj_date) for a in p.amendments] == [("M40", "32021R0850", "2021-05-28")]
    by = {(e.annex, e.ref): e for e in p.entries}
    sal = by[("III", "98")]
    assert sal.chemical_name == "Benzoic acid, 2-hydroxy-" and sal.marker == "M40" and sal.note == "REPLACED"
    assert [(c.label, c.product_type, c.max_text) for c in sal.conditions] == [
        ("a", "Rinse-off hair products", "3,0 %"),
        ("b", "Other products", "2,0 %"),
    ]
    assert all("oral" in c.other for c in sal.conditions) and sal.cas == ["69-72-7"] and sal.ec == ["200-712-3"]
    sulf = by[("III", "99")]
    assert [c.max_text for c in sulf.conditions] == ["0,67 % (as free SO2)", "6,7 %"]
    assert all(c.warning == "" for c in sulf.conditions)  # the rowspan does not leak across the ▼M1 row
    assert by[("II", "1731")].cas == ["75980-60-8"] and by[("II", "1731")].conditions == []
    pids = {x.pid: x for x in p.paragraphs}
    assert pids["art11.1"].where == "Art. 11(1)" and "art11.2" in pids and pids["art3"].text.startswith("Safety.")
    assert "annexI.A.1" in pids and "annexI.B.1" in pids and "pre.a" in pids
    assert p.skipped_rows >= 1
    assert json.loads(json.dumps(p.as_json()))["version_date"] == "2026-05-18"


@given(st.lists(st.sampled_from(["(a) x", "(b) y", "(a) (b)", "z", "a) p b) q", "c)"]), max_size=6))
def test_labelled_never_loses_text(paras: list[str]) -> None:
    out = eurlex.labelled(paras)
    joined = " ".join(out.values())
    for p in paras:
        for word in ("x", "y", "z", "p", "q"):
            if f" {word}" in f" {p}" and p.strip() not in ("(a) (b)", "c)"):
                assert word in joined


def test_dates_and_headers() -> None:
    assert eurlex.iso_date("of 4 April 2013") == "2013-04-04" and eurlex.iso_date("25.4.2013") == "2013-04-25"
    assert eurlex.iso_date("4 maggio 2026") == "2026-05-04" and eurlex.iso_date("none") == ""
    hm = eurlex.header_map(["Numero d'ordine", "Denominazione chimica", "Numero di Color Index", "Numero CAS", "Numero EC", "Colorazione",
                            "Tipo di prodotto", "Concentrazione massima", "Altre", "Testo relativo alle modalità d'impiego e avvertenze"])  # fmt: skip
    assert hm == {"ref": 0, "chem": 1, "inci": 2, "cas": 3, "ec": 4, "colour": 5, "pt": 6, "max": 7, "other": 8, "warn": 9}


def mock(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": fetch.USER_AGENT})


def test_fetch_records_sizes_caps_and_errors(tmp_path: Path) -> None:
    sparql = {"results": {"bindings": [
        {"celex": {"value": "02009R1223-20260518"}, "work": {"value": "http://x/cellar/abc"}},
        {"celex": {"value": "02009R1223-2026"}, "work": {"value": "bad"}},
        {"celex": {"value": "02009R1223-20240424"}, "work": {"value": "http://x/cellar/def"}},
    ]}}  # fmt: skip

    def handler(req: httpx.Request) -> httpx.Response:
        if "sparql" in str(req.url):
            return httpx.Response(200, json=sparql)
        if req.url.path.endswith(".pdf") and "223" in req.url.path:
            return httpx.Response(429)
        assert req.headers["user-agent"].startswith("pif-desk-build")
        return httpx.Response(200, content=b"<html/>" * 10)

    log = fetch.fetch_all(mock(handler), raw=tmp_path, pause_s=0)
    assert [v["date"] for v in log["versions"]] == ["2024-04-24", "2026-05-18"]
    files = log["files"]
    assert files["02009R1223-20260518.xhtml"]["bytes"] == 70 and not files["02009R1223-20260518.xhtml"]["cached"]
    assert "429" in files["SCCS_1601_18.pdf"]["error"]
    again = fetch.fetch_all(mock(handler), raw=tmp_path, pause_s=0)
    assert again["files"]["02009R1223-20260518.xhtml"]["cached"]
    with pytest.raises(fetch.TooLarge):
        fetch.download(mock(handler), "http://x/big", tmp_path / "big.bin", cap=10)
    assert not (tmp_path / "big.bin").exists() and not (tmp_path / "big.bin.part").exists()

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    offline = fetch.fetch_all(mock(down), raw=tmp_path / "empty", pause_s=0)
    assert "versions_error" in offline and all("error" in f for f in offline["files"].values())


def tiny_pdf(pages: list[list[str]]) -> bytes:
    """A minimal PDF with Helvetica text lines, enough for pypdf's text extraction."""
    objs: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for lines in pages:
        content = b"BT /F1 11 Tf 50 780 Td 14 TL " + b" ".join(b"(" + ln.encode("latin-1") + b") Tj T*" for ln in lines) + b" ET"
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        content_id = len(objs)
        objs.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>"
            % content_id
        )
        kids.append(len(objs))
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return out


def test_sccs_chunker_on_a_generated_pdf(tmp_path: Path) -> None:
    body = "The NOAEL of the substance was 75 mg/kg bw/day in the rat developmental study. " * 4
    pdf = tiny_pdf([
        ["SCCS/9999/26", "Final Opinion", "TABLE OF CONTENTS", "1. Abstract ..... 3"],
        ["SCCS/9999/26", "Final Opinion", "Opinion on testine", "____", "4", "ACKNOWLEDGMENTS Dr A. Rossi Dr B. Bianchi", " ", body, " ", "short", " ", body * 4],
    ])  # fmt: skip
    path = tmp_path / "op.pdf"
    path.write_bytes(pdf)
    paras = sccs.paragraphs(path, "SCCS/9999/26")
    assert paras and all(p.page == 2 for p in paras) and all("Rossi" not in p.text for p in paras)
    assert paras[0].pid == "SCCS/9999/26§1" and "NOAEL" in paras[0].text
    assert all(len(p.text) <= sccs.MAX_LEN for p in paras)
    assert sccs.split_long("a" * 10) == ["a" * 10]
    assert sccs.about_people("Contact: name@example.org")


def test_slice_build_on_fixture_documents(tmp_path: Path) -> None:
    raw, out = tmp_path / "raw", tmp_path / "eu"
    raw.mkdir()
    out.mkdir()
    old = XHTML.replace("18.05.2026", "24.04.2024").replace("3,0 %", "2,5 %")
    write(raw, "02009R1223-20240424.xhtml", old)
    write(raw, "02009R1223-20260518.xhtml", XHTML)
    write(
        raw,
        "02009R1223-20260518.ita.xhtml",
        XHTML.replace("Not to be used for children under 3 years of age", "Da non usare per i bambini al di sotto di 3 anni"),
    )
    (raw / "SCCS_9999_26.pdf").write_bytes(tiny_pdf([["SCCS/9999/26", "x", "The NOAEL was 75 mg/kg bw/day in rats. " * 8]]))
    cfg = {"versions": ["02009R1223-20240424", "02009R1223-20260518"], "annexes_full": ["III"], "annex_II_refs": [], "annex_II_cas": [],
           "articles": ["art11"], "sccs": {"SCCS/9999/26": {"substance": "Testine", "cas": [], "title": "t", "url": "u"},
                                          "SCCS/0000/00": {"substance": "None", "cas": [], "title": "t", "url": "u"}}}  # fmt: skip
    (out / "slice-config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def titles(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": {
                    "bindings": [
                        {
                            "celex": {"value": "32021R0850"},
                            "title": {
                                "value": "Commission Regulation ... substances classified as carcinogenic, mutagenic or toxic for reproduction"
                            },
                        }
                    ]
                }
            },
        )

    summary = slicer.build(raw, out, client=mock(titles))
    assert summary["02009R1223-20260518"]["entries"] == 2  # Annex III in full; the Annex II entry is the same in both versions
    new = json.loads((out / "regulation-02009R1223-20260518.json").read_text(encoding="utf-8"))
    sal = next(e for e in new["entries"] if e["ref"] == "98")
    assert sal["it_aligned"] and sal["conditions"][0]["warning_it"] == "Da non usare per i bambini al di sotto di 3 anni"
    assert new["amendments"][0]["cmr"] and [p["pid"] for p in new["paragraphs"]][:2] == ["art11.1", "art11.2"]
    assert (
        summary["SCCS/0000/00"] == "not fetched"
        and json.loads((out / "sccs.json").read_text(encoding="utf-8"))[0]["ref"] == "SCCS/9999/26"
    )
    assert slicer.keep_paragraph("pre.a", set()) and not slicer.keep_paragraph("art99.1", {"art11"})


# ── deploy ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def unq(x: Any) -> Any:
    if isinstance(x, dict):
        return {k.strip('"'): unq(v) for k, v in x.items()}
    if isinstance(x, list):
        return [unq(v) for v in x]
    return x.strip('"') if isinstance(x, str) else x


def test_terraform_parses_and_keeps_the_container_locked_down() -> None:
    hcl2 = pytest.importorskip("hcl2")
    docs = {p.name: unq(hcl2.loads(p.read_text(encoding="utf-8"))) for p in (ROOT / "deploy" / "aws").glob("*.tf")}
    assert set(docs) == {"main.tf", "variables.tf", "outputs.tf"}
    res: dict[str, dict[str, Any]] = {}
    for block in docs["main.tf"]["resource"]:
        for rtype, named in block.items():
            for name, body in named.items():
                res[f"{rtype}.{name}"] = body
    td = res["aws_ecs_task_definition.app"]
    cdef = td["container_definitions"]
    assert 'user = "10001"' in cdef and "readonlyRootFilesystem = true" in cdef and 'containerPath = "/tmp"' in cdef
    assert td["requires_compatibilities"] == ["FARGATE"] and td["network_mode"] == "awsvpc"
    pab = res["aws_s3_bucket_public_access_block.documents"]
    assert all(
        pab[k] is True for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
    )
    assert res["aws_ecr_repository.app"]["image_tag_mutability"] == "IMMUTABLE"
    assert res["aws_lb.app"]["drop_invalid_header_fields"] is True
    task_in = res["aws_security_group.task"]["ingress"]
    assert "cidr_blocks" not in (task_in[0] if isinstance(task_in, list) else task_in)  # only from the load balancer
    variables = {k for block in docs["variables.tf"]["variable"] for k in block}
    assert {"image", "region", "certificate_arn"} <= variables
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001" in dockerfile and "PIF_MODEL_CALLS" not in dockerfile.replace("PIF_MODEL_CALLS=0", "")


# ── evaluation helpers ─────────────────────────────────────────────────────────────────────────────────────────────


def test_wilson_pr_and_strip_timing() -> None:
    assert evals.wilson(0, 0) is None
    lo, hi = evals.wilson(55, 55)  # type: ignore[misc]
    assert 0.93 < lo < 0.94 and hi == 1.0
    assert evals.pr(1, 1, 0)["precision"] == 0.5 and evals.pr(0, 0, 0)["recall"] is None
    assert evals.strip_timing({"a": 1, "ms": 3, "latency": {}, "b": [{"total_s": 1, "c": 2}]}) == {"a": 1, "b": [{"c": 2}]}
    assert (
        evals.source_ok("it:art11.1", ["art11"])
        and evals.source_ok("SCCS/1601/18§4", ["SCCS/1601/18"])
        and not evals.source_ok("V/2", ["V/29"])
    )


def test_score_an_outside_folder(desk: Desk, tmp_path: Path) -> None:
    folder = tmp_path / "holdout"
    folder.mkdir()
    products = [
        {"name": "H1", "kind": "face_cream", "lines": [{"text": "Aqua", "pct": "98.8"}, {"text": "Phenoxyethanol", "pct": "1.2", "function": "conservante"}],
         "truth": [{"cls": "over_limit", "text": "Phenoxyethanol"}], "true_pct": {"Aqua": "98.8", "Phenoxyethanol": "1.2"}, "inci_label": "Aqua, Phenoxyethanol"},
        {"name": "H2", "kind": "shampoo", "lines": [{"text": "Aqua", "pct": "100"}], "truth": [], "true_pct": {"Aqua": "100"}, "inci_label": "Aqua"},
    ]  # fmt: skip
    (folder / "products.json").write_text(json.dumps(products), encoding="utf-8")
    (folder / "names.json").write_text(
        json.dumps([{"text": "Fenossietanolo", "cas": "", "expect_cas": "122-99-6", "variant": "outside"}]), encoding="utf-8"
    )
    (folder / "qa.json").write_text(
        json.dumps([{"id": "x", "question": "Per quanto tempo va conservato il PIF?", "expect": ["art11.1"]}]), encoding="utf-8"
    )
    res = evals.score_folder(desk, folder)
    assert res["checks"]["micro"]["rules"]["tp"] == 1 and res["checks"]["micro"]["rules"]["fp"] == 0
    assert res["label"]["contained"] == 3 and res["resolution"]["rules"]["auto_right"] == 1 and res["qa"]["answerable"] == 1


def test_committed_results_are_reproducible_from_committed_cassettes(desk: Desk) -> None:
    latest = ROOT / "evals" / "results" / "latest.json"
    if not latest.exists():
        pytest.skip("evals not run in this checkout")
    fresh = evals.run_all(desk)
    assert evals.strip_timing(fresh) == evals.strip_timing(json.loads(latest.read_text(encoding="utf-8")))


def test_crc32_is_the_ngram_hash() -> None:
    from pifdesk.retrieval import DIM, ngram_vector

    v = ngram_vector("abc")
    assert set(v) == {zlib.crc32(b" ab") % DIM, zlib.crc32(b"abc") % DIM, zlib.crc32(b"bc ") % DIM, zlib.crc32(b" abc") % DIM,
                      zlib.crc32(b"abc ") % DIM, zlib.crc32(b" abc ") % DIM}  # fmt: skip
