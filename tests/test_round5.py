# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Classes of fault the fifth blind holdout showed, one test group per class (docs/DESIGN.md, "After the fifth blind
holdout"). The tests run over the whole loaded slice where the class allows it: every Annex IV row and every row a later
act replaced, every entry that names a physical form, every substance in more than one of Annexes III-VI, every warning
with a lead-in, every name of the annexes, every Italian name of the slice. Nothing here names a holdout item.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

import pytest
from conftest import lines

from pifdesk import checks as C
from pifdesk import desk as D
from pifdesk import producttype as pt
from pifdesk.desk import QA_MAX_NAME_WORDS, Desk
from pifdesk.resolve import CERTAIN, it_spelling
from pifdesk.store import applicable
from pifdesk.units import limit_in_other, parse_limit

TODAY = "2026-11-01"
FUNCTION = {"IV": "colorante", "V": "conservante", "VI": "filtro UV", "III": "emolliente"}


def check(desk: Desk, kind: str, rows: list[tuple[str, str, str]], label: str = "", on: str = TODAY, **fl: bool) -> Any:
    rest = Decimal(100) - sum(Decimal(p) for _, p, _ in rows)
    body = lines(("Aqua", str(rest), "solvente"), *rows)
    inci = ", ".join(t for t, _, _ in rows)
    return desk.checker.check(
        pt.Product(kind, **fl), body, label_it=f"Caso\nIngredienti: Aqua, {inci}\n{label}", inci_label=f"Aqua, {inci}", date=on
    )


def current_rows(desk: Desk) -> list[tuple[str, str, int, str, dict[str, Any]]]:
    return [
        (r["annex"], r["ref"], r["entry_id"], r["note"] or "", json.loads(r["data"]))
        for r in desk.store.q(
            "SELECT e.annex, e.ref, ev.entry_id, ev.note, ev.data FROM entry e JOIN entry_version ev ON ev.entry_id = e.id"
            " WHERE ev.valid_to IS NULL ORDER BY e.annex, e.ref"
        )
    ]


def certain_name(desk: Desk, annex: str, entry_id: int, data: dict[str, Any]) -> str:
    """The name a formulator writes for an entry's substance: the CI number of a colorant, else an INCI or chemical
    name the resolver reads with certainty ('' when none)."""
    inci = str(data.get("inci") or "").split(";")[0].strip()
    if annex == "IV" and inci[:1].isdigit() and desk.resolver.resolve(f"CI {inci}").status == CERTAIN:
        return f"CI {inci}"
    for r in desk.store.q(
        "SELECT value FROM ident WHERE entry_id = ? AND kind IN ('inci', 'chem') ORDER BY kind DESC", (entry_id,)
    ):
        if desk.resolver.resolve(r["value"]).status == CERTAIN:
            return str(r["value"])
    return ""


def mine(rep: Any, name: str) -> list[Any]:
    return [f for f in rep.findings if f.cls != "info" and name in f.texts]


# ── 1. replaced rows, the version a product follows, another form of the same substance ─────────────────────────────
def compliant_report(desk: Desk, annex: str, ref: str, name: str, conds: list[dict[str, Any]], on: str) -> tuple[str, Any]:
    """A product the row allows, on a date it applies: the first product kind the row covers, at half its limit, used
    for the function of its annex, with every warning of the row on the label in both languages. ('', None) when no
    product kind of the holdout format is covered by the row."""
    last: tuple[str, Any] = ("", None)
    for kind in pt.KINDS:
        for professional in (False, True):
            product = pt.Product(kind, professional=professional)
            cond, _unsure = C.match_condition(product, conds)
            if cond is None:
                continue
            limit = parse_limit(str(cond.get("max_text") or "")) or limit_in_other(str(cond.get("other") or ""))[0]
            pct = min(limit / 2 if limit else Decimal("0.01"), Decimal(10))
            label = "\n".join(str(cond.get(k) or "") for k in ("warning_it", "warning"))
            label += "\nRapporto di miscelazione 1:1\nSolo per uso professionale. For professional use only."
            rep = check(desk, kind, [(name, str(pct), FUNCTION[annex])], label, on, professional=professional)
            if not mine(rep, name):
                return kind, rep
            last = (kind, rep)
    return last


def test_every_annex_iv_row_and_every_replaced_row_allows_a_compliant_product(desk: Desk) -> None:
    """For every Annex IV row and every row a later act replaced (current version, from the date it applies): a
    product inside the row raises nothing. The only exceptions are the ones the holdout format states: a limit
    expressed as another species without a conversion factor is unknown, and a row whose product type is none of the
    format's product kinds (hair dyes in non-oxidative products: `hair_dye` is an oxidative dye) cannot be built."""
    tried = 0
    for annex, ref, eid, note, data in current_rows(desk):
        conds = data["conditions"]
        if annex == "II" or not (annex == "IV" or note == "REPLACED"):
            continue
        if conds and all(pt.is_deleted(str(c.get("product_type") or "")) for c in conds):
            continue
        name = certain_name(desk, annex, eid, data)
        if not name:
            continue
        history = desk.store.entry_history(annex, ref)
        applicable(history, "2999-12-31")  # sets each version's application date
        on = max(history[-1].applies_from, history[-1].valid_from)
        kind, rep = compliant_report(desk, annex, ref, name, conds, on)
        if rep is None:
            assert not any(C.match_condition(pt.Product(k), conds)[0] for k in pt.KINDS), (annex, ref)
            assert any("non-oxidative" in str(c.get("product_type") or "") for c in conds), (annex, ref)
            continue
        left = mine(rep, name)
        assert all(f.cls == "unknown" and "Limite espresso come" in f.message for f in left), (annex, ref, kind, left)
        tried += 1
    assert tried >= 220


@pytest.mark.parametrize(("name", "kind", "pct", "on", "want"), [
    ("CI 77820", "lipstick", "0.1", "2026-06-01", set()),           # IV/142 (a) lip products 0,2 %
    ("CI 77820", "eye_shadow", "0.2", "2026-06-01", set()),
    ("CI 77820", "lipstick", "0.3", "2026-06-01", {("over_limit", "IV/142")}),
    ("CI 77820", "face_cream", "0.1", "2026-06-01", {("condition", "IV/142")}),
    ("CI 77820", "face_cream", "0.1", "2026-01-15", set()),        # before the 2026 text: the old row, no restriction
    ("Silver", "lipstick", "0.1", "2026-06-01", set()),             # III/379 is for the other use, IV/142 governs
    ("Silver (nano) [1 nm < particle diameter ≤ 100 nm]", "lipstick", "0.1", "2026-06-01", {("prohibited", "II/1727")}),
    ("Silver (nano)", "lipstick", "0.1", "2026-06-01", {("unknown", "")}),  # the short form goes to a person
])  # fmt: skip
def test_silver_colorant_follows_its_annex_iv_row(desk: Desk, name: str, kind: str, pct: str, on: str, want: set[Any]) -> None:
    """2026: II/1727 'Silver (nano) …; Silver (massive) …', III/379 and IV/142 'Silver (powder) [100 nm < particle
    diameter < 1 mm]'. The colorant named by its CI number or INCI name follows IV/142 as it stands on the product's
    date; the Annex II forms share the CAS number only."""
    rep = check(desk, kind, [(name, pct, "colorante")], on=on)
    assert {(f.cls, f.entry) for f in rep.findings if f.cls != "info"} == want
    if name == "CI 77820":
        assert any(f.cls == "info" and f.entry == "II/1727" for f in rep.findings)  # the form is left to a person


def test_an_entry_for_another_form_never_fires_on_the_cas_number_alone(desk: Desk) -> None:
    """Every entry whose names state a physical form (nano, massive, colloidal, powder, fibres) and every other
    ingredient of the slice that shares one of its CAS numbers without stating that form: the entry gives at most an
    'info' line, never a finding."""
    tried = 0
    for annex, ref, eid, _note, data in current_rows(desk):
        forms = C.forms_of(" ".join(str(data.get(k) or "") for k in ("chemical_name", "inci", "chemical_name_it")))
        if not forms:
            continue
        for r in desk.store.q(
            "SELECT DISTINCT i.id, i.name FROM ident x JOIN ident y ON y.key = x.key AND y.kind = 'cas'"
            " JOIN ingredient i ON i.id = y.ingredient_id WHERE x.entry_id = ? AND x.kind = 'cas'"
            " AND i.id NOT IN (SELECT ingredient_id FROM ingredient_entry WHERE entry_id = ?)",
            (eid, eid),
        ):
            name = str(r["name"])
            if C.forms_of(name) & forms or desk.resolver.resolve(name).status != CERTAIN:
                continue
            for kind in ("face_cream", "lipstick", "toothpaste"):
                rep = check(desk, kind, [(name, "0.01", "")])
                assert not [f for f in rep.findings if f.entry == f"{annex}/{ref}" and f.cls != "info"], (annex, ref, name)
            tried += 1
    assert tried >= 3


def test_forms_of_reads_both_languages() -> None:
    assert C.forms_of("Silver (nano) [1 nm < particle diameter ≤ 100 nm]; Silver (massive)") == {"nano", "massive"}
    assert C.forms_of("Argento (massiccio)") == {"massive"}
    assert C.forms_of("Argento (polvere)") == {"powder"}
    assert C.forms_of("Titanium Dioxide") == set()
    assert C.forms_of("Nanoparticelle di argento") == {"nano"}


@pytest.mark.parametrize(("kind", "name", "pct", "want"), [
    ("shampoo", "Zinc Sulphate", "0.5", {"unknown"}),      # (d) other products, 1 % as zinc: no factor -> unknown
    ("toothpaste", "Zinc Sulphate", "0.5", {"unknown"}),   # (a) toothpaste, 1 % as zinc
    ("shampoo", "Zinc Acetate", "0.5", {"unknown"}),
])  # fmt: skip
def test_lettered_conditions_bind_every_substance_of_the_entry(
    desk: Desk, kind: str, name: str, pct: str, want: set[str]
) -> None:
    """III/24 of 2026 lists six zinc salts beside four lettered product types; the table puts a salt on each row, but
    the letters are the product types of the whole entry: no 'condition' for a salt outside 'its' row."""
    rep = check(desk, kind, [(name, pct, "")], on="2027-06-01")
    assert {f.cls for f in rep.findings if f.entry == "III/24" and f.cls != "info"} == want


def test_for_substance_keeps_per_row_scope_without_letters() -> None:
    acid = {"label": "", "max_text": "0,5 % (acid)", "substances": ["Salicylic acid"], "substance_cas": []}
    salts = {"label": "", "max_text": "0,5 % (acid)", "substances": ["Sodium salicylate"], "substance_cas": []}
    g = C.IngredientResult(1, "Sodium salicylate", Decimal(0), Decimal(0), [], ["Sodium salicylate"])
    assert C.for_substance([acid, salts], g, set()) == [salts]
    a = {**acid, "label": "a"}
    b = {**salts, "label": "b"}
    assert [c["label"] for c in C.for_substance([a, b], g, set())] == ["a", "b"]


# ── 2. the row depends on the function, and no function is given: unknown, nothing else ─────────────────────────────
def multi_annex_substances(desk: Desk) -> list[tuple[str, int]]:
    """Every ingredient of the slice with current entries in two or more of Annexes III, IV, V, VI (by name or CAS)."""
    out = []
    for r in desk.store.q("SELECT id, name FROM ingredient WHERE id IN (SELECT ingredient_id FROM ingredient_entry)"):
        if desk.resolver.resolve(str(r["name"])).status != CERTAIN:
            continue
        annexes = {e.annex for e in desk.store.entries_of(r["id"], TODAY)}
        if len(annexes & {"III", "IV", "V", "VI"}) >= 2:
            out.append((str(r["name"]), int(r["id"])))
    return out


def test_function_dependent_rows_give_unknown_and_nothing_else(desk: Desk) -> None:
    """Over every substance in more than one of Annexes III-VI, in every product kind, with no function given: when
    the Annex III row depends on the function (it is 'for purposes other than inhibiting the development of
    micro-organisms' and an Annex V row exists, or it is the same substance and form as an Annex IV/V/VI row), the
    only findings for the ingredient are 'unknown'."""
    seen = 0
    for name, iid in multi_annex_substances(desk):
        entries = desk.store.entries_of(iid, TODAY)
        if not C.function_entries(entries):
            continue
        seen += 1
        for kind in pt.KINDS:
            rep = check(desk, kind, [(name, "0.05", "")])
            got = [f for f in mine(rep, name) if not f.entry.startswith("II/")]  # Annex II forms are another matter
            assert {f.cls for f in got} <= {"unknown"}, (name, kind, [f.message for f in got])
    assert seen >= 8


def test_every_not_preservative_row_with_an_annex_v_twin_depends_on_the_function(desk: Desk) -> None:
    """Read independently of the checker: each Annex III row that says 'for purposes other than inhibiting the
    development of micro-organisms' and whose substance has an Annex V entry is function-dependent."""
    for name, iid in multi_annex_substances(desk):
        entries = desk.store.entries_of(iid, TODAY)
        if not any(e.annex == "V" for e in entries):
            continue
        for e in entries:
            other = " ".join(str(c.get("other") or "") for c in e.conditions)
            if e.annex == "III" and re.search(r"other than inhibiting the development of micro-?organisms", other, re.I):
                assert e.key in C.function_entries(entries), (name, e.key)


@pytest.mark.parametrize(("fn", "kind", "want"), [
    ("", "face_cream", {("unknown", "V/32")}),
    ("conservante", "face_cream", set()),                       # V/32 face creams 0,2 %
    ("antiforfora", "face_cream", {("condition", "III/310")}),  # III/310 rinse-off anti-dandruff shampoo only
])  # fmt: skip
def test_climbazole_follows_the_declared_function(desk: Desk, fn: str, kind: str, want: set[Any]) -> None:
    rep = check(desk, kind, [("Climbazole", "0.1", fn)])
    assert {(f.cls, f.entry) for f in rep.findings if f.cls != "info"} == want


# ── 3. a warning is asked only where its row and its lead-in apply ──────────────────────────────────────────────────
def warning_rows(desk: Desk) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    return [
        (f"{annex}/{ref}", data, c)
        for annex, _ref, _eid, _note, data in current_rows(desk)
        for ref in [_ref]
        for c in data["conditions"]
        if str(c.get("warning") or "").strip()
    ]


def test_every_warning_lead_in_is_read_in_both_languages(desk: Desk) -> None:
    """Every warning line that opens with 'For/Per … products/toothpaste …' and either 'the following labelling is
    obligatory / è d'obbligo' or a colon is read as a lead-in (it decides scope, it is not wording to print)."""
    opener = re.compile(r"^\W*(?:for|per)\b.*\b(?:products?|prodott\w*|toothpastes?|dentifric\w*)\b", re.I)
    seen = 0
    for _key, _data, c in warning_rows(desk):
        for col in ("warning", "warning_it"):
            for raw, _orig in C.joined_lines(str(c.get(col) or "")):
                t = C.fold(raw)
                if opener.search(t) and (":" in t or "obbligo" in t or "obligatory" in t):
                    assert C._LEAD_IN.search(t) or C._HEAD_IN.match(t), raw
                    seen += 1
    assert seen >= 30


def test_italian_and_english_wordings_agree_on_scope_over_the_slice(desk: Desk) -> None:
    """For every row with a warning in both languages and every product kind the row applies to: the official Italian
    and the official English wording are both required, or neither (a lead-in read in one language only made the other
    demand its warning everywhere)."""
    pairs = 0
    for key, data, c in warning_rows(desk):
        if not data.get("it_aligned") or not c.get("warning_it"):
            continue
        for kind in pt.KINDS:
            product = pt.Product(kind)
            if C.match_condition(product, [c])[0] is None:
                continue
            g = C.IngredientResult(1, "X", Decimal("0.01"), Decimal("0.01"), [], ["X"])
            it = C.warning_items(str(c["warning_it"]), c.get("notes_it") or [], product, g, None, "")
            en = C.warning_items(str(c["warning"]), c.get("notes") or [], product, g, None, "")
            assert bool(it) == bool(en), (key, kind)
            assert any(s is True for _w, s in it) == any(s is True for _w, s in en), (key, kind)
            pairs += 1
    assert pairs >= 300


def test_no_missing_warning_outside_the_scope_of_its_lead_in(desk: Desk) -> None:
    """For every row whose warning has a product lead-in, a product the row covers but the lead-in does not (a hand
    soap with triclosan, a shower gel with triclocarban, an adult leave-on with a paraben) raises no missing warning
    from that row, with an empty label."""
    tried = 0
    for key, data, c in warning_rows(desk):
        first = C.fold(str(c.get("warning") or "").split("\n")[0])
        lead = C._LEAD_IN.search(first) or C._HEAD_IN.match(first)
        if not lead:
            continue
        name = certain_name(desk, key.split("/")[0], int(desk.store.entry(*key.split("/")).entry_id), data)  # type: ignore[union-attr]
        if not name:
            continue
        for kind in pt.KINDS:
            product = pt.Product(kind)
            if C.match_condition(product, [c])[0] is None:
                continue
            g = C.IngredientResult(1, name, Decimal("0.01"), Decimal("0.01"), [], [name])
            if C.lead_in_scope(lead.group(1), product, g, "") is not False:
                continue
            fn = FUNCTION.get(key.split("/")[0], "")
            rep = check(desk, kind, [(name, "0.01", fn)])
            assert not [f for f in rep.findings if f.cls == "missing_warning" and f.entry == key], (key, kind)
            tried += 1
    assert tried >= 20


@pytest.mark.parametrize(("kind", "u3", "want"), [
    ("toothpaste", False, {"missing_warning"}),
    ("shower_gel", False, set()),
    ("roll_on_deodorant", False, set()),
    ("face_powder", False, set()),
])  # fmt: skip
def test_triclosan_warning_is_for_toothpaste_only(desk: Desk, kind: str, u3: bool, want: set[str]) -> None:
    """V/25: 'For toothpaste containing Triclosan the following labelling is obligatory: ‘Not to be used for children
    under 3 years of age’'."""
    rep = check(desk, kind, [("Triclosan", "0.2", "conservante")], children_u3=u3)
    assert {f.cls for f in rep.findings if f.entry == "V/25" and f.cls != "info"} == want


@pytest.mark.parametrize(("kind", "u3", "want"), [
    ("body_lotion", False, set()),
    ("body_lotion", True, {"missing_warning"}),
    ("shampoo", True, set()),
])  # fmt: skip
def test_heading_lead_in_for_children(desk: Desk, kind: str, u3: bool, want: set[str]) -> None:
    """V/12a: 'For leave-on products designed for children under three years of age: ‘Do not use on the nappy area’'."""
    rep = check(desk, kind, [("Butylparaben", "0.05", "conservante")], children_u3=u3)
    assert {f.cls for f in rep.findings if f.entry == "V/12a" and f.cls == "missing_warning"} == want


# ── 4. a line that is not the name of one ingredient ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", [
    "see attached supplier specification", "vedi specifica fornitore allegata", "Come da scheda tecnica del fornitore",
    "Aqua q.b.", "Acqua qb a 100", "q.s. to 100", "Miscela di oli essenziali", "Fragrance blend", "TBD", "da definire",
    "Sodium Benzoate e/o Potassium Sorbate", "Phenoxyethanol and/or Benzyl Alcohol", "Vedi allegato 3", "Others", "???",
])  # fmt: skip
def test_lines_that_are_not_one_ingredient_are_unknown(desk: Desk, text: str) -> None:
    assert C.not_one_ingredient(text)
    rep = check(desk, "face_cream", [(text, "1", "")])
    assert [f.cls for f in rep.findings if text in f.texts] == ["unknown"]
    assert text not in rep.unlisted


def test_no_name_of_the_slice_is_taken_for_a_non_ingredient(desk: Desk) -> None:
    """Every INCI, chemical, Italian and recorded name of the loaded annexes, and every ordinary ingredient of the
    synthetic world: either the detector says nothing, or the resolver reads it as an official name (then it is a
    name; V/39 is officially 'Mixture of …'), or it is not readable as a name at all (a clause of a cell)."""
    names = [
        str(r["value"]) for r in desk.store.q("SELECT DISTINCT value FROM ident WHERE kind IN ('inci', 'chem', 'it', 'synonym')")
    ]
    names += [str(r["name"]) for r in desk.store.q("SELECT name FROM ingredient")]
    assert len(names) > 3000
    for name in names:
        if C.not_one_ingredient(name) and C.readable_name(name):
            assert desk.resolver.resolve(name).status == CERTAIN, name
    inci = [str(r["value"]) for r in desk.store.q("SELECT DISTINCT value FROM ident WHERE kind = 'inci'")]
    flagged = [x for x in inci if C.not_one_ingredient(x)]
    assert all(not C.readable_name(x) or x.endswith(":") for x in flagged), flagged


# ── 5. Italian chemical names as the subject of a question ──────────────────────────────────────────────────────────
def italian(word: str) -> str:
    """An English chemical word as Italian writes it, by the spelling rules of the language (no lookup)."""
    w = word.lower()
    for a, b in (("oxide", "ossido"), ("hydroxy", "idrossi"), ("ph", "f"), ("th", "t"), ("ch", "c"), ("rh", "r"),
                 ("y", "i"), ("k", "c"), ("j", "g"), ("w", "v"), ("x", "ss")):  # fmt: skip
        w = w.replace(a, b)
    w = w[1:] if w.startswith("h") else w
    for a, b in (("ic", "ico"), ("ate", "ato"), ("ide", "uro"), ("ite", "ito"), ("ine", "ina"), ("in", "ina"), ("ol", "olo")):
        if w.endswith(a):
            return w[: -len(a)] + b
    return w


METALS = {"sodium": "sodio", "potassium": "potassio", "calcium": "calcio", "magnesium": "magnesio", "zinc": "zinco",
          "ammonium": "ammonio", "aluminum": "alluminio", "aluminium": "alluminio", "silver": "argento",
          "strontium": "stronzio", "lithium": "litio", "barium": "bario"}  # fmt: skip


def test_italian_adjective_first_names_are_question_subjects(desk: Desk) -> None:
    """Every two-word INCI name 'X-ic Acid' and 'Metal X' of the slice, written the Italian way ('acido cogico',
    'benzoato di sodio') in a question: the subject resolver finds the substance, or an ingredient of the same entry,
    unless the Italian words are the official name of another entry or the substance is an ordinary ingredient."""
    tried = missed = 0
    for r in desk.store.q("SELECT DISTINCT ingredient_id, value FROM ident WHERE kind = 'inci' AND ingredient_id IS NOT NULL"):
        words = str(r["value"]).split()
        if len(words) == 2 and words[1].lower() == "acid" and words[0].lower().endswith("ic") and words[0].isalpha():
            it = "acido " + italian(words[0])
        elif len(words) == 2 and words[0].lower() in METALS and words[1].isalpha():
            it = f"{italian(words[1])} di {METALS[words[0].lower()]}"
        else:
            continue
        tried += 1
        got = {i for _n, i, _p in desk.mentions(f"Qual è la concentrazione massima di {it}?")}
        iid = int(r["ingredient_id"])
        if iid in got:
            continue
        mine_entries = set(desk.entries_of(iid))
        res = desk.resolver.resolve(it)
        assert (
            any(set(desk.entries_of(i)) & mine_entries for i in got)
            or (res.status == CERTAIN and res.ingredient_id != iid)
            or iid in desk.resolver.ordinary
            or not mine_entries
        ), (r["value"], it, got)
        missed += 1
    assert tried >= 90 and missed <= 10


def test_every_italian_name_of_the_slice_is_a_question_subject(desk: Desk) -> None:
    """Every Italian name the official text gives an entry (read with certainty), in a question: found as its subject,
    except names shorter than five letters ('Rame'), names longer than the longest span a question is read for, and
    names that begin with the frame of a question
    ('Ingredienti contenenti …')."""
    n = 0
    for r in desk.store.q("SELECT DISTINCT value FROM ident WHERE kind = 'it' AND ingredient_id IS NOT NULL"):
        name = str(r["value"])
        res = desk.resolver.resolve(name)
        if res.status != CERTAIN or len(C.fold(name)) < 5 or len(name.split()) > QA_MAX_NAME_WORDS:
            continue
        if C.fold(name).split()[0] in {"ingredienti", "sostanze", "prodotti"}:
            continue
        n += 1
        got = {i for _n, i, _p in desk.mentions(f"Qual è la concentrazione massima di {name}?")}
        assert res.ingredient_id in got, name
    assert n >= 500


@pytest.mark.parametrize(("q", "src"), [
    ("Qual è la concentrazione massima dell'acido cogico?", "III/375"),
    ("In quali prodotti è ammesso l'acido cogico?", "III/375"),
    ("Qual è il limite del benzoato di sodio come conservante?", "V/1"),
])  # fmt: skip
def test_italian_name_questions_are_answered_from_the_entry(desk: Desk, q: str, src: str) -> None:
    a = desk.answer(q)
    assert not a.refused
    assert any(c.source == src for s in a.sentences if s.kept for c in s.citations)


def test_italian_spelling_key() -> None:
    assert it_spelling("kojicacid") == it_spelling("cogicacid")
    assert it_spelling("chlorhexidine") == it_spelling("clorexidine")
    assert it_spelling("phenoxyethanol") == it_spelling("fenossietanol")


# ── 6. which paragraph answers: counts, purposes, actors, lists, definitions ────────────────────────────────────────
def kept_sources(desk: Desk, question: str) -> list[str]:
    a = desk.answer(question)
    return [] if a.refused else [c.source for s in a.sentences if s.kept for c in s.citations]


@pytest.mark.parametrize("q", [
    "Entro quanti giorni bisogna notificare un effetto indesiderabile grave?",
    "How many days does the responsible person have to report a serious undesirable effect?",
    "Within how many days must the competent authority forward a report to the other Member States?",
])  # fmt: skip
def test_a_count_is_not_answered_by_a_sentence_without_a_number(desk: Desk, q: str) -> None:
    """Article 23 says 'without delay' and 'immediately': no number of days, so the desk refuses."""
    assert desk.answer(q).refused


def test_count_evidence_is_a_number_not_a_year_or_a_reference() -> None:
    ev = next(e for asks, e in D.QA_ASPECTS if asks.search("how many days"))
    for text, want in [("within 30 days", True), ("ten years", True), ("without delay", False),
                       ("in accordance with Article 32(2)", False), ("after 30 June 1988", False), ("paragraph 1", False)]:  # fmt: skip
        assert bool(ev.search(text)) is want, text


@pytest.mark.parametrize(("q", "src"), [
    ("Perché negli allegati si usano descrittori come i numeri CAS e CE?", "pre.2"),
    ("Why are descriptors such as CAS and EC numbers used in the annexes?", "pre.2"),
])  # fmt: skip
def test_a_purpose_is_answered_by_the_sentence_that_states_it_with_its_list(desk: Desk, q: str, src: str) -> None:
    """'In order to facilitate substance identification, the following descriptors are used: — … CAS …': the sentence
    of purpose is read together with the list it opens."""
    assert any(s.endswith(src) for s in kept_sources(desk, q))


def test_purpose_and_actor_aspects() -> None:
    assert D.aspects_of("Why are CAS numbers used?") and D.aspects_of("Chi firma la relazione?")
    why = next(e for asks, e in D.QA_ASPECTS if asks.search("why"))
    who = next(e for asks, e in D.QA_ASPECTS if asks.search("who"))
    assert why.search("In order to facilitate substance identification") and not why.search("CAS numbers are used")
    assert who.search("the responsible person shall keep") and not who.search("ten years after the last batch")


def test_defined_term_matches_the_term_asked() -> None:
    from pifdesk.textnorm import tokens

    assert D.defined_term("(h) ‘Oral product’ means a cosmetic product", set(tokens("What counts as an oral product?")))
    assert not D.defined_term("(j) ‘Eye product’ means a cosmetic product", set(tokens("What counts as an oral product?")))
    assert not D.defined_term("No definition here.", set(tokens("What is an eye product?")))


def test_common_words_never_make_a_subject_absent(desk: Desk) -> None:
    """'Che cosa deve esserci dentro il PIF?': 'dentro' and 'esserci' are not a subject the sources must speak of."""
    _named, content = desk.subject_of("Se le avvertenze non entrano in etichetta, dove si possono riportare?")
    assert "entrano" not in content
    assert not desk.answer("Che cosa deve esserci dentro il PIF?").why.startswith("soggetto assente")
