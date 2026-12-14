# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Classes of fault the second blind holdout showed, one test group per class (README, "Results").

Footnote dates and scopes, rows the parser merged, conversions only from primary data, names less specific than the
annex name, and questions the sources cannot answer. Expectations are written from the primary text quoted here.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import lines

from pifdesk import checks as C
from pifdesk import producttype as pt
from pifdesk.desk import Desk, aspects_of
from pifdesk.sources import eurlex as E
from pifdesk.sources.slice import merge_italian, partition, scope_mismatch
from pifdesk.store import EntryView, applicable, less_specific


def view(valid_from: str, valid_to: str | None = None, applies: dict[str, str] | None = None) -> EntryView:
    return EntryView(1, "II", "1730", valid_from, valid_to, "", "", "", {"applies": applies or {}})


# ── 1. application dates in footnotes ────────────────────────────────────────────────────────────────────────────────


def test_transition_reads_placed_and_available_dates() -> None:
    note = (
        "From 1 May 2025, cosmetic products containing that substance shall not be placed on the Union market. "
        "From 1 May 2026, cosmetic products containing that substance shall not be made available on the Union market."
    )
    assert E.transition(note) == {"placed_from": "2025-05-01", "available_from": "2026-05-01"}


def test_transition_until_means_the_next_day() -> None:
    note = (
        "may be placed on the Union market until 31 December 2026 and made available on the Union market until 31 December 2027."
    )
    assert E.transition(note) == {"placed_from": "2027-01-01", "available_from": "2028-01-01"}
    assert E.transition("For use as a preservative see Annex V, No 3.") == {}


def test_applicable_waits_for_the_footnote_date() -> None:
    old, new = view("2024-04-24", "2026-05-18"), view("2026-05-18", None, {"placed_from": "2027-01-01"})
    assert applicable([old, new], "2026-11-01") is old  # the 2026 text, but its rule applies only from 2027
    assert applicable([old, new], "2027-01-01") is new


def test_applicable_brings_a_footnote_date_forward_between_versions() -> None:
    only = view("2024-04-24", None, {"placed_from": "2025-05-01"})
    assert applicable([only], "2025-03-01") is None  # not yet prohibited
    assert applicable([only], "2025-06-01") is only


def test_applicable_ignores_an_old_date_repeated_in_a_later_version() -> None:
    first, second = view("2024-04-24", "2026-05-18"), view("2026-05-18", None, {"placed_from": "2020-01-01"})
    assert applicable([first, second], "2026-06-01") is second
    assert second.applies_from == "2026-05-18"


@pytest.mark.parametrize(
    ("kind", "date", "line", "want"),
    [
        ("sunscreen", "2025-03-01", ("4-Methylbenzylidene Camphor", "3", "filtro UV"), set()),
        ("sunscreen", "2025-06-01", ("4-Methylbenzylidene Camphor", "3", "filtro UV"), {"prohibited"}),
        ("face_cream", "2026-11-01", ("Benzyl Salicylate", "1", "profumo"), set()),
    ],
)
def test_product_date_against_footnote_dates(
    desk: Desk, kind: str, date: str, line: tuple[str, str, str], want: set[str]
) -> None:
    rep = desk.checker.check(pt.Product(kind), lines(("Aqua", str(100 - Decimal(line[1])), "solvente"), line), date=date)
    assert {f.cls for f in rep.findings if f.cls in ("prohibited", "over_limit")} == want


# ── 2. warning scope: footnotes, editorial text, typos ───────────────────────────────────────────────────────────────


def g(lo: str = "1", hi: str = "1", functions: tuple[str, ...] = ()) -> Any:
    return SimpleNamespace(lo=Decimal(lo), hi=Decimal(hi), functions=list(functions))


def test_note_scope_children() -> None:
    note = "Solely for products which might be used for children under 3 years of age."
    assert C.note_scope(note, pt.Product("shampoo"), g()) is False
    assert C.note_scope(note, pt.Product("shampoo", children_u3=True), g()) is True
    prolonged = note[:-1] + " and which remain in prolonged contact with the skin."
    assert C.note_scope(prolonged, pt.Product("shampoo", children_u3=True), g()) is False  # rinse-off
    assert C.note_scope(prolonged, pt.Product("body_lotion", children_u3=True), g()) is True


def test_note_scope_concentration_threshold() -> None:
    note = "Only if the concentration exceeds 0,05 %."
    assert C.note_scope(note, pt.Product("face_cream"), g("0.1", "0.1")) is True
    assert C.note_scope(note, pt.Product("face_cream"), g("0.01", "0.01")) is False
    assert C.note_scope(note, pt.Product("face_cream"), g("0.01", "0.1")) is None


def test_note_scope_product_protection_is_undecidable() -> None:
    note = "Not required if the concentration is 0,5 % or less and when it is used only for product protection purposes."
    assert C.note_scope(note, pt.Product("face_cream"), g("0.3", "0.3")) is None
    assert C.note_scope(note, pt.Product("face_cream"), g("0.3", "0.3", ("protezione del prodotto",))) is False
    assert C.note_scope(note, pt.Product("face_cream"), g("1", "1")) is True


def test_editorial_text_is_not_a_warning() -> None:
    assert C.clean_line("Da stampare sull'etichetta: Contiene fluoruro") == "Contiene fluoruro"
    assert C.clean_line("A decorrere dal 3 marzo 2018 Da non usare per i bambini") == "Da non usare per i bambini"
    assert C.split_warnings("Da stampare sull'etichetta:\nEvitare il contatto con gli occhi") == [
        "Evitare il contatto con gli occhi"
    ]


def test_a_typo_in_the_official_text_still_matches() -> None:
    assert C.label_has("Evitare il contatto con gli occhi", "Evitare il contatto con gli occhie")
    assert not C.label_has("Evitare il contatto con la pelle", "Evitare il contatto con gli occhi")


def test_salicylic_warning_only_for_children_products(desk: Desk) -> None:
    rows = (("Aqua", "98.5", "solvente"), ("Salicylic Acid", "1.5", "antiforfora"))
    adult = desk.checker.check(pt.Product("shampoo"), lines(*rows), label_it="Shampoo", date="2026-11-01")
    assert not [f for f in adult.findings if f.cls == "missing_warning"]
    child = desk.checker.check(pt.Product("shampoo", children_u3=True), lines(*rows), label_it="Shampoo", date="2026-11-01")
    assert [f for f in child.findings if f.cls == "missing_warning"]


# ── 3. merged rows: ranges, inline labels, sub-items, scope check ────────────────────────────────────────────────────


def test_range_of_labels_applies_to_every_letter() -> None:
    got = E.labelled(["(a) to (e):", "Not to be used in oral products"])
    assert sorted(got) == list("abcde") and set(got.values()) == {"Not to be used in oral products"}
    got_it = E.labelled(["da a) a e):", "Da non usare nei prodotti per il cavo orale"])
    assert sorted(got_it) == list("abcde")


def test_inline_label_run_after_a_full_stop() -> None:
    got = E.labelled(["Indossare guanti immediatamente. a), c), d) Portare guanti adeguati"])
    assert got == {"*": "Indossare guanti immediatamente.", "a": "Portare guanti adeguati", "c": "Portare guanti adeguati",
                   "d": "Portare guanti adeguati"}  # fmt: skip
    assert E.label_runs("See point (a) of the annex") == []  # a label quoted inside a sentence is not a row


def test_sub_items_are_kept_as_line_prefixes() -> None:
    got = E.labelled(["(a)(i) General use 6 %", "(a)(ii) Professional use 12 %"])
    assert got == {"a": "[i] General use 6 %\n[ii] Professional use 12 %"}
    assert C.only_sub(got["a"], "ii") == "Professional use 12 %"


def test_partition_tells_a_copied_qualifier() -> None:
    # English: the exclusion on row (e) only; Italian: copied to every row -> different partitions
    assert partition(["", "", "", "", "eyes"]) != partition(["occhi"] * 5)
    assert partition(["x", "x", "y"]) == [0, 0, 1]


def test_iii_297_oral_exclusion_on_every_row(desk: Desk) -> None:
    rep = desk.checker.check(pt.Product("toothpaste"), lines(("Aqua", "98", "solvente"), ("Ethoxydiglycol", "2", "solvente")),
                             date="2026-11-01")  # fmt: skip
    assert "condition" in {f.cls for f in rep.findings}


# ── 4. unknown: conversions only from primary data ───────────────────────────────────────────────────────────────────


def test_conversions_come_from_the_stored_molecular_weights() -> None:
    conv = C.load_conversions()
    assert conv[("sodiumfluoride", "f")] == Decimal("0.4525")  # 18.998 / 41.988 (PubChem)
    assert all(Decimal(0) < v < Decimal(1) for v in conv.values())


def test_no_factor_means_unknown(desk: Desk) -> None:
    rep = desk.checker.check(pt.Product("body_lotion"), lines(("Aqua", "99.9", "solvente"), ("Retinyl Palmitate", "0.1", "")),
                             date="2026-11-01")  # fmt: skip
    assert {"unknown", "missing_warning"} <= {f.cls for f in rep.findings}
    assert C.equivalent_of("0,05 % Retinol Equivalent (RE)", []) == "Retinol"


def test_mixing_ratio_dilutes_an_oxidative_dye(desk: Desk) -> None:
    assert C.mixing_ratio("Rapporto di miscelazione 1:1") == Decimal("0.5")
    assert C.mixing_ratio("nessun rapporto") is None
    for pct, over in (("3", False), ("5", True)):
        rep = desk.checker.check(
            pt.Product("hair_dye"), lines(("Aqua", str(100 - Decimal(pct)), "solvente"), ("p-Phenylenediamine", pct, "colorante")),
            label_it="Rapporto di miscelazione 1:1", date="2026-11-01",
        )  # fmt: skip
        classes = {f.cls for f in rep.findings}
        assert ("over_limit" in classes) is over and "unknown" not in classes


# ── 5. identifiers: group entries without INCI or CAS ────────────────────────────────────────────────────────────────


def test_group_entry_matches_its_named_member(desk: Desk) -> None:
    r = desk.resolver.resolve("Triethanolamine")
    assert r.status == "certain"
    rep = desk.checker.check(pt.Product("body_lotion"), lines(("Aqua", "97", "solvente"), ("Triethanolamine", "3", "")),
                             date="2026-11-01")  # fmt: skip
    assert "over_limit" in {f.cls for f in rep.findings}


# ── 6. names: a less specific name is never an automatic match ───────────────────────────────────────────────────────


def test_less_specific() -> None:
    assert less_specific("Hydroxyapatite", "Hydroxyapatite (nano)")
    assert less_specific("Citrus limon oil", "Citrus Limon Peel Oil")
    assert not less_specific("Citrus Limon Peel Oil", "Citrus Limon Peel Oil")
    assert not less_specific("Retinol", "Retinyl palmitate")


@pytest.mark.parametrize("name", ["Hydroxyapatite", "Citrus Limon Oil", "Eucalyptus Globulus Oil", "Narcissus Poeticus"])
def test_less_specific_name_goes_to_a_person(desk: Desk, name: str) -> None:
    assert desk.resolver.resolve(name).status == "doubtful"


# ── 7. Q&A: a limit or warning needs a substance the data knows ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "question",
    [
        "Qual è la concentrazione massima di caffeina nei cosmetici?",
        "What is the maximum concentration of caffeine in a face cream?",
        "Quale avvertenza va riportata in etichetta per la niacinamide?",
    ],
)
def test_limit_of_an_unknown_substance_is_refused(desk: Desk, question: str) -> None:
    assert desk.answer(question).refused


def test_limit_of_a_known_substance_is_answered(desk: Desk) -> None:
    a = desk.answer("Qual è la concentrazione massima di fenossietanolo?")
    assert not a.refused and a.sentences[0].citations[0].source == "V/29"


def test_aspects_of_a_question() -> None:
    assert len(aspects_of("Qual è la concentrazione massima di fenossietanolo?")) == 1
    assert aspects_of("Quali dati contiene la valutazione della sicurezza?") == []
    # round 5: 'chi' asks for an actor of the regulation, one aspect
    assert len(aspects_of("Chi esegue la valutazione della sicurezza?")) == 1


def entry(others: list[str]) -> E.Entry:
    conds = [E.Condition(chr(97 + i), "Prodotti", "1 %", o, "") for i, o in enumerate(others)]
    return E.Entry("III", "297", "", "", [], [], conds, "B")


def test_scope_mismatch_flags_a_qualifier_copied_to_every_row() -> None:
    en = entry(["", "", "", "", "Not to be used in eye products"])
    it_copied = entry(["Da non usare nei prodotti per gli occhi"] * 5)
    it_right = entry(["", "", "", "", "Da non usare nei prodotti per gli occhi"])
    assert scope_mismatch(en, it_copied) == ["other"]
    assert scope_mismatch(en, it_right) == []
    merged = merge_italian([en], [it_copied])[0]
    assert merged["it_scope_mismatch"] == ["other"]
    assert not any(c.get("other_it") for c in merged["conditions"])  # the misread Italian column is not used


def test_no_entry_of_the_2026_text_has_a_copied_qualifier() -> None:
    import json
    from pathlib import Path

    doc = json.loads((Path(__file__).resolve().parents[1] / "data/eu/regulation-02009R1223-20260518.json").read_text("utf-8"))
    assert doc["audit"]["italian_scope_mismatch"] == {}


def test_preamble_definitions_are_whole_and_annex_ii_selection_is_explained() -> None:
    import json
    from pathlib import Path

    doc = json.loads((Path(__file__).resolve().parents[1] / "data/eu/regulation-02009R1223-20260518.json").read_text("utf-8"))
    pre = {p["pid"]: p["text"] for p in doc["paragraphs"] if p["pid"].startswith("pre.")}
    assert "mucous membranes" in pre["pre.i"] and pre["pre.i"].rstrip().endswith((";", "."))  # (i) in one piece
    assert "—" in pre["pre.2"]  # the dash list stays inside its paragraph
    assert not any(k.startswith("pre.i.") or k.startswith("pre.2.") for k in pre)
    sel = doc["annex_II_selection"]
    loaded = sorted((e["ref"] for e in doc["entries"] if e["annex"] == "II"), key=int)
    assert sorted(sel["named_in_config"] + sel["by_cas_in_config"] + sel["changed_between_versions"], key=int) == loaded


@pytest.mark.parametrize(
    ("cas", "name"), [("68-26-8", "Retinol"), ("127-47-9", "Retinyl Acetate"), ("79-81-2", "Retinyl Palmitate")]
)
def test_members_of_iii_376_keep_their_own_cas(desk: Desk, cas: str, name: str) -> None:
    r = desk.resolver.resolve("", cas)
    assert r.status == "certain" and r.name == name


def test_a_preservative_follows_annex_v_only(desk: Desk) -> None:
    """Salicylic acid as a preservative: V/3 governs; III/98 is 'for purposes other than inhibiting micro-organisms'."""
    rows = (("Aqua", "99.6", "solvente"), ("Salicylic Acid", "0.4", "conservante"))
    assert [
        f for f in desk.checker.check(pt.Product("face_cream"), lines(*rows), date="2026-11-01").findings if f.cls != "info"
    ] == []
    child = desk.checker.check(pt.Product("shampoo", children_u3=True), lines(*rows), date="2026-11-01")
    assert {(f.cls, f.entry) for f in child.findings if f.cls != "info"} == {("condition", "V/3"), ("missing_warning", "V/3")}
