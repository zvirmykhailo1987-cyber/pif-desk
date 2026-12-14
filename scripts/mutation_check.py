# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Break the code on purpose and check that the tests notice. Writes docs/mutation-results.json.

Coverage says a line ran; this says a test fails when the line is wrong. Each mutation removes one guarantee from a
temporary copy of the project and the suite runs against that copy (fast Hypothesis profile, stop at the first
failure). A mutation nothing catches is reported as SURVIVED: the fix is a missing test, never deleting the mutation.

    python scripts/mutation_check.py           # all mutations
    python scripts/mutation_check.py --check   # only verify every mutation still applies exactly once
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess  # nosec B404 - runs this repository's own test suite only
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable
SKIP = {
    ".venv",
    ".git",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".hypothesis",
    "raw",
    "docs",
    ".coverage",
    "var",
}
# test files in the order that catches most mutations soonest (the slow property tests last)
ORDER = ["tests/test_round5.py", "tests/test_round4.py", "tests/test_round3.py","tests/test_scope_dates.py", "tests/test_store_checks.py", "tests/test_ingestion.py", "tests/test_core.py", "tests/test_graph_layout.py", "tests/test_pipeline.py", "tests/test_model_layer.py",
         "tests/test_web.py", "tests/test_full_cycle.py", "tests/test_live.py", "tests/test_sources_deploy.py", "tests/test_reverse.py",
         "tests/test_hostile.py"]  # fmt: skip

C, P, R, S, T, D = (
    "src/pifdesk/checks.py", "src/pifdesk/producttype.py", "src/pifdesk/resolve.py", "src/pifdesk/store.py", "src/pifdesk/textnorm.py",
    "src/pifdesk/drafting.py",
)  # fmt: skip
MUTATIONS = [
    (
        "Over the limit is judged on the supplier's upper bound",
        C,
        "                elif lo > limit:",
        "                elif hi > limit:",
    ),
    ("A supplier range across the limit is not reported", C, "                elif hi > limit:", "                elif False:"),
    ("Annex II is ignored", C, '            if e.annex == "II":', '            if e.annex == "XX":'),
    ("A formula that does not add up to 100 % passes", C, "if total is not None and total != HUNDRED:", "if False:"),
    (
        "Annex V applies whatever the ingredient is used for",
        C,
        "            if fn and fn not in g.functions:",
        "            if False:",
    ),
    (
        "Annex III and V both govern a preservative",
        C,
        # round 5: the guarantee moved to the function-dependent rows (an Annex III row 'other than inhibiting
        # micro-organisms' with an Annex V twin is skipped when the declared function is the Annex V one)
        '            if e.annex == "III" and e.key in by_function and (not g.functions or by_function[e.key] & set(g.functions)):',
        '            if e.annex == "III" and e.key in by_function and not g.functions:',
    ),
    (
        "Mandatory warnings are not checked",
        C,
        "        required = [s for s, scope in items if scope is True and not label_has(label_it, s)]",
        "        required = []",
    ),
    (
        "A limit 'expressed as' another species is not converted",
        C,
        "                lo, hi = g.lo * factor, g.hi * factor",
        "                lo, hi = g.lo, g.hi",
    ),
    (
        "A person's confirmation of a name is ignored",
        C,
        "            if res.status != CERTAIN and chosen is not None:",
        "            if False:",
    ),
    (
        "A fragrance allergen above its threshold need not be listed",
        C,
        "                if g.lo > t:",
        "                if g.lo > t * 1000:",
    ),
    (
        "Annex II's own exceptions are ignored",
        C,
        "                if named and not {x.key for x in named} <= outside:",
        "                if False:",
    ),
    (
        "Conditions of use (children, oral, spray) are not checked",
        C,
        "            elif (hit := pt.violates3(r, product)) is True:",
        "            elif (hit := pt.violates3(r, product)) is True and False:",
    ),
    (
        "An unknown product type is taken as covered",
        C,
        "        if a is None:\n            unsure",
        "        if a is None and False:\n            unsure",
    ),
    (
        "'Except' clauses are read backwards",
        P,
        "        if hit is True:\n            return False",
        "        if hit is False:\n            return False",
    ),
    (
        "Unknown annex wording counts as understood",
        P,
        "            any_unknown = True\n            continue",
        "            continue",
    ),
    (
        "Rinse-off and leave-on are swapped",
        P,
        '        if term == "rinse_off":\n            return k.rinse_off',
        '        if term == "rinse_off":\n            return not k.rinse_off',
    ),
    (
        "'Other products' is never recognised",
        P,
        "def is_other(text: str) -> bool:\n    return bool(",
        "def is_other(text: str) -> bool:\n    return False and bool(",
    ),
    (
        "ppm is read as per mille",
        "src/pifdesk/units.py",
        '(re.compile(rf"^{_NUM}\\s*ppm$"), Decimal("0.0001")),',
        '(re.compile(rf"^{_NUM}\\s*ppm$"), Decimal("0.001")),',
    ),
    (
        "Concentrations above 100 % are accepted",
        "src/pifdesk/units.py",
        "            return pct if pct <= HUNDRED else None",
        "            return pct",
    ),
    (
        "The CAS check digit is computed modulo 11",
        T,
        "    return sum((i + 1) * int(d) for i, d in enumerate(digits)) % 10 == int(m.group(3))",
        "    return sum((i + 1) * int(d) for i, d in enumerate(digits)) % 11 == int(m.group(3))",
    ),
    (
        "A two-letter quote counts as a quote",
        T,
        "    return len(q) >= 8 and q in norm_quote(passage)",
        "    return q in norm_quote(passage)",
    ),
    (
        "A typo is accepted without a person",
        R,
        'return Resolution(\n                text, cas, DOUBTFUL, None, "", f"grafia vicina',
        'return Resolution(\n                text, cas, CERTAIN, next(iter(ids)), "", f"grafia vicina',
    ),
    (
        "A CAS number with a wrong check digit is trusted",
        R,
        "            if cas_valid(cas):\n                cas_ids",
        "            if True:\n                cas_ids",
    ),
    (
        "Name and CAS that disagree are accepted",
        R,
        "        if name_ids and cas_ids:",
        "        if name_ids and cas_ids and False:",
    ),
    (
        "An unchanged entry gets a new version at every load",
        S,
        '                if open_v and open_v["hash"] == h:',
        "                if False:",
    ),
    ("An entry removed from the law stays open", S, '                if r["entry_id"] not in seen:', "                if False:"),
    (
        "A version is not in force on its own date",
        S,
        "WHERE version_date <= ? ORDER BY version_date DESC",
        "WHERE version_date < ? ORDER BY version_date DESC",
    ),
    (
        "A closed version is still in force on its closing date",
        S,
        "    if chosen.valid_to and chosen.valid_to <= date and not later:",
        "    if chosen.valid_to and chosen.valid_to < date and not later:",
    ),
    ("An older version can be loaded after a newer one", S, 'if latest and latest["d"] and latest["d"] > vdate:', "if False:"),
    (
        "The 1 % line does not bind the ingredients above it",
        "src/pifdesk/reverse.py",
        "            lo[i] = max(lo[i], ONE)",
        "            lo[i] = lo[i]",
    ),
    (
        "The descending order is not propagated",
        "src/pifdesk/reverse.py",
        "        hi[chain[a]] = min(hi[chain[a]], hi[chain[a - 1]])",
        "        pass",
    ),
    (
        "Colorants are taken as ordinary ingredients",
        "src/pifdesk/reverse.py",
        "colorant=in_maycontain or bool(_CI.match(s))",
        "colorant=in_maycontain",
    ),
    (
        "Numbers in a sentence are not checked against the sources",
        D,
        "    missing = numbers_in(x.text) - numbers_in(cited)",
        "    missing: set[str] = set()",
    ),
    ("Quotes are not checked against the cited text", D, "        if not quote_in(c.quote, text):", "        if False:"),
    (
        "A source that was never retrieved is accepted",
        D,
        "        text = d.sources.get(c.source)",
        "        text = d.sources.get(c.source, c.quote + ' ' + c.quote)",
    ),
    (
        "A sentence without citation is kept",
        D,
        '    if not x.citations:\n        return False, "nessuna citazione"',
        '    if not x.citations:\n        return True, "nessuna citazione"',
    ),
    (
        "The audit hash leaves out the payload",
        "src/pifdesk/audit.py",
        '"|".join((prev, at, actor, action, payload))',
        '"|".join((prev, at, actor, action))',
    ),
    (
        "The audit chain does not check the link to the previous row",
        "src/pifdesk/audit.py",
        '        if r["prev"] != prev or digest(',
        "        if digest(",
    ),
    (
        "Doubtful names do not stop the run",
        "src/pifdesk/pipeline.py",
        '        if state["pending"]:\n            return "resolve", "waiting"',
        '        if False:\n            return "resolve", "waiting"',
    ),
    (
        "The run ends when any section is reviewed",
        "src/pifdesk/pipeline.py",
        'if all(s["id"] in state["reviews"]',
        'if any(s["id"] in state["reviews"]',
    ),
    (
        "A real model is called with calls switched off",
        "src/pifdesk/llm.py",
        'if self.replay_only and self.provider.name != "fake":',
        "if False:",
    ),
    (
        "The spend cap is not enforced",
        "src/pifdesk/llm.py",
        "            if self.spent_usd + worst > self.max_usd:",
        "            if False:",
    ),
    (
        "Strict JSON schemas allow extra properties",
        "src/pifdesk/llm.py",
        '        out["additionalProperties"] = False',
        '        out["additionalProperties"] = True',
    ),
    (
        "CSRF tokens are not checked",
        "src/pifdesk/web.py",
        '        if not hmac.compare_digest(csrf_for(ws).encode(), (token or "").encode()):',
        "        if False:",
    ),
    (
        "Pages may run scripts",
        "src/pifdesk/web.py",
        "script = f\"'nonce-{nonce}'\" if nonce else \"'none'\"",
        "script = f\"'nonce-{nonce}'\" if nonce else \"'self'\"",
    ),
    (
        "One session can open another session's products",
        "src/pifdesk/desk.py",
        'r = self.store.one("SELECT * FROM product WHERE ws = ? AND id = ?", (ws, pid))',
        'r = self.store.one("SELECT * FROM product WHERE (ws = ? OR 1) AND id = ?", (ws, pid))',
    ),
    (
        "The request body limit is not enforced",
        "src/pifdesk/web.py",
        "int(declared) > MAX_BODY)",
        "int(declared) > MAX_BODY * 1000)",
    ),
    (
        "A full-width marker row does not consume rowspans",
        "src/pifdesk/sources/eurlex.py",
        "                if left <= 1:\n                    del carry[c]\n                else:\n                    carry[c] = (el, left - 1)\n            rows.append(([tds[0]]",
        "                pass\n            rows.append(([tds[0]]",
    ),
    (
        "Footnote calls stay inside the substance names",
        "src/pifdesk/sources/eurlex.py",
        '        if tag(x) == "a" and ((x.get("href") or "").startswith("#") or is_marker(x)):',
        '        if tag(x) == "a" and is_marker(x):',
    ),
    (
        "The export loses its draft stamp",
        "src/pifdesk/export.py",
        '        ("stamp", STAMP),\n        ("title"',
        '        ("p", ""),\n        ("title"',
    ),
    ("The HTML export does not escape", "src/pifdesk/export.py", "        t = escape(text)", "        t = text"),
    (
        "The rules answerer answers when the sources are silent",
        "src/pifdesk/desk.py",
        "        if best is None or best[3] < QA_MIN_COVER or best[4] < QA_MIN_SHARED:",
        "        if best is None:",
    ),
    (
        "'Could exceed' and 'certainly exceeds' are swapped",
        "src/pifdesk/desk.py",
        '"supera certamente" if bound == "lo" else "potrebbe superare"',
        '"potrebbe superare" if bound == "lo" else "supera certamente"',
    ),
    (
        "Graph rows are drawn on top of each other",
        "src/pifdesk/charts.py",
        "TREE_W, TREE_ROW, TREE_TOP, TREE_X0, TREE_INDENT, TREE_FONT = 400, 26, 20, 14, 22, 13",
        "TREE_W, TREE_ROW, TREE_TOP, TREE_X0, TREE_INDENT, TREE_FONT = 400, 8, 20, 14, 22, 13",
    ),
    (
        "Long graph labels run out of the drawing",
        "src/pifdesk/charts.py",
        '        text = full if len(full) <= room else full[: room - 1].rstrip() + "…"',
        "        text = full",
    ),
    (
        "Acts keep their long titles in the graph",
        "src/pifdesk/charts.py",
        '            return f"Reg. (UE) {m.group(1)}"',
        "            return label",
    ),
    (
        "Extended thinking is left to the model's default",
        "src/pifdesk/llm.py",
        '            "thinking": {"type": "disabled"},\n',
        "",
    ),
    ("An empty answer is accepted", "src/pifdesk/llm.py", "        if not text.strip():", "        if False:"),
    (
        "429 and 5xx are not retried",
        "src/pifdesk/llm.py",
        "            if r.status_code in RETRY_STATUS and attempt < self.max_retries:",
        "            if False:",
    ),
    (
        "The shared ledger does not enforce its cap",
        "src/pifdesk/llm.py",
        "            if spent + usd > self.cap_usd:",
        "            if False:",
    ),
    (
        "Failures are not kept for the replay",
        "src/pifdesk/llm.py",
        "            if self.record_failures:  # billed or not",
        "            if False:  # billed or not",
    ),
    ("A live run starts above its cap", "src/pifdesk/live.py", "    if worst > max_usd and not verify:", "    if False:"),
    # ── after the blind holdout: one or more per class of defect fixed ──
    (
        "An ingredient missing from the loaded data is an alarm again",
        C,
        "            if res.status == NONE and not readable_name(c.text):",
        "            if res.status == NONE:",
    ),
    (
        "A line that is not a name is taken as an ordinary ingredient",
        C,
        "    return 0 < len(t) <= 80 and len(t.split()) <= 8 and bool(_NAME_CHARS.match(t)) and any(ch.isalpha() for ch in t)",
        "    return True",
    ),
    ("The product does not say what was not checked", C, "        if self.unlisted:", "        if False:"),
    (
        "A doubtful name of an unregulated ingredient is an alarm",
        C,
        "                and not any(self.store.entries_of(x.ingredient_id, date) for x in res.candidates)",
        "                and False",
    ),
    (
        "An amendment marker in the reference cell is ignored",
        "src/pifdesk/sources/eurlex.py",
        '            if own_marker:\n                marker, note = own_marker, ""',
        '            if False:\n                marker, note = own_marker, ""',
    ),
    (
        "A row that fills every column inherits cells from the rows above",
        "src/pifdesk/sources/eurlex.py",
        "            carry.clear()  # a row",
        "            pass  # a row",
    ),
    (
        "Shared 'For (a) and (b):' text goes to one condition only",
        "src/pifdesk/sources/eurlex.py",
        '        shared = _FOR.match(re.sub(r"(\\(?[a-z]\\))\\s+(?:and|or|e|o)\\s+(?=\\(?[a-z]\\))", r"\\1 ", p))',
        "        shared = None",
    ),
    (
        "Conditions lettered only in 'Other' and the warnings are lost",
        "src/pifdesk/sources/eurlex.py",
        ' or sorted({k for c in cells for k in c if k != "*"})',
        " or []",
    ),
    (
        "Parts of a condition written in another row are dropped",
        "src/pifdesk/sources/eurlex.py",
        '    extra = sorted({k for c in cells[2:] for k in c if k != "*"} - set(letters))',
        "    extra: list[str] = []",
    ),
    (
        "Italian '8 a' / '23 bis' rows are not matched to '8a' / '23a'",
        "src/pifdesk/sources/eurlex.py",
        '        ref_text = latin_suffix(texts[cols["ref"]].strip())',
        '        ref_text = texts[cols["ref"]].strip()',
    ),
    (
        "Roman sub-items are read as conditions",
        "src/pifdesk/sources/eurlex.py",
        "    roman = any(",
        "    roman = False and any(",
    ),
    (
        "Limits written in the 'Other' column are not read",
        C,
        "            limit, words = limit_in_other(other_text)",
        '            limit, words = None, ""',
    ),
    (
        "A limit after oxidative mixing is applied to the product as sold",
        C,
        "                after_mixing = bool(re.search(",
        "                after_mixing = False and bool(re.search(",
    ),
    (
        "A translated name may take a name the English text gives another entry",
        S,
        '(kind == "it" and claimed.get(k, eid) != eid)',
        "(False)",
    ),
    (
        "Fragments of systematic names become names",
        S,
        "        if plausible_name(x):\n            kept.setdefault",
        "        if True:\n            kept.setdefault",
    ),
    (
        "Names that sound alike are not offered to a person",
        R,
        "        out = [(1, k) for k in sorted(self.by_sound.get(sound(key), set())) if k != key]",
        "        out = [(1, k) for k in [] if k != key]",
    ),
    (
        "Two different short words are taken for a typing error",
        R,
        "            if d == 2 and not self.word_by_word(text, k):",
        "            if False:",
    ),
    (
        "Only the exact wording of a warning is accepted",
        C,
        "    return sum(1 for x in words if _word_on_label(x, have)) / len(words) >= WARNING_COVERAGE",
        "    return w in norm_quote(label)",
    ),
    (
        "A warning in the English official wording is not accepted",
        C,
        '    if matched.get("warning"):\n        langs.append(',
        "    if False:\n        langs.append(",
    ),
    (
        "Entries of the same substance for other product types are applied",
        C,
        "            if e.annex in covering and match_condition(product, conds)[0] is None:\n                continue",
        "            if False:\n                continue",
    ),
    ("Exceptions to a restriction are ignored", P, "    if any(p.has(x) for x in r.exceptions):", "    if False:"),
    (
        "The age in a restriction is ignored",
        P,
        "    if r.age is not None and not (p.children_u3 and r.age >= 3):",
        "    if False:",
    ),
    ("'Not to be used in …' sentences are not read", P, "        out += not_in(sentence)", "        out += []"),
    (
        "The answerer ignores which substance the question is about",
        "src/pifdesk/desk.py",
        "            if about and not any(ws <= doc_words for names in about for ws in names):",
        "                if False:",
    ),
    (
        "The answerer ignores the hybrid ranking of the sources",
        "src/pifdesk/desk.py",
        "                score = cover + QA_DOC_WEIGHT * h.score / top - QA_RANK_PENALTY * rank",
        "                score = cover",
    ),
    (
        "Everyday wording is not mapped to the regulation's words",
        "src/pifdesk/retrieval.py",
        "    extra += [v for k, v in EXPAND_PHRASES.items() if k in f]",
        "    extra += []",
    ),
    # the second blind holdout's classes (tests/test_scope_dates.py)
    (
        "A footnote's application date is ignored",
        S,
        "    if placed and (previous is None or placed > previous.valid_from):",
        "    if False:",
    ),
    (
        "'Until' a date is read as 'from' that date",
        "src/pifdesk/sources/eurlex.py",
        '        out["placed_from"] = next_day(iso_date(m.group(1)))',
        '        out["placed_from"] = iso_date(m.group(1))',
    ),
    (
        "A range of condition letters '(a) to (e)' is not expanded",
        "src/pifdesk/sources/eurlex.py",
        "        p = RANGE.sub(expand_range, p)",
        "        p = p",
    ),
    (
        "A qualifier copied to every row in one language is not flagged",
        "src/pifdesk/sources/slice.py",
        "        if en_p != it_p:",
        "        if False:",
    ),
    (
        "A warning its footnote limits to children's products is required on every product",
        C,
        "        if not product.children_u3:\n            return False",
        "        if False:\n            return False",
    ),
    ("Editorial text ('Da stampare sull'etichetta') counts as a warning", C, '    t = _EDITORIAL.sub(" ", t)', "    t = t"),
    (
        "A typo in the official warning text breaks the match",
        C,
        "    return any(h[:1] == word[:1] and abs(len(h) - len(word)) <= 1 and damerau(word, h, 2) <= 1 for h in have if len(h) >= 4)",
        "    return False",
    ),
    (
        "A conversion factor is not computed from the stored molecular weights",
        C,
        '        factor = Decimal(c["species_mw"]) * int(c["units"]) / Decimal(c["ingredient_mw"])',
        "        factor = Decimal(1)",
    ),
    (
        "The mixing ratio on the label is ignored",
        C,
        "                if after_mixing and ratio is not None:",
        "                if False:",
    ),
    ("The acid's and the salts' conditions are mixed (V/3)", C, "    return mine or conds", "    return conds"),
    ("A less specific name is matched automatically", S, "    return bool(a) and a < b", "    return False"),
    (
        "Group entries without INCI or CAS are not matched",
        R,
        "            if folded and certain.search(folded):",
        "            if False:",
    ),
    (
        "A limit asked for a substance the data does not know is answered",
        "src/pifdesk/desk.py",
        "            if any(not named_in(n, doc_words) for n in named) or (key and not word_seen(key, doc_words)):",
        "            if any(not named_in(n, doc_words) for n in named):",
    ),
    # round 3
    (
        "An Annex III exception covers every product (Art. 14 scope ignored)",
        C,
        "                if named and not {x.key for x in named} <= outside:",
        "                if named:",
    ),
    (
        "'Other products' applies after a row that could not be read",
        C,
        '            if unsure and pt.is_other(c.get("product_type", "")):',
        "            if False:",
    ),
    (
        "A warning lead-in does not limit the lines after it",
        C,
        "                lead = lead_in_scope(got.group(1), product, g, label)",
        "                lead = True",
    ),
    (
        "An ordinary ingredient is reported as a certain match",
        R,
        "        if r.status == CERTAIN and r.ingredient_id in self.ordinary:",
        "        if False:",
    ),
    (
        "A generic word alone identifies a substance",
        R,
        "        if key and words_in and words_in <= GENERIC:",
        "        if False:",
    ),
    (
        "A PubChem synonym is matched automatically",
        R,
        'text, cas, DOUBTFUL, None, "", "sinonimo da PubChem',
        'text, cas, CERTAIN, next(iter(syn)), "", "sinonimo da PubChem',
    ),
    (
        "A bracketed exception inside a product type is ignored",
        P,
        '        r = covers(_BRACKET_EXCEPT.sub(" ", alt), p)',
        "        r = covers(alt, p)",
    ),
    (
        "A question about something outside the corpus is answered",
        "src/pifdesk/desk.py",
        "        if any(not named_in(n, corpus) for n in named) or (unseen and len(unseen) > QA_MAX_UNSEEN * len(content)):",
        "        if False:",
    ),
    # round 4
    (
        "An entry that does not state the fact asked answers (a warning asked of a row without one)",
        "src/pifdesk/desk.py",
        "        keys = [k for k in keys if self.fact_lines(k, fact)]",
        "        keys = keys or []",
    ),
    (
        "An entry number in the question does not choose the source",
        "src/pifdesk/desk.py",
        "        refs = [r for r in entry_refs(question) if r in self.index.by_id]",
        "        refs = []",
    ),
    (
        "A two-letter typo of a long name is not suggested",
        R,
        "        cap = 1 if len(key) < 8 else 2",
        "        cap = 1",
    ),
    (
        "A warning that binds above a concentration is asked below it (ammonia above 2 %)",
        C,
        "                at = threshold_scope(above, g)",
        "                at = True",
    ),
    (
        "A limit 'as NH3' is not read as the ingredient itself when its formula is NH3",
        C,
        "    return bool(want) and any(IDENTITIES.get(c) == want for c in cas)",
        "    return False",
    ),
    (
        "'Moved or deleted' rows still regulate",
        P,
        '    return bool(re.match(r"^\\s*(?:moved or deleted|deleted|moved)\\s*\\.?\\s*$", fold(text)))',
        "    return False",
    ),
    (
        "Mucous membranes are decided for an eye product (undecidable from the text)",
        P,
        '            return True if k.areas & {"oral", "lips"} else (None if "eyes" in k.areas else False)',
        '            return True if k.areas & {"oral", "lips"} else False',
    ),
    # round 5
    (
        "An Annex II row for another form of the substance fires on the CAS number alone",
        C,
        "        other_form = [e for e in entries if e not in own and other_form_entry(e, g, own)]",
        "        other_form = []",
    ),
    (
        "A function-dependent Annex III row applies when no function is given",
        C,
        '            if e.annex == "III" and e.key in by_function and (not g.functions or by_function[e.key] & set(g.functions)):',
        '            if e.annex == "III" and e.key in by_function and by_function[e.key] & set(g.functions):',
    ),
    (
        "A line that is not the name of one ingredient is not flagged",
        C,
        '            why = "" if res.status == CERTAIN else not_one_ingredient(c.text)',
        '            why = ""',
    ),
    (
        "Lettered product types bind only the substance printed on their row",
        C,
        '    if len({tuple(c.get("substances") or []) for c in lettered}) > 1:',
        "    if False:",
    ),
    (
        "A product heading before a warning ('For leave-on products …:') is not read as its scope",
        C,
        "        head = _HEAD_IN.match(fold(body))",
        "        head = None",
    ),
    (
        "An Italian chemical name is not matched by Italian spelling ('acido cogico')",
        R,
        "                or {i for k in self.by_it_spelling.get(it_spelling(ekey), set()) for i in self.by_key[k]}",
        "                or set()",
    ),
    (
        "A name without its bracketed form definition ('Silver (nano)') is unlisted",
        R,
        '                self.by_loose.setdefault(short, set()).add(r["ingredient_id"])',
        "                pass",
    ),
    (
        "A 'how many' question is answered by a sentence without a number",
        "src/pifdesk/desk.py",
        '        re.compile(r"\\b(?:how many|within how many|entro quant[ie]|quant[ie]\\s+(?:giorni|settimane|ore|volte|"',
        '        re.compile(r"\\b(?:xhow manyx|within how manyx|entro quantx[ie]|quantx[ie]\\s+(?:giorni|settimane|ore|volte|"',
    ),
    (
        "A sentence that opens a list is read without its list",
        "src/pifdesk/desk.py",
        '            pieces += [p + " " + " ".join(pieces[i + 1 : i + 4]) for i, p in enumerate(pieces) if ":" in p]',
        "            pieces += []",
    ),
]


def copy_project(target: Path) -> None:
    shutil.copytree(ROOT, target, ignore=lambda _d, names: [n for n in names if n in SKIP], dirs_exist_ok=True)


def run_tests(cwd: Path) -> tuple[bool, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PIF_HYPOTHESIS": "fast",
           "PYTHONPATH": str(cwd / "src"), "PIF_HOME": str(cwd)}  # fmt: skip
    done = subprocess.run(  # nosec B603 - fixed argv: this interpreter and pytest
        [PYTHON, "-m", "pytest", "-x", "-q", "--no-header", "-p", "no:cacheprovider", *ORDER],
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    found = re.findall(r"^FAILED (\S+)", done.stdout, re.M) or re.findall(r"^ERROR (\S+)", done.stdout, re.M)
    return done.returncode == 0, found[0] if found else ""


def apply(text: str, old: str, new: str, name: str) -> str:
    if text.count(old) != 1:
        raise SystemExit(f"Mutation no longer applies exactly once, fix the script: {name}")
    return text.replace(old, new, 1)


def main() -> None:
    for name, relative, old, new in MUTATIONS:
        apply((ROOT / relative).read_text(encoding="utf-8"), old, new, name)
    if "--check" in sys.argv:
        print(len(MUTATIONS), "mutations apply")
        return
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    results = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "copy"
        copy_project(work)
        passed, failing = run_tests(work)
        if not passed:
            raise SystemExit(f"The unmodified copy does not pass ({failing}), so nothing here could be trusted.")
        for name, relative, old, new in MUTATIONS:
            if only and not any(o.lower() in name.lower() for o in only):
                continue
            path = work / relative
            original = path.read_text(encoding="utf-8")
            path.write_text(apply(original, old, new, name), encoding="utf-8", newline="\n")
            passed, caught_by = run_tests(work)
            path.write_text(original, encoding="utf-8", newline="\n")
            results.append({"bug": name, "file": relative, "caught": not passed, "caught_by": caught_by if not passed else None})
            print(("caught  " if not passed else "SURVIVED"), name, caught_by, flush=True)
    summary = {
        "measured": dt.date.today().isoformat(),
        "bugs_injected": len(results),
        "caught": sum(r["caught"] for r in results),
        "results": results,
    }
    if not only:
        (ROOT / "docs" / "mutation-results.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    print(summary["caught"], "of", summary["bugs_injected"])
    if summary["caught"] != summary["bugs_injected"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
