# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Units, text normalisation, product types, resolution: the pure parts, with Hypothesis where they parse or add."""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from pifdesk import producttype as pt
from pifdesk.desk import Desk
from pifdesk.resolve import CERTAIN, DOUBTFUL, NONE, naive_resolve
from pifdesk.synth.world import PLAIN_INGREDIENTS, RAW_MATERIALS
from pifdesk.textnorm import cas_valid, damerau, ec_valid, fold, inci_key, numbers_in, quote_in, tokens
from pifdesk.units import expressed_as, formula_total, parse_limit, parse_percent, show, sums_to_hundred

# ── units ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_parse_percent_forms() -> None:
    assert parse_percent("0,5 %") == Decimal("0.5")
    assert parse_percent("0.5%") == Decimal("0.5")
    assert parse_percent(" 2  % w/w ") == Decimal("2")
    assert parse_percent("5000 ppm") == Decimal("0.5")
    assert parse_percent("20 mg/kg") == Decimal("0.0020")
    assert parse_percent("1 g/100 g") == Decimal("1")
    assert parse_percent("10 g/kg") == Decimal("1.0")
    assert parse_percent("3 mg/g") == Decimal("0.3")
    assert parse_percent("12") == Decimal("12")
    for bad in ("", "abc", "1.000,5", "-3", "101", "0,5 % circa", "≈1", "1e3"):
        assert parse_percent(bad) is None, bad


@given(st.decimals(min_value=0, max_value=100, places=4, allow_nan=False, allow_infinity=False), st.sampled_from([",", "."]))
def test_parse_percent_round_trip(value: Decimal, sep: str) -> None:
    text = format(value, "f").replace(".", sep) + " %"
    assert parse_percent(text) == value


@given(st.lists(st.integers(min_value=0, max_value=1_000_000), min_size=1, max_size=30))
def test_formula_total_is_exact(parts: list[int]) -> None:
    values = [Decimal(p) / 10_000 for p in parts]
    assert formula_total(values) * 10_000 == sum(parts)
    assert sums_to_hundred(values) == (sum(parts) == 1_000_000)


def test_limits_and_expressed_as() -> None:
    assert parse_limit("(a) 3,0 %") == Decimal("3.0")
    assert parse_limit("0,67 % (as free SO2)") == Decimal("0.67")
    assert parse_limit("Not to be used") is None
    assert expressed_as("0,2 % (as zinc)") == "zinc"
    assert expressed_as("0,15 % calculated as F.\nWhen mixed") == "f"
    assert expressed_as("2,5 % (acid)") == "acid"
    assert expressed_as("1,0 %") == ""
    assert show(Decimal("0.5000")) == "0,5"
    assert show(Decimal("100")) == "100"
    assert show(None) == "—"
    assert sums_to_hundred([Decimal("99.9995")], Decimal("0.001"))


# ── text ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_cas_and_ec_check_digits() -> None:
    assert cas_valid("69-72-7") and cas_valid("7732-18-5") and cas_valid("122-99-6")
    assert not cas_valid("69-72-8") and not cas_valid("69-72") and not cas_valid("abc")
    assert ec_valid("200-712-3") and ec_valid("204-589-7")
    assert not ec_valid("200-712-4") and not ec_valid("2007123")


def test_every_cas_of_the_synthetic_world_has_a_valid_check_digit() -> None:
    for item in PLAIN_INGREDIENTS:
        for c in item["cas"]:  # type: ignore[attr-defined]
            assert cas_valid(c), (item["inci"], c)
    for code, mat in RAW_MATERIALS.items():
        for comp in mat["composition"]:
            assert not comp["cas"] or cas_valid(comp["cas"]), (code, comp)
        if all("pct" in c for c in mat["composition"]):
            assert sum(Decimal(c["pct"]) for c in mat["composition"]) == 100, code


@given(st.text(alphabet="abcdefgh", max_size=10), st.text(alphabet="abcdefgh", max_size=10))
def test_damerau_is_a_symmetric_capped_distance(a: str, b: str) -> None:
    d = damerau(a, b, cap=3)
    assert d == damerau(b, a, cap=3)
    assert 0 <= d <= 4
    assert (d == 0) == (a == b)
    if a and b and d <= 3:
        assert d >= abs(len(a) - len(b))


def test_damerau_transposition_costs_one() -> None:
    assert damerau("phenoxyethanol", "phenoxyehtanol") == 1
    assert damerau("abc", "abcdefgh", cap=2) == 3


def test_fold_tokens_quotes_numbers() -> None:
    assert fold("Già  Ž–X") == "gia z-x"
    assert inci_key("Sodium Lauryl-Sulfate") == "sodiumlaurylsulfate"
    assert "fenossietanol" in tokens("Il fenossietanolo, nei prodotti")
    assert quote_in("concentrazione massima: 1,0 %", "Allegato V\nConcentrazione massima: 1,0 %")
    assert not quote_in("short", "short text")
    assert not quote_in("non presente qui affatto", "testo diverso")
    assert numbers_in("0,50 % e 12 e 3.10") == {"0.5", "12", "3.1"}


# ── product types ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_covers_reads_the_annex_wording() -> None:
    shampoo, lotion, baby, tooth, mascara = (
        pt.Product("shampoo"), pt.Product("body_lotion"), pt.Product("body_lotion", children_u3=True), pt.Product("toothpaste"),
        pt.Product("mascara"),
    )  # fmt: skip
    assert pt.covers("Rinse-off hair products", shampoo) is True
    assert pt.covers("Rinse-off hair products", lotion) is False
    assert pt.covers("Body lotion, eye shadow, mascara, eyeliner, lipstick, roll-on deodorant", lotion) is True
    assert (
        pt.covers("Other products except body lotion, eye shadow, mascara, eyeliner, lipstick, roll-on deodorant", mascara)
        is False
    )
    assert pt.covers("Other products except body lotion, eye shadow", shampoo) is True
    assert pt.covers("All cosmetic products, with the exception of oral products", tooth) is False
    assert pt.covers("", tooth) is True
    assert pt.covers("Face products with the exception of propellent spray products", pt.Product("sunscreen")) is True
    assert (
        pt.covers("Face products with the exception of propellent spray products", pt.Product("sunscreen", spray=True)) is False
    )
    assert pt.covers("Artificial nail systems", pt.Product("nail_gel")) is True
    assert pt.covers("Leave-on products", baby) is True
    assert pt.covers("Products for horses and unicorns", lotion) is None  # unknown words: not decided
    assert pt.covers("Other products except unicorn tails", lotion) is None
    assert pt.covers("Deodorants and antiperspirants", pt.Product("roll_on_deodorant")) is True


def test_restrictions_and_thresholds() -> None:
    def hit(text: str, p: pt.Product) -> bool:
        return any(pt.violates(r, p) for r in pt.restrictions(text))

    baby, lotion, paste = pt.Product("body_lotion", children_u3=True), pt.Product("body_lotion"), pt.Product("toothpaste")
    text = "Not to be used in preparations for children under 3 years of age. Not to be used in oral products. Not to be used in applications that may lead to exposure of the end-user's lungs by inhalation."
    assert hit(text, baby) and hit(text, paste) and hit(text, pt.Product("spray_deodorant"))
    assert hit(text, pt.Product("face_cream", spray=True)) and not hit(text, lotion)
    # the wordings of the annexes, read in general (texts of V/3, V/52, V/56, V/58, III/12, III/324, V/12a, V/23, III/187)
    assert not hit(
        "Not to be used in products for children under 3 years of age, except for shampoos.",
        pt.Product("shampoo", children_u3=True),
    )
    assert hit("Not to be used in products for children under 3 years of age, except for shampoos.", baby)
    v52 = "Not to be used in products for children under 3 years of age, in oral products and in eye and lip products"
    assert hit(v52, paste) and hit(v52, pt.Product("lipstick")) and hit(v52, pt.Product("mascara")) and hit(v52, baby)
    assert not hit(v52, lotion)
    v58 = "Not to be used in lip products, oral products (other than mouthwashes), and spray products"
    assert hit(v58, paste) and not hit(v58, pt.Product("mouthwash")) and hit(v58, pt.Product("spray_deodorant"))
    assert hit("Not to be used in body lotion and body cream", lotion) and not hit(
        "Not to be used in body lotion and body cream", paste
    )
    assert hit("Not to be used on a person under 18 years of age.", baby) and not hit(
        "Not to be used on a person under 18 years of age.", lotion
    )
    exc = "Not to be used in preparations for children under 6 years of age, with the exception of (k) ‘Toothpaste’."
    assert hit(exc, baby) and not hit(exc, pt.Product("toothpaste", children_u3=True))
    nappy = "Not to be used in leave-on products designed for application on the nappy area of children under three years of age."
    assert hit(nappy, baby) and not hit(nappy, lotion) and not hit(nappy, pt.Product("shower_gel", children_u3=True))
    assert hit(
        "Not to be used in toothpaste intended for children under 6 years of age.", pt.Product("toothpaste", children_u3=True)
    )
    assert not hit("Not to be used in toothpaste intended for children under 6 years of age.", paste)
    assert not hit("Not to be used in toothpaste intended for children under 6 years of age.", baby)
    assert hit("No use in aerosol dispensers (sprays)", pt.Product("spray_deodorant"))
    assert not hit("— Not to be used with nitrosating systems", paste)  # a formulation rule, not a product type
    assert hit(
        "Not to be used in sunscreen products that may lead to exposure of the end user’s lungs by inhalation.",
        pt.Product("sunscreen", spray=True),
    )
    assert not hit(
        "Not to be used in sunscreen products that may lead to exposure of the end user’s lungs by inhalation.",
        pt.Product("spray_deodorant"),
    )
    assert pt.violates(pt.Restriction("professional", ""), pt.Product("nail_gel"))
    assert not pt.violates(pt.Restriction("professional", ""), pt.Product("nail_gel", professional=True))
    assert not pt.violates(pt.Restriction("label_list", ""), pt.Product("shampoo"))
    assert pt.covers("Hair dye substance in oxidative hair dye products", pt.Product("hair_dye")) is True
    assert pt.covers("Products intended for colouring eyelashes", pt.Product("hair_dye")) is False
    allergen = "The presence of the substance must be indicated in the list of ingredients when its concentration exceeds: — 0,001 % in leave-on products — 0,01 % in rinse-off products"
    assert pt.label_threshold(allergen, pt.Product("face_cream")) == "0.001"
    assert pt.label_threshold(allergen, pt.Product("shampoo")) == "0.01"
    assert (
        pt.label_threshold("shall be indicated as 'Citral' when the concentration exceeds 0,001 %", pt.Product("face_cream"))
        == "0.001"
    )
    assert pt.label_threshold("nothing here", pt.Product("face_cream")) is None
    assert pt.max_scope("1,4 % in fine fragrance") == "fine fragrance"
    assert pt.max_scope("0,67 % (as free SO2) in other products") == "other products"
    assert pt.max_scope("3,0 %") == ""
    assert pt.is_other("Other products") and not pt.is_other("Oral products")
    assert pt.phrase_terms("products") == []


# ── resolution ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_resolution_outcomes(desk: Desk) -> None:
    r = desk.resolver
    assert r.resolve("Phenoxyethanol").status == CERTAIN
    assert r.resolve("fenossietanolo").status == CERTAIN
    assert r.resolve("phenoxyethanol", "122-99-6").reason == "nome e CAS concordano"
    assert r.resolve("69-72-7").status == CERTAIN  # a CAS number alone, in the name field
    typo = r.resolve("Phenoxyethanl")
    assert typo.status == DOUBTFUL and typo.candidates[0].name == "Phenoxyethanol"
    clash = r.resolve("Phenoxyethanol", "69-72-7")
    assert clash.status == DOUBTFUL and "diversi" in clash.reason
    assert r.resolve("Phenoxyethanol", "69-72-8").status == CERTAIN  # a bad check digit is ignored, and said
    assert "non valido" in r.resolve("Phenoxyethanol", "69-72-8").reason
    assert r.resolve("Phenoxyethanol", "50-00-0").status == DOUBTFUL  # valid CAS of something else
    assert r.resolve("Estratto di Radice Lunare").status == NONE
    water = r.resolve("", "7732-18-5")  # known, but no annex entry regulates it: none, with the ingredient named
    assert water.status == NONE and water.ingredient_id is not None and "ordinario" in water.reason
    assert r.resolve("Unknown thing", "13463-41-7").status == DOUBTFUL
    assert r.resolve("abc").status == NONE
    assert naive_resolve(desk.store, "phenoxyethanol") is not None
    assert naive_resolve(desk.store, "fenossietanolo") is None
    as_json = typo.as_json()
    assert as_json["candidates"] and as_json["status"] == DOUBTFUL


def test_shared_name_is_doubtful(desk: Desk) -> None:
    # 'Titanium Dioxide' and its nano form share CAS numbers; a CAS alone points at both
    res = desk.resolver.resolve("", "13463-67-7")
    assert res.status == DOUBTFUL and len(res.candidates) >= 2


def test_names_from_the_annex_text_and_italian(desk: Desk) -> None:
    r = desk.resolver
    assert (r.resolve("Avobenzone").status, r.resolve("Avobenzone").name) == (CERTAIN, "Butyl Methoxydibenzoylmethane")
    for name, inci in (("Idrochinone", "Hydroquinone"), ("acido borico", "Boric acid"), ("PPD", "p-Phenylenediamine"),
                       ("Benzoic acid, 2-hydroxy-", "Salicylic acid"), ("fluoruro di sodio", "Sodium Fluoride")):  # fmt: skip
        got = r.resolve(name)
        assert (got.status, got.name) == (CERTAIN, inci), name
    assert r.resolve("Chlorfenesin").status == DOUBTFUL  # spelled as it sounds: to a person, never automatic
    assert r.resolve("Sodium Citrate").status == NONE  # not 'Sodium nitrite': two words, not a typing error
    assert r.resolve("Sorbate Potassium").status == DOUBTFUL  # same words, other order
    for typo in ("Mehyl eugenl", "HCC Ble No 2", "Satnalumm Album Oil", "Sodium Nitrte"):  # two edits, word by word
        assert r.resolve(typo).status == DOUBTFUL, typo
    assert r.resolve("4-methoxyphenyl").status == NONE  # a fragment of a systematic name is not a name


def test_name_variants_keep_only_well_formed_names() -> None:
    from pifdesk.store import name_variants

    assert name_variants("1-(4-tert-Butylphenyl)-3-(4-methoxyphenyl)propane-1,3-dione/Avobenzone") == [
        "1-(4-tert-Butylphenyl)-3-(4-methoxyphenyl)propane-1,3-dione",
        "Avobenzone",
    ]
    assert name_variants("1,4-Dihydroxybenzene (Hydroquinone)") == [
        "1,4-Dihydroxybenzene (Hydroquinone)",
        "Hydroquinone",
        "1,4-Dihydroxybenzene",
    ]
    assert name_variants("Hexamidine (compreso l'isetionato e il p-idrossibenzoato)") == [
        "Hexamidine (compreso l'isetionato e il p-idrossibenzoato)",
        "Hexamidine",
    ]  # the clause in brackets is not a name
    assert name_variants("Bis(2-ethylhexyl) phthalate (2-ethyl") == []  # unbalanced: not a name
    assert name_variants("Benzoic acid, 2-hydroxy-") == ["Benzoic acid, 2-hydroxy-", "2-hydroxy-Benzoic acid"]
    assert name_variants("Boric acid [1]; Boric acid [2]") == ["Boric acid"]
    assert name_variants("Zinc salts and its salts") == ["Zinc salts"]
