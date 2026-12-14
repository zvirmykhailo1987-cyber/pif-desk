# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Classes of fault the fourth blind holdout showed, one test group per class (docs/DESIGN.md, "After the fourth blind
holdout"). Most tests run over the whole loaded slice, not over the cases seen: every PubChem name, every warning with a
threshold, every Annex IV colorant, every deleted row, every generated question.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

import pytest
from conftest import lines

from pifdesk import checks as C
from pifdesk import evals, retrieval
from pifdesk import producttype as pt
from pifdesk.desk import Desk, article_refs, entry_refs, fact_of
from pifdesk.paths import EVALS
from pifdesk.resolve import CERTAIN, DOUBTFUL
from pifdesk.synth import generate as gen
from pifdesk.synth import questions as Q

TODAY = "2026-11-01"


def check(desk: Desk, kind: str, rows: list[tuple[str, str, str]], label: str = "", on: str = TODAY, **fl: bool) -> Any:
    rest = Decimal(100) - sum(Decimal(p) for _, p, _ in rows)
    body = lines(("Aqua", str(rest), "solvente"), *rows)
    inci = ", ".join(t for t, _, _ in rows)
    return desk.checker.check(pt.Product(kind, **fl), body, label_it=f"Caso\nIngredienti: Aqua, {inci}\n{label}", date=on)


def current_entries(desk: Desk) -> list[tuple[str, str, int, dict[str, Any]]]:
    return [
        (r["annex"], r["ref"], r["entry_id"], json.loads(r["data"]))
        for r in desk.store.q(
            "SELECT e.annex, e.ref, ev.entry_id, ev.data FROM entry e JOIN entry_version ev ON ev.entry_id = e.id"
            " WHERE ev.valid_to IS NULL ORDER BY e.annex, e.ref"
        )
    ]


def certain_name(desk: Desk, entry_id: int) -> str:
    """A name of the entry's own ingredient that the resolver reads with certainty ('' when none)."""
    for r in desk.store.q(
        "SELECT value FROM ident WHERE entry_id = ? AND kind IN ('inci', 'chem') ORDER BY kind DESC", (entry_id,)
    ):
        if desk.resolver.resolve(r["value"]).status == CERTAIN:
            return str(r["value"])
    return ""


# ── 2. a PubChem synonym never resolves automatically ───────────────────────────────────────────────────────────────
def test_no_synonym_only_name_resolves_automatically(desk: Desk) -> None:
    """Every name that only PubChem gives (not the regulation, not the recorded synonyms) goes to a person at best:
    as written, in capitals and in lower case."""
    names: dict[str, str] = {}
    for r in desk.store.q("SELECT key, value FROM ident WHERE kind = 'pubchem'"):
        names.setdefault(r["key"], r["value"])
    only = {k: v for k, v in names.items() if k not in desk.resolver.by_key}
    assert len(only) > 5000  # the whole PubChem layer, not a sample
    auto = [form for v in only.values() for form in (v, v.upper(), v.lower()) if desk.resolver.resolve(form).status == CERTAIN]
    assert auto == []


def test_an_official_name_pubchem_gives_to_another_substance_goes_to_a_person(desk: Desk) -> None:
    """A chemical name of one row that PubChem gives to a substance with another CAS number is not certain; the
    INCI name of a row always wins (the regulation's own name)."""
    R = desk.resolver
    conflicts = [k for k, ids in R.by_key.items() if len(ids) == 1 and R.synonym_conflict(k, ids)]
    assert conflicts
    for k in conflicts:
        value = next(r["value"] for r in desk.store.q("SELECT value FROM ident WHERE key = ? LIMIT 1", (k,)))
        res = R.resolve(value)
        assert res.status != CERTAIN, value
        assert res.candidates and res.candidates[0].ingredient_id in R.by_key[k]  # the regulation's row first
    inci = next(k for k, ids in R.inci_of.items() if R.by_syn.get(k, set()) - ids)
    assert R.synonym_conflict(inci, R.inci_of[inci]) == set()


# ── 3. two typing errors go to a person, with the right first suggestion ──────────────────────────────────────────
def two_edits(name: str) -> str:
    letters = [i for i, ch in enumerate(name) if ch.isalpha()]
    w = list(name)
    for i, sub in ((letters[2], "q"), (letters[-3], "z")):
        w[i] = sub if w[i].lower() != sub else "x"
    return "".join(w)


def test_two_edit_typos_never_resolve_automatically(desk: Desk) -> None:
    rows = [r for r in desk.store.q("SELECT DISTINCT value, ingredient_id FROM ident WHERE kind = 'inci' AND entry_id IS NOT NULL")
            if sum(ch.isalpha() for ch in r["value"]) >= 8]  # fmt: skip
    assert len(rows) > 500
    statuses = []
    for r in rows:
        res = desk.resolver.resolve(two_edits(r["value"]))
        assert res.status != CERTAIN, r["value"]
        statuses.append(res.status == DOUBTFUL and res.candidates[0].ingredient_id == r["ingredient_id"])
    # to a person with the right first suggestion, except where both errors fall in one short word ('HC qluz No 2')
    assert sum(statuses) / len(statuses) > 0.95


@pytest.mark.parametrize("typo", ["Chhlorhexiine", "Geqanzal", "Fenossietanollo"])
def test_one_word_two_edit_typo_goes_to_a_person(desk: Desk, typo: str) -> None:
    res = desk.resolver.resolve(typo)
    assert res.status == DOUBTFUL and res.candidates


def test_holdout_format_states_the_names_truth() -> None:
    text = (EVALS / "HOLDOUT_FORMAT.md").read_text(encoding="utf-8")
    for needed in ("typo", "Italian", "trade name", "first suggestion", "two"):
        assert needed in text, needed


# ── 4. warnings that apply above a concentration; limits "as X" where the ingredient is X ──────────────────────────
def threshold_rows(desk: Desk) -> list[tuple[str, int, dict[str, Any], re.Match[str]]]:
    """Every warning line, English or Italian, that starts with a concentration ('Above 2 %:', 'Superiore al 2 %')."""
    out = []
    for annex, ref, eid, data in current_entries(desk):
        for c in data.get("conditions") or []:
            for col in ("warning", "warning_it"):
                for line in str(c.get(col) or "").splitlines():
                    sub = C._SUB.match(line)
                    m = C._ABOVE.match(line[sub.end() :] if sub else line)
                    if m:
                        out.append((f"{annex}/{ref}", eid, c, m))
    return out


def test_every_threshold_warning_is_read(desk: Desk) -> None:
    rows = threshold_rows(desk)
    assert {k for k, *_ in rows} >= {"III/4"}  # the slice has one such row, in both languages
    for _key, _eid, _c, m in rows:
        assert Decimal(m.group(1).replace(",", ".")) > 0


def test_no_warning_is_asked_under_its_threshold_over_the_slice(desk: Desk) -> None:
    """For every warning that starts 'Above N %', an ingredient weighed at half of N, in a product the row covers,
    gets no missing-warning finding from that row."""
    tried = 0
    for key, eid, cond, m in threshold_rows(desk):
        name = certain_name(desk, eid)
        if not name:
            continue
        thr = Decimal(m.group(1).replace(",", "."))
        for kind in pt.KINDS:
            product = pt.Product(kind)
            if C.match_condition(product, [cond])[0] is None:
                continue
            rep = check(desk, kind, [(name, str(thr / 2), "")])
            assert not any(f.cls == "missing_warning" and f.entry == key for f in rep.findings), (key, kind, name)
            tried += 1
            break
    assert tried >= 1


@pytest.mark.parametrize(("pct", "label", "want"), [
    ("1", "", set()),
    ("3", "", {"missing_warning"}),
    ("3", "Contiene ammoniaca.", set()),
    ("7", "Contiene ammoniaca.", {"over_limit"}),
])  # fmt: skip
def test_ammonia_is_its_own_species(desk: Desk, pct: str, label: str, want: set[str]) -> None:
    """III/4: 'Maximum concentration: 6 % (as NH3)'; 'Warnings: Above 2 %: Contains ammonia'. Ammonia is NH3."""
    rep = check(desk, "hair_dye", [("Ammonia", pct, "alcalinizzante")], label)
    assert {f.cls for f in rep.findings if f.entry == "III/4" and f.cls != "info"} == want


def test_same_species_reads_formulas_and_salts() -> None:
    assert C.same_species("NH3", "Ammonia", [], {"7664-41-7"}, "6 % (as NH3)")
    assert not C.same_species("Zinc", "Zinc Acetate", [], set())
    assert not C.same_species("Strontium", "Strontium Chloride", [], set())
    assert C.same_species("Salicylic acid", "Salicylic Acid", [], set())


def test_every_expressed_as_species_is_decided_or_unknown(desk: Desk) -> None:
    """Over every limit 'as X' in the slice: the ingredient itself is X (same_species), or a factor from primary data
    converts it, or the finding is 'unknown'; never a silent pass."""
    seen = 0
    for annex, ref, eid, data in current_entries(desk):
        for c in data.get("conditions") or []:
            m = re.search(r"\((?:as|expressed as)\s+([^)]+)\)", str(c.get("max_text") or ""))
            name = certain_name(desk, eid) if m else ""
            if not name:
                continue
            kind = next((k for k in pt.KINDS if C.match_condition(pt.Product(k), [c])[0] is not None), "")
            if not kind:
                continue
            rep = check(desk, kind, [(name, "50", "")], on="2030-01-01")  # the current wording, footnote dates passed
            mine = {f.cls for f in rep.findings if f.entry == f"{annex}/{ref}"}
            assert mine & {"over_limit", "unknown", "condition", "prohibited"}, (annex, ref, name, kind)
            seen += 1
    assert seen >= 5


# ── 5. Annex IV colorants and product-type rows: condition or nothing, unknown only when undecidable ───────────────
IV_KINDS = ["lipstick", "mascara", "eye_shadow", "face_cream", "body_lotion", "shampoo", "shower_gel", "toothpaste",
            "nail_polish", "face_powder"]  # fmt: skip


def test_annex_iv_columns_are_all_read(desk: Desk) -> None:
    texts = [str(c.get("product_type") or "") for a, _r, _e, d in current_entries(desk) if a == "IV" for c in d["conditions"]]
    assert any("Rinse-off" in t for t in texts)
    assert any("eye products" in t for t in texts)
    assert any("mucous membranes" in t for t in texts)
    assert sum(1 for a, _r, _e, d in current_entries(desk) if a == "IV" for c in d["conditions"] if c.get("max_text")) >= 1


def test_annex_iv_over_the_slice_gives_condition_or_nothing(desk: Desk) -> None:
    """Every Annex IV colorant in every product kind: the field of application decides, so the answer is a condition
    or nothing. 'Unknown' only where the text itself does not decide (mucous membranes for an eye product: only the
    rim of the eye is a mucous membrane)."""
    undecided = []
    for annex, ref, eid, data in current_entries(desk):
        inci = str(data.get("inci") or "")
        if (
            annex != "IV"
            or not inci.isdigit()
            or any(pt.is_deleted(str(c.get("product_type") or "")) for c in data["conditions"])
        ):
            continue
        conds = " ".join(str(c.get("product_type") or "") for c in data["conditions"])
        for kind in IV_KINDS:
            rep = check(desk, kind, [(f"CI {inci}", "0.01", "colorante")])
            classes = {f.cls for f in rep.findings if f.entry == f"IV/{ref}"}
            if "unknown" in classes:
                undecided.append((ref, kind))
                assert "mucous" in conds and pt.KINDS[kind].areas & {"eyes"}, (ref, kind, conds)
            if "Rinse-off products" in conds and len(data["conditions"]) == 1:
                assert ("condition" in classes) == (not pt.KINDS[kind].rinse_off), (ref, kind)
    assert len(undecided) < 40


@pytest.mark.parametrize(("kind", "name", "want"), [
    ("lipstick", "CI 15800", {"condition"}),
    ("body_lotion", "CI 15800", set()),
    ("face_cream", "CI 10006", {"condition"}),
    ("shower_gel", "CI 10006", set()),
    ("mascara", "CI 15510", {"condition"}),
    ("face_cream", "CI 15510", set()),
])  # fmt: skip
def test_annex_iv_field_of_application(desk: Desk, kind: str, name: str, want: set[str]) -> None:
    rep = check(desk, kind, [(name, "0.5", "colorante")])
    assert {f.cls for f in rep.findings if f.entry.startswith("IV/") and f.cls != "info"} == want


@pytest.mark.parametrize(("kind", "pct", "want"), [
    ("face_cream", "3", {"over_limit"}),
    ("body_lotion", "2", set()),
    ("shampoo", "3", set()),
    ("toothpaste", "2", {"condition"}),
    ("mascara", "1", {"condition"}),
])  # fmt: skip
def test_ethoxydiglycol_rows_follow_the_product_type(desk: Desk, kind: str, pct: str, want: set[str]) -> None:
    """III/297: (c) rinse-off 10 %, (d) other non-spray products 2,6 %; 'Not to be used in eye products and oral
    products'. The product type decides each case."""
    rep = check(desk, kind, [("Ethoxydiglycol", pct, "solvente")])
    assert {f.cls for f in rep.findings if f.entry == "III/297" and f.cls != "info"} == want


def test_deleted_rows_regulate_nothing(desk: Desk) -> None:
    for annex, ref, _eid, data in current_entries(desk):
        if data["conditions"] and all(
            pt.is_deleted(str(c.get("product_type") or c.get("max_text") or "")) for c in data["conditions"]
        ):
            for kind in ("face_cream", "shampoo"):
                assert pt.covers(str(data["conditions"][0].get("product_type") or ""), pt.Product(kind)) is False, (annex, ref)


@pytest.mark.parametrize(("text", "kind", "want"), [
    ("Rinse-off products", "lipstick", False),
    ("Rinse-off products", "shampoo", True),
    ("Not to be used in eye products", "mascara", False),
    ("Not to be used in products applied on mucous membranes", "toothpaste", False),
    ("Not to be used in products applied on mucous membranes", "body_lotion", True),
    ("Not to be used in products applied on mucous membranes", "mascara", None),
    ("Moved or deleted", "face_cream", False),
])  # fmt: skip
def test_product_type_vocabulary(text: str, kind: str, want: bool | None) -> None:
    assert pt.covers(text, pt.Product(kind)) is want


def test_round4_extras_are_in_the_dev_set() -> None:
    texts = {line[0] for x in gen.EXTRAS for line in x["lines"]}
    assert {"Ammonia", "Ethoxydiglycol", "CI 15800", "CI 10006", "CI 15510"} <= texts


# ── 1. questions: subject, kind of fact, source, refusal ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("q", "fact"), [
    ("Qual è la concentrazione massima di fenossietanolo?", "limit"),
    ("Which warnings must be printed on the label for BHT?", "warning"),
    ("In quali prodotti si può usare il fenossietanolo?", "product_type"),
    ("Da quando è vietato il 4-MBC?", "date"),
    ("Is Lilial banned in cosmetics?", "status"),
    ("What NOAEL did the SCCS use for salicylic acid?", "opinion"),
])  # fmt: skip
def test_fact_of(q: str, fact: str) -> None:
    assert fact_of(q) == fact


def test_entry_and_article_refs() -> None:
    assert entry_refs("Qual è il limite della voce 98 dell'allegato III?") == ["III/98"]
    assert entry_refs("What does Annex V entry 29 allow?") == ["V/29"]
    assert entry_refs("Cosa dice III/98?") == ["III/98"]
    assert entry_refs("Qual è il limite dell'acido salicilico?") == []
    assert article_refs("Cosa dice l'articolo 14?") == ["art14"]
    assert article_refs("Cosa deve dichiarare la conclusione della parte B?") == ["annexI.B"]


def test_entry_text_carries_the_list_and_the_footnotes(desk: Desk) -> None:
    text = desk.index.by_id["II/1730"].text
    assert "Elenco: sostanze vietate" in text and "List: prohibited substances" in text
    assert "Note: From 1 May 2025" in text
    data = {"inci": "X", "conditions": [], "notes": [{"text": "From 1 May 2025 …"}]}
    assert "Nota:" not in retrieval.entry_text("II", "1", data, "it")  # the footnotes are English: not as Italian


@pytest.mark.parametrize(("q", "src"), [
    ("Qual è la concentrazione massima di fenossietanolo?", "V/29"),
    ("Qual è il limite della voce 98 dell'allegato III per i prodotti da risciacquare per capelli?", "III/98"),
    ("What is the maximum concentration of 122-99-6?", "V/29"),
    ("Da quando è vietato il 4-Methylbenzylidene Camphor?", "II/1730"),
    ("Che limite c'è per BHT?", "III/325"),
    ("How much 2-Ethylhexyl 4-methoxycinnamate/Octinoxate is allowed?", "VI/12"),
    ("Is salicylic acid allowed as a preservative?", "V/3"),
    ("Quali sostanze non possono essere contenute nei cosmetici secondo l'articolo 14?", "art14"),
])  # fmt: skip
def test_subject_picks_the_source(desk: Desk, q: str, src: str) -> None:
    a = desk.answer(q)
    assert not a.refused, a.why
    assert any(evals.source_ok(c.source, [src]) for s in a.sentences if s.kept for c in s.citations)


@pytest.mark.parametrize("q", [
    "Quali avvertenze vanno in etichetta per il fenossietanolo?",  # V/29 has no warning
    "Cosa conclude il parere SCCS sul fenossietanolo?",  # no opinion on it in the slice
    "Da quando si applica la restrizione su Allyl phenoxyacetate?",  # no date in its row
    "Qual è la concentrazione massima di caffeina?",  # not in the sources
    "What does the FDA require for cosmetic labels in the United States?",
])  # fmt: skip
def test_near_misses_and_absent_subjects_are_refused(desk: Desk, q: str) -> None:
    a = desk.answer(q)
    assert a.refused and a.why


def test_longest_name_wins_in_mentions(desk: Desk) -> None:
    found = desk.mentions("Che limite c'è per Ammonium Silver Zinc Aluminium Silicate?")
    assert len(found) == 1 and found[0][2] == "ammonium silver zinc aluminium silicate"
    assert desk.mentions("Qual è il limite dell'omosalato?")  # the elided article is a word of its own


def test_generated_questions_are_deterministic_and_split_by_subject(desk: Desk) -> None:
    a = Q.generate(desk.store, desk.corpus_words())
    b = Q.generate(desk.store, desk.corpus_words())
    assert a == b and len(a) > 300
    splits: dict[str, set[str]] = {}
    for q in a:
        splits.setdefault(q["subject"], set()).add(q["split"])
    assert all(len(s) == 1 for s in splits.values())  # two wordings of one subject never on both sides
    fams = {q["family"] for q in a}
    assert {"entry", "near_miss", "absent_substance", "absent_topic", "article"} <= fams
    forms = {q["form"] for q in a if q["family"] == "entry"}
    assert {"inci", "cas", "entry"} <= forms and forms & {"chem", "it"}
    assert {q["question"].split()[0] for q in a} & {"What", "Which", "How"}  # English wording too


def test_committed_question_set_matches_its_truth(desk: Desk) -> None:
    """The committed set (evals/dev/qa-generated.json) names only sources that exist, and its truth comes from the
    data's columns: every entry question's sources hold the fact asked."""
    qs = evals.dev_generated_qa()
    t = Q.Truth(desk.store)
    assert len(qs) > 300
    for q in qs:
        for e in q["expect"]:
            if "/" in e and not e.startswith("SCCS"):
                assert e in desk.index.by_id, e
                assert q["fact"] in t.facts[e], (q["id"], e)


def test_qa_rates_report_both_splits(desk: Desk) -> None:
    qs = [q for q in evals.dev_generated_qa() if q["family"] == "entry"][:6]
    qs += [q for q in evals.dev_generated_qa() if q["family"] == "absent_topic"][:4]
    out = evals.qa_rates(desk, qs)
    for split in {q["split"] for q in qs}:
        assert {"refused_answerable_rate", "refused_silent_rate", "right_source_rate", "by_family"} <= set(out[split])


@pytest.mark.parametrize(("typo", "meant"), [("Camfor", "Camphor"), ("Glioxal", "Glyoxal")])
def test_short_name_spelled_as_it_sounds_goes_to_a_person(desk: Desk, typo: str, meant: str) -> None:
    """'ph' written 'f' is two edits in a name under 8 characters: found by sound, not by the edit budget."""
    res = desk.resolver.resolve(typo)
    assert res.status == DOUBTFUL and res.candidates[0].name == meant
