# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Ingestion checked against the primary text, entry by entry, and structurally over every entry.

The per-entry expectations below are copied by hand from the consolidated text 02009R1223-20260518 (Cellar), not
from the parser's output. The structural audit runs over EVERY entry the parser read from the full text (2 382 in
2026), not only the loaded slice: each reference once, lettered conditions in order, every limit read or flagged.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from pifdesk import producttype as pt
from pifdesk.sources import eurlex
from pifdesk.sources.slice import merge_italian
from pifdesk.units import limit_in_other, parse_limit

ROOT = Path(__file__).resolve().parents[1]
EU = ROOT / "data" / "eu"


def doc(version: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((EU / f"regulation-{version}.json").read_text(encoding="utf-8"))
    return out


@pytest.fixture(scope="module")
def d2026() -> dict[str, Any]:
    return doc("02009R1223-20260518")


def entry(d: dict[str, Any], annex: str, ref: str) -> dict[str, Any]:
    found = [e for e in d["entries"] if e["annex"] == annex and e["ref"] == ref]
    assert len(found) == 1, f"{annex}/{ref}: {len(found)} entries"
    return found[0]


def conds(e: dict[str, Any]) -> dict[str, dict[str, str]]:
    return {c["label"]: c for c in e["conditions"]}


# ── structural, over the whole text ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("version", ["02009R1223-20240424", "02009R1223-20260518"])
def test_structural_audit_over_every_entry(version: str) -> None:
    a = doc(version)["audit"]
    assert a["duplicate_refs"] == []  # each reference once (no merged or repeated rows)
    assert a["condition_order_breaks"] == []  # (a), (b), (c) in order within every entry
    # every limit is read; what is not is a 'Moved or deleted' row with no limit to read
    assert a["limits_not_readable"] and all(x.endswith("Moved or deleted") for x in a["limits_not_readable"])
    assert sum(a["entries_by_annex"].values()) > 2300 and a["entries_by_annex"]["II"] > 1700


def test_italian_text_aligned_except_known(d2026: dict[str, Any]) -> None:
    # III/287 has another structure in the Italian consolidated text: the English wording is used, and it is shown
    assert d2026["audit"]["italian_not_aligned"] == ["III/287"]


def test_every_loaded_limit_is_parsed_or_flagged(d2026: dict[str, Any]) -> None:
    for e in d2026["entries"]:
        for c in e["conditions"]:
            mx = c["max_text"]
            if mx.strip() and any(ch.isdigit() for ch in mx) and "%" in mx:
                assert parse_limit(mx) is not None, f"{e['annex']}/{e['ref']}({c['label']}): {mx!r}"


# ── entry by entry, against the primary text ─────────────────────────────────────────────────────────────────────


def test_boric_acid_is_annex_ii_not_iii(d2026: dict[str, Any]) -> None:
    """III/1 (boric acid, borates) was deleted (▼M32) and the substances moved to Annex II (1395 ff.)."""
    assert not [e for e in d2026["entries"] if e["annex"] == "III" and e["ref"] == "1"]
    assert "10043-35-3" in entry(d2026, "II", "1395")["cas"]


def test_resorcinol_iii_22(d2026: dict[str, Any]) -> None:
    """III/22 carries its own ►M4 marker in the reference cell; (a) and (b) share 'For (a) and (b): … 1,25 %'."""
    e = entry(d2026, "III", "22")
    c = conds(e)
    assert e["inci"] == "Resorcinol" and e["marker"] == "M4" and set(c) == {"a", "b", "c"}
    assert c["c"]["product_type"] == "Hair lotions and shampoos" and c["c"]["max_text"] == "0,5 %"
    for k in ("a", "b"):
        assert limit_in_other(c[k]["other"])[0] == Decimal("1.25")
    assert "professional" in c["b"]["other"].lower() and "eyelashes" in c["b"]["product_type"].lower()


def test_p_phenylenediamine_iii_8a(d2026: dict[str, Any]) -> None:
    """III/8a letters its conditions only in 'Other' ((a) General use, (b) Professional use); the 2 % limit is
    'For (a) and (b): after mixing … applied to hair … calculated as free base'."""
    c = conds(entry(d2026, "III", "8a"))
    assert set(c) == {"a", "b"}
    for k in ("a", "b"):
        value, words = limit_in_other(c[k]["other"])
        assert value == Decimal("2") and "free base" in words
        assert "mixing ratio" in c[k]["warning"].lower()
    assert c["a"]["other"].startswith("General use") and c["b"]["other"].startswith("Professional use")
    assert c["a"]["warning_it"] and c["b"]["warning_it"]  # the Italian '8 a' row is matched to '8a'


def test_dihydroxyacetone_iii_322_not_merged_into_321(d2026: dict[str, Any]) -> None:
    tio2, dha = entry(d2026, "III", "321"), entry(d2026, "III", "322")
    assert dha["inci"] == "Dihydroxyacetone" and dha["cas"] == ["96-26-4"]
    assert [(k, v["max_text"]) for k, v in conds(dha).items()] == [("a", "6,25 %"), ("b", "10 %")]
    assert "96-26-4" not in tio2["cas"] and len(tio2["conditions"]) == 3


def test_thioglycolic_acid_iii_2a_roman_subitems(d2026: dict[str, Any]) -> None:
    c = conds(entry(d2026, "III", "2a"))
    assert set(c) == {"a", "b", "c", "d"}  # (i)/(ii) are sub-items of (a), not conditions
    assert c["a"]["max_text"].startswith("[i] 8 %") and "[ii] 11 %" in c["a"]["max_text"]
    assert c["b"]["max_text"] == "5 %" and c["c"]["max_text"] == "2 %"


def test_bromochlorophene_v_37(d2026: dict[str, Any]) -> None:
    e = entry(d2026, "V", "37")
    assert e["inci"] == "Bromochlorophene" and [c["max_text"] for c in e["conditions"]] == ["0,1 %"]


def test_ipbc_v_56(d2026: dict[str, Any]) -> None:
    c = conds(entry(d2026, "V", "56"))
    assert [parse_limit(c[k]["max_text"]) for k in ("a", "b", "c")] == [Decimal("0.02"), Decimal("0.01"), Decimal("0.0075")]
    assert all("oral and lip" in c[k]["other"] for k in ("a", "b", "c"))
    assert any(pt.violates(r, pt.Product("body_lotion")) for r in pt.restrictions(c["b"]["other"]))


def test_aluminium_iii_381_for_q_only(d2026: dict[str, Any]) -> None:
    """'For (q): Not to be used in sunscreen products …' belongs to (q) alone."""
    c = conds(entry(d2026, "III", "381"))
    assert "sunscreen" in c["q"]["other"].lower() and not c["a"]["other"] and not c["r"]["other"]


def test_titanium_dioxide_iii_321_restriction_across_lines(d2026: dict[str, Any]) -> None:
    other = conds(entry(d2026, "III", "321"))["c"]["other"]
    assert any(pt.violates(r, pt.Product("face_cream", spray=True)) for r in pt.restrictions(other))


def test_benzophenone_3_vi_4_shared_other(d2026: dict[str, Any]) -> None:
    c = conds(entry(d2026, "VI", "4"))
    assert c["a"]["other"].startswith("Not more than 0,5 %") and c["b"]["other"].startswith("Not more than 0,5 %")
    assert c["c"]["other"] == "" and c["c"]["max_text"] == "0,5 %"


# ── the classes of defect on hand-made rows ──────────────────────────────────────────────────────────────────────


def test_labelled_shared_prefix_and_latin_refs() -> None:
    assert eurlex.labelled(["(a) General use", "(b) Professional use", "For (a) and (b): limit 2 %"]) == {
        "a": "General use\nlimit 2 %",
        "b": "Professional use\nlimit 2 %",
    }
    assert eurlex.labelled(["For (a) (b):", "text", "(c) other"]) == {"a": "text", "b": "text", "c": "other"}
    assert eurlex.labelled(["Per a) e b): testo"]) == {"a": "testo", "b": "testo"}
    assert eurlex.labelled(["a) i) 8 % ii) 11 %", "b) 5 %"]) == {"a": "[i] 8 % [ii] 11 %", "b": "5 %"}
    assert [eurlex.latin_suffix(x) for x in ("8 bis", "23 ter", "8 a", "151 a", "12", "b")] == [
        "8a",
        "23b",
        "8a",
        "151a",
        "12",
        "b",
    ]


def test_letters_only_in_other_and_merged_parts() -> None:
    # III/8a layout: no letter in product type or maximum; the letters come from 'Other' and the warnings
    cs = eurlex.conditions_from(["Hair dye"], [], ["(a) General use", "(b) Professional use"], ["(a) warn A", "(b) warn B"])
    assert [(c.label, c.other, c.warning) for c in cs] == [("a", "General use", "warn A"), ("b", "Professional use", "warn B")]
    merged = eurlex.merge_letters(
        [eurlex.Condition("a", "pt", "", "General use", "w"), eurlex.Condition("a", "pt", "", "limit 2 %", "w")]
    )
    assert [(c.label, c.other, c.warning) for c in merged] == [("a", "General use\nlimit 2 %", "w")]
    plain = [eurlex.Condition("", "x", "1 %", "", ""), eurlex.Condition("", "y", "2 %", "", "")]
    assert eurlex.merge_letters(plain) == plain  # unlettered rows stay separate conditions


def test_merge_italian_rejects_other_structures() -> None:
    en = eurlex.Entry("III", "9", "c", "X", ["1-1-1"], [], [eurlex.Condition("a", "", "1 %", "", "")], "B", "", "")
    it_same = eurlex.Entry("III", "9", "c", "X", ["1-1-1"], [], [eurlex.Condition("a", "it", "1 %", "", "avv")], "B", "", "")
    it_other = eurlex.Entry("III", "9", "c", "X", ["1-1-1"], [], [], "B", "", "")
    assert merge_italian([en], [it_same])[0]["it_aligned"] is True
    assert merge_italian([en], [it_other])[0]["it_aligned"] is False


HEAD = (
    "<tr><td><p>Reference number</p></td><td><p>Chemical name/INN</p></td><td><p>Name of Common Ingredients Glossary</p></td>"
    "<td><p>CAS number</p></td><td><p>EC number</p></td><td><p>Product type, body parts</p></td>"
    "<td><p>Maximum concentration in ready for use preparation</p></td><td><p>Other</p></td>"
    "<td><p>Wording of conditions of use and warnings</p></td></tr>"
)
M4 = '<a href="./../../../legal-content/EN/AUTO/?uri=celex:32013R0344" title="32013R0344: REPLACED">►M4</a>'


def annex_iii(rows: str, ref8a: str = "8a") -> str:
    """The classes of layout that were misread, in the shape of the consolidated text (hand-made, not copied)."""
    body = f"""
<tr><td colspan="9"><p class="modref"><a title="32009R1223">▼B</a></p></td></tr>
<tr><td rowspan="2"><p>{ref8a}</p></td><td rowspan="2"><p>p-Phenylenediamine and its salts</p></td><td rowspan="2"><p>p-Phenylenediamine</p></td>
<td rowspan="2"><p>106-50-3</p></td><td rowspan="2"><p>203-404-7</p></td><td rowspan="2"><p>Hair dye substance in oxidative hair dye products</p></td>
<td rowspan="2"/><td><p>(a) General use</p></td><td><p>(a) To be printed on the label: The mixing ratio.</p></td></tr>
<tr><td><p>(b) Professional use</p><p>For (a) and (b): After mixing under oxidative conditions the maximum concentration applied to hair must not exceed 2 % calculated as free base</p></td>
<td><p>(b) For professional use only.</p></td></tr>
<tr><td><p>{M4} 22</p></td><td><p>Resorcinol</p></td><td><p>Resorcinol</p></td><td><p>108-46-3</p></td><td><p>203-585-2</p></td>
<td><p>(a) Hair dye substance in oxidative hair dye products</p><p>(b) Hair lotions and shampoos</p></td><td><p>(b) 0,5 %</p></td>
<td><p>(a) After mixing the maximum concentration applied to hair must not exceed 1,25 %</p></td><td><p>(b) Contains resorcinol.</p></td></tr>
<tr><td rowspan="3"><p>321</p></td><td rowspan="3"><p>Titanium dioxide</p></td><td rowspan="3"><p>Titanium Dioxide</p></td><td rowspan="3"><p>13463-67-7</p></td>
<td rowspan="3"/><td><p>(a) Face products in loose powder form</p></td><td><p>(a) 25 %</p></td><td rowspan="3"><p>Only in the pigmentary form</p></td><td rowspan="3"/></tr>
<tr><td><p>(b) Other products</p></td><td><p>(b) 25 %</p></td></tr>
<tr><td><p>322</p></td><td><p>Dihydroxyacetone</p></td><td><p>Dihydroxyacetone</p></td><td><p>96-26-4</p></td><td><p>202-494-5</p></td>
<td><p>Self-tanning products</p></td><td><p>10 %</p></td><td/><td/></tr>
<tr><td rowspan="2"><p>229</p></td><td rowspan="2"><p>Dye X</p></td><td rowspan="2"><p>Dye X</p></td><td rowspan="2"><p>1-1-1</p></td><td rowspan="2"/>
<td><p>(a) Hair dye substance in oxidative hair dye products</p></td><td/>
<td><p>For (a) and (b): After mixing the maximum concentration applied to hair must not exceed 1,0 %</p></td><td/></tr>
<tr><td><p>(b) Products intended for colouring eyelashes</p></td><td/>
<td><p>(b) For professional use only.</p></td><td/></tr>
<tr><td><p>2a</p></td><td><p>Thioglycolic acid</p></td><td><p>Thioglycolic Acid</p></td><td><p>68-11-1</p></td><td><p>200-677-4</p></td>
<td><p>(a) Hair waving products</p><p>(b) Depilatories</p></td><td><p>(a) (i) 8 % (ii) 11 %</p><p>(b) 5 %</p></td><td/><td/></tr>
{rows}"""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>Consolidated TEXT: '
        f'32009R1223 — EN — 18.05.2026</title></head><body><p class="title-annex-1">ANNEX III</p><table>{HEAD}{body}</table></body></html>'
    )


def test_misread_layouts_on_a_hand_made_table(tmp_path: Path) -> None:
    path = tmp_path / "t.xhtml"
    path.write_text(annex_iii(""), encoding="utf-8")
    by = {e.ref: e for e in eurlex.parse(path).entries}
    assert set(by) == {"8a", "22", "321", "322", "2a", "229"}  # 322 is not merged into 321; 22 is found despite its ►M4
    ppd = {c.label: c for c in by["8a"].conditions}
    assert set(ppd) == {"a", "b"} and all(limit_in_other(c.other)[0] == Decimal("2") for c in ppd.values())
    assert ppd["a"].other.startswith("General use") and "mixing ratio" in ppd["a"].warning
    assert "professional" in ppd["b"].warning.lower()
    assert by["22"].marker == "M4" and by["22"].chemical_name == "Resorcinol"
    dha = by["322"]
    assert dha.cas == ["96-26-4"] and [(c.max_text, c.other) for c in dha.conditions] == [("10 %", "")]
    assert [c.label for c in by["321"].conditions] == ["a", "b"]
    dye = {c.label: c for c in by["229"].conditions}  # 'For (a) and (b)' written in the row of (a) reaches (b)
    assert set(dye) == {"a", "b"} and limit_in_other(dye["b"].other)[0] == Decimal("1.0") and "professional" in dye["b"].other
    tga = {c.label: c for c in by["2a"].conditions}
    assert set(tga) == {"a", "b"} and tga["a"].max_text == "[i] 8 % [ii] 11 %"
    assert eurlex.audit(list(by.values()))["duplicate_refs"] == []
    # the Italian text numbers the inserted entry '8 a' (or '8 bis'): it is the same entry
    for ref in ("8 a", "8 bis"):
        path.write_text(annex_iii("", ref8a=ref), encoding="utf-8")
        assert "8a" in {e.ref for e in eurlex.parse(path).entries}
