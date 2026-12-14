# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Live evaluation with a real model (Anthropic), side by side with the rules, under a hard spend cap.

    python scripts/live_eval.py --provider anthropic --set dev --max-usd 3 --estimate-only   # no key, no network
    python scripts/live_eval.py --provider anthropic --set dev --max-usd 3                   # calls the API
    python scripts/live_eval.py --provider anthropic --set dev --max-usd 3 --verify          # replays, no network

* The key is read only from the ``ANTHROPIC_API_KEY`` environment variable and never printed or written.
* Before anything is sent, the worst case is computed (every prompt at its length, every answer at ``max_tokens``, and,
  with escalation on, every call made a second time by the bigger model); above ``--max-usd`` the run refuses to start.
* Every call first **reserves** its worst case in a SQLite ledger shared by all processes (``var/live-ledger.sqlite``,
  cap ``--ledger-cap``, default 10 USD), then settles at the real cost: the cap holds across processes and crashes.
* Extended thinking is explicitly disabled; an empty or truncated answer is a **failure** (billed, recorded in the
  cassette, counted), never an answer. 429 and 5xx are retried with exponential backoff.
* Routing: the small model (default ``claude-haiku-5-5``) answers everything; the bigger one (default
  ``claude-sonnet-5-5``) is asked again only when the small one fails, or when the verifier drops at least half of its
  sentences, or when it writes nothing in a section whose sources are not silent.
* Every response goes to ``evals/cassettes/live/``; ``--verify`` recomputes the results from it without the network and
  compares them with ``evals/results/live-<model>-<set>.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from pifdesk import drafting
from pifdesk import evals as ev
from pifdesk.desk import QA_SYSTEM, Desk
from pifdesk.llm import PRICES, AnthropicProvider, Gateway, Ledger, ModelUnavailable, cost_usd
from pifdesk.paths import EVALS, HOME
from pifdesk.producttype import Product
from pifdesk.synth.world import RAW_MATERIALS

SMALL, BIG = "claude-haiku-5-5", "claude-sonnet-5-5"
DRAFT_TOKENS, QA_TOKENS = 1500, 800
CASSETTE = EVALS / "cassettes" / "live"
LEDGER = HOME / "var" / "live-ledger.sqlite"
SILENT_MARK = drafting.MISSING


class Refused(SystemExit):
    """The run does not start (cost above the cap, no key, nothing to verify against)."""


def api_key() -> str:
    """The key, from the environment only."""
    return os.environ.get("ANTHROPIC_API_KEY", "")


@dataclass
class DraftJob:
    code: str
    date: str
    sid: str
    title: str
    pid: str
    dossier: drafting.Dossier
    silent_by_rules: bool
    user: str


@dataclass
class QaJob:
    qid: str
    question: str
    expect: list[str]
    user: str


@dataclass
class Plan:
    drafts: list[DraftJob] = field(default_factory=list)
    questions: list[QaJob] = field(default_factory=list)
    rules_sections: list[drafting.Section] = field(default_factory=list)


def load_set(name: str, desk: Desk) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    if name == "dev":
        products, _names, qa = ev.dev_data(desk)
        return "dev", products, qa
    folder = Path(name)
    products = json.loads((folder / "products.json").read_text(encoding="utf-8"))
    for i, p in enumerate(products):
        p.setdefault("code", f"H-{i + 1:03d}")
        p.setdefault("date", "2026-11-01")
        for k in ("children_u3", "spray", "professional"):
            p.setdefault(k, False)
        p.setdefault("label_it", "")
        p.setdefault("inci_label", "")
    qa_path = folder / "qa.json"
    qa = json.loads(qa_path.read_text(encoding="utf-8")) if qa_path.exists() else []
    return folder.name, products, qa


def plan(desk: Desk, products: list[dict[str, Any]], qa: list[dict[str, Any]], n_products: int) -> Plan:
    out = Plan()
    for p in products[:n_products]:
        rep = desk.checker.check(
            Product(p["kind"], p["children_u3"], p["spray"], p["professional"]), ev.product_lines(p), materials=RAW_MATERIALS,
            label_it=p["label_it"], inci_label=p["inci_label"], date=p["date"],
        )  # fmt: skip
        d = drafting.build_dossier(desk.index, p, rep)
        rules = drafting.verify(drafting.rules_draft(d), d)
        out.rules_sections += rules
        silent = {s.id: s.silent for s in rules}
        for sid, title, pid in drafting.SECTIONS:
            out.drafts.append(
                DraftJob(p["code"], p["date"], sid, title, pid, d, silent[sid], drafting.section_prompt(d, sid, title, pid))
            )
    for q in qa:
        hits = desk.index.search(q["question"], k=6)
        user = "DOMANDA: " + q["question"] + "\nFONTI:\n" + "\n".join(f"[{h.doc.id}] {h.doc.text[:1500]}" for h in hits)
        out.questions.append(QaJob(q.get("id", ""), q["question"], list(q.get("expect", [])), user))
    return out


def estimate(p: Plan, small: str, big: str | None) -> dict[str, Any]:
    def tokens(system: str, user: str) -> int:
        return (len(system) + len(user)) // 3 + 50

    tin_d = sum(tokens(drafting.SYSTEM, j.user) for j in p.drafts)
    tin_q = sum(tokens(QA_SYSTEM, j.user) for j in p.questions)
    tout = len(p.drafts) * DRAFT_TOKENS + len(p.questions) * QA_TOKENS
    small_usd = cost_usd(small, tin_d + tin_q, tout)
    big_usd = cost_usd(big, tin_d + tin_q, tout) if big else 0.0
    return {
        "calls": len(p.drafts) + len(p.questions),
        "draft_calls": len(p.drafts),
        "qa_calls": len(p.questions),
        "input_tokens_upper": tin_d + tin_q,
        "output_tokens_upper": tout,
        "worst_usd_small_only": round(small_usd, 4),
        "worst_usd_with_every_call_escalated": round(small_usd + big_usd, 4),
        "note": "upper bounds: prompts at 3 characters per token, every answer at max_tokens; prices as in llm.PRICES (assumed)",
    }


def reason_kind(reason: str) -> str:
    for k in (
        "nessuna citazione",
        "fonte non recuperata",
        "citazione non presente",
        "numeri non presenti",
        "dato mancante",
        "verificata",
    ):
        if reason.startswith(k):
            return k
    return "altro"


def ask_section(gw: Gateway, job: DraftJob) -> tuple[drafting.Section | None, dict[str, Any]]:
    try:
        ans, u = gw.call(
            purpose="draft", prompt_version=drafting.PROMPT_VERSION, system=drafting.SYSTEM, user=job.user,
            schema=drafting.DRAFT_SCHEMA, cache_id=f"{job.code}:{job.date}:{job.sid}", max_tokens=DRAFT_TOKENS,
        )  # fmt: skip
    except ModelUnavailable as exc:
        return None, {**(exc.usage.__dict__ if exc.usage else {}), "error": str(exc)[:200]}
    s = drafting.Section(job.sid, job.title, drafter="modello", silent=bool(ans.get("silent")))
    for raw in ans.get("sentences") or []:
        cites = [
            drafting.Citation(str(c.get("source", ""))[:120], str(c.get("quote", ""))[:400]) for c in raw.get("citations") or []
        ]
        s.sentences.append(drafting.Sentence(str(raw.get("text", ""))[:1200], cites))
    drafting.verify([s], job.dossier)
    return s, dict(u.__dict__)


def poor_section(s: drafting.Section, job: DraftJob) -> bool:
    if not s.sentences:
        return not job.silent_by_rules
    return sum(1 for x in s.sentences if not x.kept) * 2 >= len(s.sentences)


def draft_metrics(sections: list[tuple[drafting.Section, bool]]) -> dict[str, Any]:
    c: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    for s, silent in sections:
        c["sections"] += 1
        c["silent_sections"] += int(silent)
        if silent:
            c["marked_silent"] += int(s.silent)
            c["kept_claims_in_silent_sections"] += sum(1 for x in s.sentences if x.kept and not x.text.startswith(SILENT_MARK))
        for x in s.sentences:
            c["sentences"] += 1
            c["kept" if x.kept else "dropped"] += 1
            reasons[reason_kind(x.reason)] += 1
            c["citations"] += len(x.citations)
            c["citations_bad_quote"] += int(x.reason.startswith(("citazione non presente", "fonte non recuperata")))
    return {
        **dict(c),
        "kept_share": ev.ratio(c["kept"], c["sentences"]),
        "kept_share_ci": ev.wilson(c["kept"], c["sentences"]),
        "verifier_reasons": dict(sorted(reasons.items())),
        "note": "no truth for real-model drafts: 'kept' is what the verifier accepted (grounding), not what is correct",
    }


def qa_metrics(rows: list[dict[str, Any]], answerable: int, silent: int) -> dict[str, Any]:
    c: Counter[str] = Counter()
    for r in rows:
        c["sentences"] += r["sentences"]
        c["kept"] += r["kept"]
        c["kept_citations"] += r["kept_citations"]
        c["kept_citations_expected"] += r["kept_citations_expected"]
        if r["silent"]:
            c["refused_right" if r["refused"] else "answered_silent"] += 1
        elif r["refused"]:
            c["refused_wrong"] += 1
        elif r["right_source"]:
            c["answered_right_source"] += 1
        else:
            c["answered_other_source"] += 1
    refusals = c["refused_right"] + c["refused_wrong"]
    return {
        **dict(c),
        "right_source_rate": ev.ratio(c["answered_right_source"], answerable),
        "right_source_ci": ev.wilson(c["answered_right_source"], answerable),
        "refusal_precision": ev.ratio(c["refused_right"], refusals),
        "refusal_recall": ev.ratio(c["refused_right"], silent),
        "groundedness": ev.ratio(c["kept"], c["sentences"]),
        "citation_accuracy": ev.ratio(c["kept_citations_expected"], c["kept_citations"]),
    }


def qa_row(job: QaJob, a: Any) -> dict[str, Any]:
    kept = [s for s in a.sentences if s.kept]
    return {
        "id": job.qid,
        "silent": not job.expect,
        "refused": a.refused,
        "drafter": a.drafter,
        "error": getattr(a, "error", ""),
        "sentences": len(a.sentences),
        "kept": len(kept),
        "kept_citations": sum(len(s.citations) for s in kept),
        "kept_citations_expected": sum(1 for s in kept for c in s.citations if job.expect and ev.source_ok(c.source, job.expect)),
        "right_source": any(ev.source_ok(c.source, job.expect) for s in kept for c in s.citations) if job.expect else False,
    }


def gateways(
    small: str, big: str | None, *, verify: bool, max_usd: float, ledger: Ledger | None, client: httpx.Client | None,
    sleep: Callable[[float], None], cassette: Path, run_id: str,
) -> tuple[Gateway, Gateway | None, list[AnthropicProvider]]:  # fmt: skip
    key = "" if verify else api_key()
    providers = [AnthropicProvider(key, m, client=client, sleep=sleep) for m in ([small, big] if big else [small])]
    gws = [
        Gateway(
            pr,
            cassette=cassette,
            replay_only=verify,
            record=not verify,
            max_usd=max_usd,
            ledger=None if verify else ledger,
            run_id=run_id,
            record_failures=True,
        )
        for pr in providers
    ]
    return gws[0], (gws[1] if big else None), providers


def run(
    set_name: str,
    *,
    small: str = SMALL,
    big: str | None = BIG,
    max_usd: float,
    n_products: int = 12,
    verify: bool = False,
    estimate_only: bool = False,
    ledger_path: Path = LEDGER,
    ledger_cap: float = 10.0,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] | None = None,
    cassette: Path = CASSETTE,
    results_dir: Path = EVALS / "results",
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    desk = Desk()
    label, products, qa = load_set(set_name, desk)
    p = plan(desk, products, qa, n_products)
    est = estimate(p, small, big)
    worst = est["worst_usd_with_every_call_escalated"] if big else est["worst_usd_small_only"]
    log(f"plan: {est['draft_calls']} draft sections + {est['qa_calls']} questions; worst case {worst:.4f} USD "
        f"(small only {est['worst_usd_small_only']:.4f}); cap {max_usd} USD")  # fmt: skip
    out_path = results_dir / f"live-{small}-{label}.json"
    if estimate_only:
        return {"estimate": est}
    if worst > max_usd and not verify:
        raise Refused(f"refused: the worst case {worst:.4f} USD is above --max-usd {max_usd}")
    if not verify and not api_key():
        raise Refused("refused: ANTHROPIC_API_KEY is not set in the environment")
    if verify and not out_path.exists():
        raise Refused(f"refused: nothing to verify against ({out_path.name} does not exist)")
    ledger = None
    if not verify:
        ledger = Ledger(ledger_path, ledger_cap)
        if ledger.total() + worst > ledger_cap:
            spent = ledger.total()
            ledger.close()
            raise Refused(f"refused: the ledger has {spent:.4f} USD of {ledger_cap}; this run could add {worst:.4f}")
    run_id = f"{label}-{small}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
    small_gw, big_gw, providers = gateways(
        small, big, verify=verify, max_usd=max_usd, ledger=ledger, client=client, sleep=sleep or time.sleep,
        cassette=cassette, run_id=run_id,
    )  # fmt: skip
    usages: list[dict[str, Any]] = []
    failures: Counter[str] = Counter()
    escalations: Counter[str] = Counter()
    final_sections: list[tuple[drafting.Section, bool]] = []
    small_sections: list[tuple[drafting.Section, bool]] = []
    try:
        for job in p.drafts:
            s, u = ask_section(small_gw, job)
            usages.append(u)
            if s is None:
                failures[f"draft:{u.get('error', '')[:40]}"] += 1
            else:
                small_sections.append((s, job.silent_by_rules))
            if big_gw is not None and (s is None or poor_section(s, job)):
                escalations["draft"] += 1
                s2, u2 = ask_section(big_gw, job)
                usages.append(u2)
                if s2 is None:
                    failures[f"draft-escalated:{u2.get('error', '')[:40]}"] += 1
                else:
                    s = s2
            if s is not None:
                final_sections.append((s, job.silent_by_rules))
            else:
                failures["draft:no answer after routing"] += 1
        qa_rows: list[dict[str, Any]] = []
        rules_rows: list[dict[str, Any]] = []
        for qj in p.questions:
            desk.gateway = small_gw
            a = desk.answer(qj.question, use_model=True)
            usages.append(a.usage)
            failed = a.drafter != "modello"
            if failed:
                failures[f"qa:{a.error[:40]}"] += 1
            if big_gw is not None and (failed or (a.sentences and not any(x.kept for x in a.sentences))):
                escalations["qa"] += 1
                desk.gateway = big_gw
                a2 = desk.answer(qj.question, use_model=True)
                usages.append(a2.usage)
                if a2.drafter == "modello":
                    a = a2
                else:
                    failures[f"qa-escalated:{a2.error[:40]}"] += 1
            qa_rows.append(qa_row(qj, a))
            desk.gateway = None
            rules_rows.append(qa_row(qj, desk.answer(qj.question)))
    finally:
        if ledger is not None:
            ledger.close()
    answerable = sum(1 for q in p.questions if q.expect)
    silent = len(p.questions) - answerable
    tok_in = sum(int(u.get("input_tokens", 0)) for u in usages if u)
    tok_out = sum(int(u.get("output_tokens", 0)) for u in usages if u)
    ms = sorted(int(u.get("ms", 0)) for u in usages if u and u.get("ms"))
    by_model: dict[str, float] = {}
    for u in usages:
        if u and u.get("model"):
            by_model[str(u["model"])] = round(by_model.get(str(u["model"]), 0.0) + float(u.get("cost_usd", 0.0)), 6)
    rules_sections = [(s, s.silent) for s in p.rules_sections]
    res: dict[str, Any] = {
        "what": f"LIVE model ({small}, escalation to {big or 'none'}) against the rules on the same inputs ({label}). "
        "Model drafts have no truth: their numbers say what the verifier kept, not what is right.",
        "provider": "anthropic",
        "model": small,
        "escalate_model": big,
        "set": label,
        "estimate": est,
        "calls": {
            "planned": est["calls"],
            "made": len([u for u in usages if u]),
            "escalations": dict(escalations),
            "failures": dict(sorted(failures.items())),
            "retries": sum(pr.retries for pr in providers),
        },
        "tokens": {"input": tok_in, "output": tok_out},
        "cost_usd": {"total": round(sum(by_model.values()), 6), "by_model": by_model},
        "latency_ms": {"median": statistics.median(ms) if ms else None, "p95": ms[int(0.95 * (len(ms) - 1))] if ms else None},
        "drafts": {
            "model_small_only": draft_metrics(small_sections),
            "model_after_routing": draft_metrics(final_sections),
            "rules": draft_metrics(rules_sections),
        },
        "qa": {
            "model": qa_metrics(qa_rows, answerable, silent),
            "rules": qa_metrics(rules_rows, answerable, silent),
            "rows": qa_rows,
        },
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if verify:
        old = json.loads(out_path.read_text(encoding="utf-8"))

        def comparable(r: dict[str, Any]) -> dict[str, Any]:  # retries happen on the wire and cannot be replayed
            return {k: ({**v, "retries": None} if k == "calls" else v) for k, v in r.items() if k != "measured_at"}

        a_, b_ = comparable(old), comparable(res)
        if a_ != b_:
            raise Refused(f"verify: the replay differs from {out_path.name}")
        log(f"verify: the replay matches {out_path.name}")
        return res
    results_dir.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    log(
        f"wrote {out_path} — cost {res['cost_usd']['total']:.4f} USD, failures {sum(failures.values())}, escalations {dict(escalations)}"
    )
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Live evaluation (Anthropic) under a spend cap; see pifdesk/live.py.")
    ap.add_argument("--provider", choices=["anthropic"], required=True)
    ap.add_argument("--model", default=SMALL)
    ap.add_argument("--escalate-model", default=BIG)
    ap.add_argument("--no-escalate", action="store_true")
    ap.add_argument("--set", default="dev", help="'dev' or a holdout folder (evals/HOLDOUT_FORMAT.md)")
    ap.add_argument("--max-usd", type=float, required=True, help="refuse to start if the worst case is above this")
    ap.add_argument("--draft-products", type=int, default=12, help="how many products get a drafted dossier (10 sections each)")
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--ledger-cap", type=float, default=float(os.environ.get("PIF_LEDGER_CAP_USD", "10")))
    ap.add_argument(
        "--price-small", default="", help="USD per million tokens 'IN,OUT' for --model (check the provider's price page)"
    )
    ap.add_argument("--price-big", default="", help="USD per million tokens 'IN,OUT' for --escalate-model")
    ap.add_argument("--verify", action="store_true", help="replay the cassette, no network, compare with the results file")
    ap.add_argument("--estimate-only", action="store_true")
    a = ap.parse_args(argv)
    for model, price in ((a.model, a.price_small), (a.escalate_model, a.price_big)):
        if price:
            pin, pout = (float(x) for x in price.split(","))
            PRICES[model] = (pin, pout)  # used by the estimate, the run cap and the ledger alike
    try:
        run(a.set, small=a.model, big=None if a.no_escalate else a.escalate_model, max_usd=a.max_usd, n_products=a.draft_products,
            verify=a.verify, estimate_only=a.estimate_only, ledger_path=a.ledger, ledger_cap=a.ledger_cap)  # fmt: skip
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
