# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Measure everything that can be measured without a real model, and say what each number is.

    python -m pifdesk.evals                    # writes evals/results/latest.json (and a dated copy)
    python -m pifdesk.evals --verify           # recomputes and compares with latest.json (CI gate; timings ignored)
    python -m pifdesk.evals --folder DIR --out FILE   # scores an outside folder (evals/HOLDOUT_FORMAT.md)
    python -m pifdesk.evals --record-fake      # rewrites the fake model's cassettes (evals/cassettes/)

Parts:

1. **resolution**: ingredient names as written -> ingredient, versus a naive exact-name match;
2. **checks**: per-class precision/recall of the code's findings on the synthetic products, versus a naive string-match
   baseline;
3. **label**: the label-reverse intervals contain the true concentrations, and every bound has a verified witness;
4. **qa**: questions on the regulation: retrieval recall@5 per method, answers of the rules answerer (right source,
   refusal when the sources are silent), and of a FAKE model replayed from a cassette, before and after the verifier;
   **qa_generated**: the larger generated set (pifdesk.synth.questions, evals/dev/qa-generated.json), rules only, per
   split: thresholds were chosen on ``cal``, ``test`` is the number to read;
5. **drafts**: a FAKE model drafts CPSR Part A sections with injected errors of known kinds; the verifier must drop them
   and keep the good sentences, per section. This measures the verifier, not a model.

All data is synthetic or hand-written by the author of the code: the results are a regression net, not evidence of
real-world accuracy. Intervals are Wilson 95 %.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from pifdesk import drafting
from pifdesk import reverse as rv
from pifdesk.checks import CLASSES, Line
from pifdesk.desk import Desk
from pifdesk.llm import FakeProvider, Gateway
from pifdesk.paths import EVALS
from pifdesk.producttype import Product
from pifdesk.resolve import CERTAIN, DOUBTFUL, naive_resolve
from pifdesk.synth import generate as gen
from pifdesk.synth import names as synth_names
from pifdesk.synth.world import RAW_MATERIALS
from pifdesk.textnorm import fold

SEED = int((EVALS / "dev" / "seed.txt").read_text().strip()) if (EVALS / "dev" / "seed.txt").exists() else 20261202
RESULTS = EVALS / "results"
CASSETTES = EVALS / "cassettes"
TIMING_KEYS = {"ms", "median_ms", "p95_ms", "total_s", "measured_at", "per_100_products_s"}
SCORED = [c for c in CLASSES if c != "info"]


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def ratio(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def pr(tp: int, fp: int, fn: int) -> dict[str, Any]:
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": ratio(tp, tp + fp), "precision_ci": wilson(tp, tp + fp),
        "recall": ratio(tp, tp + fn), "recall_ci": wilson(tp, tp + fn),
    }  # fmt: skip


# ── 1. resolution ────────────────────────────────────────────────────────────────────────────────────────────────────


def eval_resolution(desk: Desk, items: list[dict[str, Any]]) -> dict[str, Any]:
    def ids_of(cas: str | None) -> set[int]:
        if not cas:
            return set()
        return desk.resolver.by_cas.get(cas, set())

    out: dict[str, Any] = {}
    by_variant: dict[str, Counter[str]] = {}
    for system in ("rules", "naive"):
        c: Counter[str] = Counter()
        for it in items:
            want = ids_of(it["expect_cas"])
            if system == "rules":
                r = desk.resolver.resolve(it["text"], it["cas"])
                status, got, cands = r.status, r.ingredient_id, [x.ingredient_id for x in r.candidates]
            else:
                got = naive_resolve(desk.store, it["text"]) if it["text"] else None
                status, cands = (CERTAIN if got else "none"), []
            if status == CERTAIN:
                c["auto"] += 1
                c["auto_right" if got in want else "auto_wrong"] += 1
            elif status == DOUBTFUL:
                c["to_person"] += 1
                if cands and cands[0] in want:
                    c["to_person_top_right"] += 1
                if want & set(cands):
                    c["to_person_any_right"] += 1
            else:
                c["none_right" if not want else "none_missed"] += 1
            if system == "rules":
                v = by_variant.setdefault(it["variant"], Counter())
                v["n"] += 1
                v[status] += 1
                if status == CERTAIN:
                    v["auto_right" if got in want else "auto_wrong"] += 1
                elif status == DOUBTFUL:
                    v["person_top_right" if cands and cands[0] in want else "person_top_wrong"] += 1
                else:
                    v["none_right" if not want else "none_missed"] += 1
        with_truth = sum(1 for it in items if it["expect_cas"])
        out[system] = {
            "items": len(items),
            "with_truth": with_truth,
            **{
                k: c[k]
                for k in (
                    "auto",
                    "auto_right",
                    "auto_wrong",
                    "to_person",
                    "to_person_top_right",
                    "to_person_any_right",
                    "none_right",
                    "none_missed",
                )
            },
            "auto_precision": ratio(c["auto_right"], c["auto"]),
            "auto_precision_ci": wilson(c["auto_right"], c["auto"]),
            "auto_recall": ratio(c["auto_right"], with_truth),
            "auto_recall_ci": wilson(c["auto_right"], with_truth),
            "recall_after_person": ratio(c["auto_right"] + c["to_person_any_right"], with_truth),
        }
    out["rules"]["by_variant"] = {k: dict(v) for k, v in sorted(by_variant.items())}
    # a truth CAS the loaded slice does not hold: the desk cannot know it, 'none' is the best it can do (scored so)
    out["expect_cas_not_loaded"] = sorted(
        {str(it["expect_cas"]) for it in items if it["expect_cas"] and not ids_of(it["expect_cas"])}
    )
    return out


# ── 2. checks ────────────────────────────────────────────────────────────────────────────────────────────────────────


def product_lines(p: dict[str, Any]) -> list[Line]:
    return [
        Line(
            x["text"],
            Decimal(x["pct"]),
            x.get("function", ""),
            "",
            x["text"].upper() if x["text"].upper().startswith("RM-") else "",
        )
        for x in p["lines"]
    ]


def naive_findings(desk: Desk, p: dict[str, Any]) -> set[tuple[str, str]]:
    """Baseline: exact INCI string match; Annex II -> prohibited; above the first % of the first condition -> over limit."""
    from pifdesk.checks import expand
    from pifdesk.units import parse_limit

    out: set[tuple[str, str]] = set()
    contributions, _ = expand(product_lines(p), RAW_MATERIALS)
    for c in contributions:
        iid = naive_resolve(desk.store, c.text)
        if iid is None:
            continue
        entries = desk.store.entries_of(iid, p["date"])
        if any(e.annex == "II" for e in entries):
            out.add(("prohibited", fold(c.text)))
            continue
        for e in entries:
            conds = e.conditions
            lim = parse_limit(conds[0].get("max_text", "")) if conds else None
            if lim is not None and c.hi > lim:
                out.add(("over_limit", fold(c.text)))
    return out


def eval_checks(desk: Desk, products: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, dict[str, Counter[str]]] = {s: {c: Counter() for c in SCORED} for s in ("rules", "naive")}
    ms: list[float] = []
    statuses: Counter[str] = Counter()
    misses: list[dict[str, Any]] = []
    # ordinary unregulated ingredients: named once in the product note, never alarms
    unlisted: Counter[str] = Counter(expected=0, named_in_note=0, flagged_unknown=0)
    for p in products:
        truth = {(t["cls"], fold(t["text"])) for t in p["truth"]}
        t0 = time.perf_counter()
        rep = desk.checker.check(
            Product(p["kind"], p["children_u3"], p["spray"], p["professional"]), product_lines(p), materials=RAW_MATERIALS,
            label_it=p["label_it"], inci_label=p["inci_label"], date=p["date"],
        )  # fmt: skip
        ms.append((time.perf_counter() - t0) * 1000)
        statuses[rep.status] += 1
        expected_unlisted = {fold(x) for x in p.get("unlisted", [])}
        unlisted["expected"] += len(expected_unlisted)
        unlisted["named_in_note"] += len(expected_unlisted & {fold(x.split(" (forse ")[0]) for x in rep.unlisted})
        unlisted["flagged_unknown"] += sum(
            1 for f in rep.findings if f.cls == "unknown" and fold(f.ingredient) in expected_unlisted
        )
        got: set[tuple[str, str]] = set()
        for f in rep.findings:
            if f.cls == "info":
                continue
            if f.cls == "formula_sum":
                got.add(("formula_sum", ""))
                continue
            texts = [fold(t) for t in f.texts] or [fold(f.ingredient)]
            matched = [t for t in texts if (f.cls, t) in truth]
            got.add((f.cls, matched[0] if matched else texts[0]))
        for system, found in (("rules", got), ("naive", naive_findings(desk, p))):
            for cls in SCORED:
                t = {x for x in truth if x[0] == cls}
                g = {x for x in found if x[0] == cls}
                counts[system][cls]["tp"] += len(t & g)
                counts[system][cls]["fp"] += len(g - t)
                counts[system][cls]["fn"] += len(t - g)
                if system == "rules" and (g - t or t - g):
                    misses.append(
                        {
                            "product": p["code"],
                            "cls": cls,
                            "extra": sorted(x[1] for x in g - t),
                            "missed": sorted(x[1] for x in t - g),
                        }
                    )
    per_class = {
        c: {s: pr(counts[s][c]["tp"], counts[s][c]["fp"], counts[s][c]["fn"]) for s in ("rules", "naive")} for c in SCORED
    }
    micro = {s: pr(*(sum(counts[s][c][k] for c in SCORED) for k in ("tp", "fp", "fn"))) for s in ("rules", "naive")}
    return {
        "products": len(products),
        "truth_findings": sum(len(p["truth"]) for p in products),
        "per_class": per_class,
        "micro": micro,
        "statuses": dict(statuses),
        "unlisted": dict(unlisted),
        "disagreements": misses,
        "latency": {"median_ms": round(statistics.median(ms), 2), "p95_ms": round(sorted(ms)[int(0.95 * (len(ms) - 1))], 2)},
    }


# ── 3. label reverse-engineering ─────────────────────────────────────────────────────────────────────────────────────


def witness_ok(items: list[rv.Item], k: int, j: int, value: Fraction, w: list[Fraction]) -> bool:
    fr = rv.frame(items, k)
    if fr is None or sum(w) != 100 or w[j] != value:
        return False
    if any(not (fr.lo[i] <= w[i] <= fr.hi[i]) for i in range(len(w))):
        return False
    return all(w[fr.chain[a]] >= w[fr.chain[a + 1]] for a in range(len(fr.chain) - 1))


def eval_label(desk: Desk, products: list[dict[str, Any]]) -> dict[str, Any]:
    c: Counter[str] = Counter()
    widths: list[float] = []
    ms: list[float] = []
    flags: Counter[str] = Counter()
    for p in products:
        if p.get("faults") and any(f.startswith("label_omits") for f in p["faults"]):
            c["skipped_label_omits"] += 1
            continue
        if Decimal(sum(Decimal(v) for v in p["true_pct"].values())) != 100:
            c["skipped_sum_not_100"] += 1
            continue
        items = rv.parse_label(p["inci_label"])
        t0 = time.perf_counter()
        an = rv.analyse(items)
        ms.append((time.perf_counter() - t0) * 1000)
        truth = {fold(k): Fraction(Decimal(v)) for k, v in p["true_pct"].items()}
        for iv in an.intervals:
            c["ingredients"] += 1
            true = truth.get(fold(iv.name))
            if true is None:
                c["no_truth"] += 1
                continue
            c["contained" if iv.lo.value <= true <= iv.hi.value else "outside"] += 1
            widths.append(float(iv.hi.value - iv.lo.value))
            j = iv.position - 1
            c["witness_ok" if witness_ok(items, iv.hi.k, j, iv.hi.value, iv.hi.witness) else "witness_bad"] += 1
            c["witness_ok" if witness_ok(items, iv.lo.k, j, iv.lo.value, iv.lo.witness) else "witness_bad"] += 1
        over = {fold(t["text"]) for t in p["truth"] if t["cls"] == "over_limit"}
        if over:
            res = desk.label(p["inci_label"], p["kind"], "", p["date"])
            for r in res["rows"]:
                if fold(r["name"]) in over:
                    flags["over_limit_truth"] += 1
                    flags[f"flag:{r['flag'] or 'none'}"] += 1
    return {
        **dict(c),
        "contained_ci": wilson(c["contained"], c["contained"] + c["outside"]),
        "mean_width_pp": round(statistics.mean(widths), 3) if widths else None,
        "naive_mean_width_pp": 100.0,
        "label_flags_on_true_over_limit": dict(flags),
        "latency": {"median_ms": round(statistics.median(ms), 2) if ms else None},
    }


# ── 4. questions on the regulation ───────────────────────────────────────────────────────────────────────────────────


def strip_lang(sid: str) -> str:
    return sid.split(":", 1)[1] if sid.startswith(("it:", "en:")) else sid


def source_ok(sid: str, expect: list[str]) -> bool:
    s = strip_lang(sid)
    return any(
        s == e or s.startswith(e + ".") or s.startswith(e + "§") or (e.startswith("SCCS/") and s.startswith(e)) for e in expect
    )


def fake_qa(desk: Desk) -> FakeProvider:
    """A FAKE answerer: quotes the first sentence of the first source, and on every third question adds a sentence
    with an invented number; when nothing is retrieved it refuses. It stands in for a model in the tests and evals."""
    state = {"n": 0}

    def fn(system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        state["n"] += 1
        blocks = [b for b in user.split("\n[") if "] " in b][:1]
        if not blocks:
            return {"refused": True, "sentences": []}
        sid, text = blocks[0].split("] ", 1)
        sid = sid.lstrip("[")
        quote = drafting.best_quote(text)
        out = [{"text": f"Secondo la fonte: «{quote}».", "citations": [{"source": sid, "quote": quote}]}]
        if state["n"] % 3 == 0:
            out.append({"text": "Il limite è del 7,5 % per tutti i prodotti.", "citations": [{"source": sid, "quote": quote}]})
        return {"refused": False, "sentences": out}

    return FakeProvider(fn, model="fake-qa-v1")


def eval_qa(desk: Desk, qa: list[dict[str, Any]], gateway: Gateway | None) -> dict[str, Any]:
    out: dict[str, Any] = {"questions": len(qa), "answerable": sum(1 for q in qa if q["expect"])}
    for mode in ("bm25", "ngram", "hybrid"):
        hit = sum(
            1
            for q in qa
            if q["expect"]
            and any(source_ok(h.doc.id, q["expect"]) for h in desk.index.search(q["question"], k=5, mode=mode, expand=False))
        )
        out[f"recall@5_{mode}"] = ratio(hit, out["answerable"])
        out[f"recall@5_{mode}_ci"] = wilson(hit, out["answerable"])
    systems: dict[str, Any] = {}
    for system in ("rules", "fake_model"):
        if system == "fake_model" and gateway is None:
            continue
        c: Counter[str] = Counter()
        old = desk.gateway
        desk.gateway = gateway if system == "fake_model" else None
        rows = []
        for q in qa:
            a = desk.answer(q["question"], use_model=system == "fake_model")
            silent = not q["expect"]
            kept = [s for s in a.sentences if s.kept]
            c["sentences"] += len(a.sentences)
            c["kept"] += len(kept)
            if silent:
                c["silent"] += 1
                c["refused_right" if a.refused else "answered_silent"] += 1
            else:
                if a.refused:
                    c["refused_wrong"] += 1
                elif any(source_ok(cit.source, q["expect"]) for s in kept for cit in s.citations):
                    c["answered_right_source"] += 1
                else:
                    c["answered_other_source"] += 1
            c["kept_citations"] += sum(len(s.citations) for s in kept)
            c["kept_citations_expected"] += sum(
                1 for s in kept for cit in s.citations if q["expect"] and source_ok(cit.source, q["expect"])
            )
            rows.append({"id": q["id"], "refused": a.refused, "sources": [cit.source for s in kept for cit in s.citations]})
        desk.gateway = old
        answerable = out["answerable"]
        refusals = c["refused_right"] + c["refused_wrong"]
        systems[system] = {
            **dict(c),
            "right_source_rate": ratio(c["answered_right_source"], answerable),
            "right_source_ci": wilson(c["answered_right_source"], answerable),
            "refusal_precision": ratio(c["refused_right"], refusals),
            "refusal_recall": ratio(c["refused_right"], c["silent"]),
            "groundedness": ratio(c["kept"], c["sentences"]),
            "citation_accuracy": ratio(c["kept_citations_expected"], c["kept_citations"]),
            "rows": rows,
        }
    out["systems"] = systems
    return out


def qa_rates(desk: Desk, qa: list[dict[str, Any]]) -> dict[str, Any]:
    """The rules answerer on a question set, per split (and per family inside each split): how often it refuses an
    answerable question, how often it refuses a silent one, and how often its quote comes from a right source."""

    def rates(rows: list[tuple[dict[str, Any], Any]]) -> dict[str, Any]:
        answerable = [(q, a) for q, a in rows if q["expect"]]
        silent = [(q, a) for q, a in rows if not q["expect"]]
        refused_answerable = sum(1 for _q, a in answerable if a.refused)
        refused_silent = sum(1 for _q, a in silent if a.refused)
        right = sum(
            1 for q, a in answerable
            if not a.refused and any(source_ok(c.source, q["expect"]) for s in a.sentences if s.kept for c in s.citations)
        )  # fmt: skip
        return {
            "answerable": len(answerable),
            "silent": len(silent),
            "refused_answerable": refused_answerable,
            "refused_answerable_rate": ratio(refused_answerable, len(answerable)),
            "refused_silent": refused_silent,
            "refused_silent_rate": ratio(refused_silent, len(silent)),
            "refused_silent_ci": wilson(refused_silent, len(silent)),
            "right_source": right,
            "right_source_rate": ratio(right, len(answerable)),
            "right_source_ci": wilson(right, len(answerable)),
        }

    rows = [(q, desk.answer(q["question"])) for q in qa]
    out: dict[str, Any] = {"questions": len(qa)}
    for split in sorted({str(q.get("split") or "all") for q in qa}):
        mine = [(q, a) for q, a in rows if str(q.get("split") or "all") == split]
        out[split] = rates(mine)
        out[split]["by_family"] = {
            fam: rates([(q, a) for q, a in mine if q.get("family") == fam])
            for fam in sorted({str(q.get("family")) for q, _a in mine if q.get("family")})
        }
    out["wrong"] = [
        {"id": q["id"], "split": q.get("split", ""), "expect": q["expect"], "refused": a.refused, "why": a.why,
         "sources": [c.source for s in a.sentences if s.kept for c in s.citations]}
        for q, a in rows
        if (a.refused if q["expect"] else not a.refused)
        or (q["expect"] and not any(source_ok(c.source, q["expect"]) for s in a.sentences if s.kept for c in s.citations))
    ]  # fmt: skip
    return out


# ── 5. drafts: the verifier against a fake model with injected errors ───────────────────────────────────────────────

INJECTED = ("number_changed", "quote_invented", "source_not_retrieved", "no_citation", "claim_without_number")


def fake_drafter(rules: dict[str, list[drafting.Sentence]], seed: int) -> FakeProvider:
    """A FAKE model: per section, the rules drafter's sentences (labelled good) plus injected bad sentences of known kinds."""
    rng = random.Random(seed)

    def fn(system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        sid = user.split(":", 1)[0].replace("Sezione ", "").strip()
        good = [s for s in rules.get(sid, []) if s.citations]
        sentences: list[dict[str, Any]] = []
        truth: list[str] = []
        for s in good:
            sentences.append({"text": s.text, "citations": [c.__dict__ for c in s.citations]})
            truth.append("good")
        base = good[0] if good else None
        for kind in rng.sample(INJECTED, 2):
            if base is None and kind != "no_citation":
                kind = "no_citation"
            cites = [c.__dict__ for c in base.citations] if base else []
            if kind == "number_changed":
                text = (base.text if base else "") + " Il valore è 12,5 %."
            elif kind == "quote_invented":
                text = "Il fascicolo conferma la conformità dell'ingrediente."
                cites = (
                    [{"source": cites[0]["source"], "quote": "la sostanza è sicura in ogni concentrazione d'uso"}]
                    if cites
                    else []
                )
            elif kind == "source_not_retrieved":
                text = "La voce dell'allegato non pone limiti."
                cites = [{"source": "IV/999", "quote": "nessun limite di concentrazione previsto"}]
            elif kind == "no_citation":
                text = "Il prodotto è stabile per 24 mesi a temperatura ambiente."
                cites = []
            else:  # a claim with no number, citing a real passage that does not support it
                text = "La valutazione dei dati disponibili non evidenzia criticità."
            sentences.append({"text": text, "citations": cites})
            truth.append(kind)
        return {"sentences": sentences, "silent": False, "_eval_truth": truth}

    return FakeProvider(fn, model="fake-draft-v1")


def eval_drafts(
    desk: Desk, products: list[dict[str, Any]], gateway_dir: Path, n: int = 12, record: bool = False
) -> dict[str, Any]:
    per_section: dict[str, Counter[str]] = {}
    by_kind: Counter[str] = Counter()
    for p in products[:n]:
        rep = desk.checker.check(
            Product(p["kind"], p["children_u3"], p["spray"], p["professional"]), product_lines(p), materials=RAW_MATERIALS,
            label_it=p["label_it"], inci_label=p["inci_label"], date=p["date"],
        )  # fmt: skip
        d = drafting.build_dossier(desk.index, p, rep)
        rules = {s.id: s.sentences for s in drafting.rules_draft(d)}
        gw = Gateway(
            fake_drafter(rules, SEED + int(p["code"][2:])),
            cassette=gateway_dir,
            replay_only=not record,
            record=record,
            refresh=record,
        )
        for sid, title, pid in drafting.SECTIONS:
            ans, _u = gw.call(
                purpose="draft", prompt_version=drafting.PROMPT_VERSION, system=drafting.SYSTEM,
                user=drafting.section_prompt(d, sid, title, pid), schema=drafting.DRAFT_SCHEMA, cache_id=f"{p['code']}:{p['date']}:{sid}",
            )  # fmt: skip
            truth = ans.get("_eval_truth", [])
            sents = [
                drafting.Sentence(s["text"], [drafting.Citation(c["source"], c["quote"]) for c in s.get("citations", [])])
                for s in ans["sentences"]
            ]
            sec = drafting.Section(sid, title, sents)
            drafting.verify([sec], d)
            c = per_section.setdefault(sid, Counter())
            for s, t in zip(sec.sentences, truth, strict=True):
                c["sentences"] += 1
                if t == "good":
                    c["good"] += 1
                    c["good_kept" if s.kept else "good_dropped"] += 1
                else:
                    c["bad"] += 1
                    c["bad_dropped" if not s.kept else "bad_kept"] += 1
                    by_kind[f"{t}:{'dropped' if not s.kept else 'kept'}"] += 1
    sections = {}
    for sid, c in per_section.items():
        sections[sid] = {
            **dict(c),
            "groundedness_before": ratio(c["good"], c["sentences"]),
            "groundedness_after": ratio(c["good_kept"], c["good_kept"] + c["bad_kept"]),
            "bad_caught": ratio(c["bad_dropped"], c["bad"]),
        }
    tot: Counter[str] = Counter()
    for c in per_section.values():
        tot.update(c)
    return {
        "products": min(n, len(products)),
        "sections": sections,
        "total": {
            **dict(tot),
            "bad_caught": ratio(tot["bad_dropped"], tot["bad"]),
            "bad_caught_ci": wilson(tot["bad_dropped"], tot["bad"]),
            "good_kept_rate": ratio(tot["good_kept"], tot["good"]),
            "good_kept_ci": wilson(tot["good_kept"], tot["good"]),
            "groundedness_before": ratio(tot["good"], tot["sentences"]),
            "groundedness_after": ratio(tot["good_kept"], tot["good_kept"] + tot["bad_kept"]),
        },
        "by_injected_kind": dict(sorted(by_kind.items())),
    }


# ── driver ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def dev_data(desk: Desk) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    products = gen.as_json(gen.generate(SEED, 60, extra=True))
    names = synth_names.generate(desk.store, SEED)
    qa = json.loads((EVALS / "dev" / "qa.json").read_text(encoding="utf-8"))
    return products, names, qa


def dev_generated_qa() -> list[dict[str, Any]]:
    path = EVALS / "dev" / "qa-generated.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def run_all(desk: Desk, record: bool = False) -> dict[str, Any]:
    t0 = time.perf_counter()
    products, names, qa = dev_data(desk)
    qa_gw = Gateway(fake_qa(desk), cassette=CASSETTES, replay_only=not record, record=record, refresh=record)
    out = {
        "what": "rules and FAKE models only: no real model was called. Synthetic products and names, hand-written questions; "
        "generator, truth and checker share one author (circular).",
        "seed": SEED,
        "resolution": eval_resolution(desk, names),
        "checks": eval_checks(desk, products),
        "label": eval_label(desk, products),
        "qa": eval_qa(desk, qa, qa_gw),
        "qa_generated": qa_rates(desk, dev_generated_qa()),
        "drafts": eval_drafts(desk, products, CASSETTES, record=record),
        "cost": {"model_usd": 0.0, "note": "no paid call: rules and a fake model replayed from evals/cassettes/"},
    }
    out["total_s"] = round(time.perf_counter() - t0, 2)
    out["measured_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return out


def strip_timing(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: strip_timing(v) for k, v in x.items() if k not in TIMING_KEYS and k != "latency"}
    if isinstance(x, list):
        return [strip_timing(v) for v in x]
    return x


def score_folder(desk: Desk, folder: Path) -> dict[str, Any]:
    """Score an outside folder written to evals/HOLDOUT_FORMAT.md (products.json; names.json and qa.json optional)."""
    out: dict[str, Any] = {"folder": str(folder)}
    products = json.loads((folder / "products.json").read_text(encoding="utf-8"))
    for i, p in enumerate(products):
        p.setdefault("code", f"H-{i + 1:03d}")
        p.setdefault("date", "2026-11-01")
        for k in ("children_u3", "spray", "professional"):
            p.setdefault(k, False)
        p.setdefault("label_it", "")
        p.setdefault("inci_label", "")
        p.setdefault("faults", [])
    out["checks"] = eval_checks(desk, products)
    if all("true_pct" in p for p in products):
        out["label"] = eval_label(desk, products)
    if (folder / "names.json").exists():
        out["resolution"] = eval_resolution(desk, json.loads((folder / "names.json").read_text(encoding="utf-8")))
    if (folder / "qa.json").exists():
        qa = json.loads((folder / "qa.json").read_text(encoding="utf-8"))
        out["qa"] = eval_qa(desk, qa, None)
        out["qa_rates"] = qa_rates(desk, qa)
    if (folder / "qa-generated.json").exists():
        out["qa_generated"] = qa_rates(desk, json.loads((folder / "qa-generated.json").read_text(encoding="utf-8")))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--record-fake", action="store_true")
    ap.add_argument("--folder", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    desk = Desk()
    if a.folder:
        res = score_folder(desk, a.folder)
        text = json.dumps(res, indent=1, ensure_ascii=False)
        if a.out:
            a.out.write_text(text + "\n", encoding="utf-8")
        print(
            json.dumps(
                {k: v.get("micro", v) if isinstance(v, dict) else v for k, v in res.get("checks", {}).items() if k == "micro"},
                indent=1,
            )
        )
        return
    res = run_all(desk, record=a.record_fake)
    latest = RESULTS / "latest.json"
    if a.verify:
        if not latest.exists():
            sys.exit("no evals/results/latest.json to verify against")
        old = json.loads(latest.read_text(encoding="utf-8"))
        if strip_timing(old) != strip_timing(res):
            Path(RESULTS / "verify-diff.json").write_text(
                json.dumps(strip_timing(res), indent=1, ensure_ascii=False), encoding="utf-8"
            )
            sys.exit("evals differ from evals/results/latest.json (recomputed copy in evals/results/verify-diff.json)")
        print("evals match evals/results/latest.json")
        return
    RESULTS.mkdir(parents=True, exist_ok=True)
    text = json.dumps(res, indent=1, ensure_ascii=False) + "\n"
    latest.write_text(text, encoding="utf-8")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    (RESULTS / f"eval-{stamp}.json").write_text(text, encoding="utf-8")
    m = res["checks"]["micro"]
    print("checks micro rules", m["rules"], "\nnaive", m["naive"])
    print("drafts", res["drafts"]["total"])


if __name__ == "__main__":
    main()
