# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Classes of fault the third blind holdout showed, one test group per class (docs/DESIGN.md, "After the third blind
holdout"). Expectations are written from the regulation text quoted here, not from holdout items.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import lines

from pifdesk import checks as C
from pifdesk import producttype as pt
from pifdesk.desk import Desk
from pifdesk.resolve import CERTAIN, DOUBTFUL, NONE
from pifdesk.sources import synonyms as SY
from pifdesk.synth import generate as gen
from pifdesk.synth import names as synth_names

TODAY = "2026-11-01"


def check(desk: Desk, kind: str, rows: list[tuple[str, str, str]], label: str = "", date: str = TODAY, **fl: bool) -> Any:
    rest = Decimal(100) - sum(Decimal(p) for _, p, _ in rows)
    body = lines(("Aqua", str(rest), "solvente"), *rows)
    inci = ", ".join(t for t, _, _ in rows)
    return desk.checker.check(pt.Product(kind, **fl), body, label_it=f"Caso\nIngredienti: Aqua, {inci}\n{label}", date=date)


def found(rep: Any) -> set[tuple[str, str]]:
    return {(f.cls, f.entry) for f in rep.findings if f.cls != "info"}


# ── 1a. Art. 14: an Annex II prohibition with an Annex III exception ─────────────────────────────────────────────────
def test_exception_refs_reads_the_annex_and_the_entry() -> None:
    assert ("III", "14") in C.exception_refs("Hydroquinone (*) with the exception of entry 14 in Annex III")
    assert ("V", "") in C.exception_refs("Formaldehyde, except as listed in Annex V")
    assert C.exception_refs("Benzene") == []


def test_hydroquinone_outside_its_nail_exception_is_prohibited(desk: Desk) -> None:
    """II/1339 excepts III/14, which allows hydroquinone only in 'Artificial nail systems' (Art. 14(1)(b): 'within the
    restrictions laid down'). A face cream is outside, so the prohibition applies."""
    face = check(desk, "face_cream", [("Hydroquinone", "0.5", "antiossidante")])
    assert ("prohibited", "II/1339") in found(face)
    f = next(x for x in face.findings if x.cls == "prohibited")
    assert "III/14" in f.message and "fuori" in f.message
    assert not any(x.entry == "III/14" for x in face.findings)  # no limit for a use that is not allowed
    nail = check(desk, "nail_gel", [("Hydroquinone", "0.01", "stabilizzante")], professional=True)
    assert not any(x.cls == "prohibited" for x in nail.findings)


# ── 1b. over-limit cases that came back unknown or condition ─────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("kind", "name", "pct", "fn", "entry"),
    [
        ("face_cream", "Alpha-Arbutin", "3", "schiarente", "III/377"),
        ("hand_cream", "Kojic Acid", "2", "schiarente", "III/375"),
        ("face_cream", "Cetrimonium Chloride", "1", "antistatico", "III/286"),
        ("lipstick", "CI 45350", "8", "colorante", "IV/74"),
    ],
)
def test_over_limit_is_reported_as_over_limit(desk: Desk, kind: str, name: str, pct: str, fn: str, entry: str) -> None:
    assert ("over_limit", entry) in found(check(desk, kind, [(name, pct, fn)]))


def test_cetrimonium_row_in_the_slice_is_not_scoped(desk: Desk) -> None:
    """III/286: '… the sum of the individual concentrations of cetrimonium chloride and steartrimonium chloride': the
    conditions name several members, so they bind all of them."""
    e = desk.store.entry("III", "286", TODAY)
    assert e is not None and all(not c.get("substances") for c in e.conditions)


# ── 3. warnings: lead-ins, scope by concentration and age, joined lines ──────────────────────────────────────────────
def test_fluoride_children_wording_binds_only_above_its_range(desk: Desk) -> None:
    """III/31: 'For any toothpaste containing 0,1 to 0,15 % fluoride … unless already labelled as contra-indicated for
    children (e.g. "for adult use only")' the children wording is obligatory."""
    low = check(desk, "toothpaste", [("Sodium Fluoride", "0.1", "anticarie")], label="Contiene fluoruro di sodio.")
    assert not found(low)
    mid = check(desk, "toothpaste", [("Sodium Fluoride", "0.3", "anticarie")], label="Contiene fluoruro di sodio.")
    assert ("missing_warning", "III/31") in found(mid)
    adult = "Contiene fluoruro di sodio. Solo per adulti."
    assert not found(check(desk, "toothpaste", [("Sodium Fluoride", "0.3", "anticarie")], label=adult))


def test_lead_in_scope_reads_products_range_and_age(desk: Desk) -> None:
    g = C.IngredientResult(None, "Sodium Fluoride", Decimal("0.3"), Decimal("0.3"), ["anticarie"], ["Sodium Fluoride"])
    tooth = pt.Product("toothpaste")
    lead = "toothpaste containing between 0,1 and 0,15 % fluoride"
    assert C.lead_in_scope(lead, tooth, g, "") in (True, None)
    assert C.lead_in_scope(lead, pt.Product("face_cream"), g, "") is False
    unless = lead + " unless it is already labelled as contra-indicated for children"
    assert C.lead_in_scope(unless, tooth, g, "Solo per adulti") is False


def test_joined_lines_glue_a_split_warning() -> None:
    got = C.joined_lines("Contains sodium fluoride and\nchildren of 6 years")
    assert len(got) == 1 and "and children" in got[0][0]


def test_retinol_warning_lines_and_date(desk: Desk) -> None:
    label = "Contiene vitamina A. Tenere presente l'assunzione giornaliera complessiva prima di farne uso."
    assert not found(check(desk, "face_cream", [("Retinol", "0.1", "antiossidante")], label=label))
    missing = check(desk, "face_cream", [("Retinol", "0.1", "antiossidante")])
    assert ("missing_warning", "III/376") in found(missing)
    assert not found(check(desk, "face_cream", [("Retinol", "0.1", "antiossidante")], date="2025-06-01"))


def test_talc_powder_for_children_needs_its_warning(desk: Desk) -> None:
    """III/59 (a) 'Powdery products intended to be used for children under 3 years of age': 'Keep powder away from
    children's nose and mouth'."""
    rep = check(desk, "face_powder", [("Talc", "60", "assorbente")], children_u3=True)
    assert ("missing_warning", "III/59") in found(rep)


# ── 4. a row that applies after the product's date creates nothing ───────────────────────────────────────────────────
def test_new_rows_before_their_date_create_nothing(desk: Desk) -> None:
    assert not found(check(desk, "face_cream", [("Methyl Salicylate", "0.1", "profumo")], date="2026-03-01"))
    assert not found(check(desk, "face_cream", [("Kojic Acid", "2", "schiarente")], date="2024-12-01"))
    gel = check(desk, "shower_gel", [("Methyl Salicylate", "0.1", "profumo")], date="2026-09-01")
    assert ("over_limit", "III/324") in found(gel)


def test_bracketed_exceptions_are_read_per_alternative() -> None:
    text = (
        "Leave-on skin products (except face makeup, spray/aerosol body lotion, spray/aerosol deodorant and "
        "hydroalcoholic-based fragrances) and leave on hair products (except spray/aerosol products)"
    )
    assert pt.covers(text, pt.Product("face_cream")) is True
    assert pt.covers(text, pt.Product("eau_de_toilette")) is False
    assert pt.covers("Rinse-off skin products (except hand wash) and rinse-off hair products", pt.Product("shower_gel")) is True
    assert pt.top_level("a (b, c), d", re.compile(",")) == ["a (b, c)", "d"]


def test_other_products_is_not_used_after_an_unreadable_row() -> None:
    conds = [{"product_type": "Products for the blue moon", "max": "1 %"}, {"product_type": "Other products", "max": "2 %"}]
    c, unsure = C.match_condition(pt.Product("face_cream"), conds)
    assert c is None and unsure


# ── 2 + 5. synonyms by CAS go to a person; strict automatic names ────────────────────────────────────────────────────
def test_synonym_filter_keeps_names_not_codes_or_products() -> None:
    assert SY.keep("Butylphenyl methylpropional") and SY.keep("Quinol")
    for bad in ("80-54-6", "UNII-12345", "DTXSID1234567", "Kojic Acid 0.6%", "Brightening Kojic Acid Cream",
                "f inverted question mark-Arbutin", "T7540GJV69", "Oil", "EC 201-289-8"):  # fmt: skip
        assert not SY.keep(bad), bad


def test_synonyms_build_with_a_fake_pubchem(tmp_path: Path) -> None:
    (tmp_path / "regulation-x.json").write_text(
        json.dumps({"entries": [{"cas": ["80-54-6"], "members": [{"cas": ["1-1-1"]}]}]}), encoding="utf-8"
    )

    def answer(req: httpx.Request) -> httpx.Response:
        if "1-1-1" in str(req.url):
            return httpx.Response(404)
        syn = ["Lilial", "80-54-6", "Butylphenyl methylpropional", "Lilial 99% cream"]
        return httpx.Response(200, json={"InformationList": {"Information": [{"CID": 228987, "Synonym": syn}]}})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    assert SY.build(tmp_path, client=client, pause=0) == {"looked_up": 2, "found": 1, "not_found": 1}
    doc = json.loads((tmp_path / "synonyms.json").read_text(encoding="utf-8"))
    assert doc["by_cas"]["80-54-6"] == {"cid": 228987, "synonyms": ["Lilial", "Butylphenyl methylpropional"]}
    assert doc["by_cas"]["1-1-1"] is None and doc["retrieved"]
    assert SY.build(tmp_path, client=client, pause=0)["looked_up"] == 0  # cached


def test_add_synonyms_stores_pubchem_names_by_cas(desk: Desk) -> None:
    doc = {"by_cas": {"80-54-6": {"cid": 1, "synonyms": ["Zz Test Synonym Lilial"]}, "0-0-0": None}}
    from pifdesk.paths import EU
    from pifdesk.resolve import Resolver

    try:
        n = desk.store.add_synonyms(doc)
        assert n >= 1
        r = Resolver(desk.store).resolve("Zz Test Synonym Lilial")
        assert r.status == DOUBTFUL and "PubChem" in r.reason and r.candidates
    finally:  # the store is shared by the session: put the real PubChem layer back
        desk.store.add_synonyms(json.loads((EU / "synonyms.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("Hydroquinone", CERTAIN),
        ("2-(4-tert-Butylbenzyl)propionaldehyde", CERTAIN),  # the chemical name printed in II/1666
        ("bis(2-Ethylhexyl) phthalate", CERTAIN),
        ("Aqua", NONE),
        ("Glycerin", NONE),
        ("Oil", NONE),
        ("Estratto", NONE),
        ("salicilato di metile", DOUBTFUL),  # translated by rule, not printed
    ],
)
def test_strict_names(desk: Desk, text: str, status: str) -> None:
    assert desk.resolver.resolve(text).status == status


def test_a_generic_word_says_why_it_is_not_a_name(desk: Desk) -> None:
    oil = desk.resolver.resolve("Oil")
    assert oil.status == NONE and "generico" in oil.reason
    with_cas = desk.resolver.resolve("Salts", "69-72-7")  # a known CAS: a person picks, told the name says nothing
    assert with_cas.status == DOUBTFUL and "generico" in with_cas.reason


def test_bha_is_not_salicylic_acid(desk: Desk) -> None:
    r = desk.resolver.resolve("BHA")
    assert not (r.status == CERTAIN and r.name == "Salicylic Acid")


def test_generic_names_and_plausible_names() -> None:
    from pifdesk.store import plausible_name

    assert not plausible_name("Oil") and not plausible_name("Salts, racemic")
    assert plausible_name("Kojic Acid")


def test_name_set_has_the_round3_variants(desk: Desk) -> None:
    variants = {n["variant"] for n in synth_names.generate(desk.store, 7)}
    assert {"chemical_name", "inci_by_cas", "generic", "ordinary"} <= variants


def test_round3_extras_are_in_the_dev_set() -> None:
    texts = {ln["text"] for x in gen.EXTRAS for ln in [{"text": t} for t, _, _ in x["lines"]]}
    assert {"Hydroquinone", "Alpha-Arbutin", "Butylphenyl Methylpropional", "Talc"} <= texts


# ── 6. the subject of a question must be in the corpus ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "q",
    [
        "La FDA richiede la registrazione degli stabilimenti cosmetici?",
        "Quali requisiti chiede lo standard COSMOS per la certificazione biologica?",
        "Quanto guadagna in media un valutatore della sicurezza?",
        "Cosa prevede il regolamento (UE) 2017/745 sui dispositivi medici?",
        "What does the FDA require for cosmetic labels in the United States?",
        # the words of a definition the regulation gives, about a law it does not contain
        "Che cosa si intende per prodotto da sciacquare per la dogana?",
        "Che cosa significa prodotto da non sciacquare nel diritto tributario?",
    ],
)
def test_questions_outside_the_corpus_are_refused(desk: Desk, q: str) -> None:
    assert desk.answer(q).refused


@pytest.mark.parametrize(
    ("q", "src"),
    [
        ("In quali casi una sostanza CMR di categoria 2 può essere usata nei cosmetici?", "art15"),
        ("Cosa si intende per prodotto per le labbra?", "pre.e"),
        ("Cosa prevede il regolamento in caso di presenza involontaria di tracce di sostanze vietate?", "art17"),
        ("Per quanto tempo va conservato il fascicolo informativo?", "art11.1"),  # everyday name of the PIF
    ],
)
def test_answerable_questions_stay_answered(desk: Desk, q: str, src: str) -> None:
    a = desk.answer(q)
    assert not a.refused and src in a.sentences[0].citations[0].source


def test_subject_of_splits_named_things_and_content(desk: Desk) -> None:
    named, _content = desk.subject_of("Cosa richiede la FDA per il CPNP?")
    assert "fda" in named and "cpnp" in named
    assert desk.mentioned_words("Hydroquinone") is not None


def test_resolving_never_changes_the_index(desk: Desk) -> None:
    """A translated Italian name must not remove an ordinary ingredient from the name index in place."""
    before = {k: set(v) for k, v in desk.resolver.by_key.items()}
    desk.resolver.resolve("glicerina")
    desk.answer("Qual è il limite massimo di glicerina in una crema?")
    assert {k: set(v) for k, v in desk.resolver.by_key.items()} == before
    assert desk.resolver.resolve("Glycerin").status == NONE
