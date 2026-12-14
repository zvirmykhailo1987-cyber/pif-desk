# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The live evaluation against a FAKE Anthropic endpoint (no network): routing, failures, retries, caps, the ledger,
the cassette and an offline replay."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from pifdesk import live, llm

KEY = "test-key-not-real"


@pytest.fixture
def holdout(tmp_path: Path) -> Path:
    folder = tmp_path / "mini"
    folder.mkdir()
    products = [
        {"name": "Crema", "kind": "face_cream", "lines": [{"text": "Aqua", "pct": "98.8"}, {"text": "Phenoxyethanol", "pct": "1.2", "function": "conservante"}],
         "truth": []},
        {"name": "Shampoo", "kind": "shampoo", "lines": [{"text": "Aqua", "pct": "98.5"}, {"text": "Salicylic Acid", "pct": "1.5", "function": "antiforfora"}],
         "truth": [], "label_it": "Da non usare per i bambini al di sotto di 3 anni"},
    ]  # fmt: skip
    (folder / "products.json").write_text(json.dumps(products), encoding="utf-8")
    qa = [{"id": "a", "question": "Per quanto tempo va conservato il fascicolo informativo?", "expect": ["art11.1"]},
          {"id": "b", "question": "Qual è il prezzo medio di uno shampoo?", "expect": []}]  # fmt: skip
    (folder / "qa.json").write_text(json.dumps(qa), encoding="utf-8")
    return folder


class FakeAnthropic:
    """Answers like the Messages API; misbehaves on purpose for the small model at chosen call numbers."""

    def __init__(self, truncate: set[int] = frozenset(), empty: set[int] = frozenset(), rate_limited: set[int] = frozenset(),
                 broken: set[int] = frozenset()) -> None:  # fmt: skip
        self.truncate, self.empty, self.rate_limited, self.broken = truncate, empty, rate_limited, broken
        self.calls = 0
        self.small_calls = 0
        self.models: list[str] = []
        self.seen_429: set[int] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        body = json.loads(request.content)
        assert request.headers["x-api-key"] == KEY
        assert body["thinking"] == {"type": "disabled"}  # extended thinking is always off
        assert body["output_config"]["format"]["type"] == "json_schema"
        self.models.append(body["model"])
        usage = {"input_tokens": len(body["messages"][0]["content"]) // 4, "output_tokens": 120}
        if body["model"] == live.SMALL:
            n = self.small_calls
            if n in self.rate_limited and n not in self.seen_429:
                self.seen_429.add(n)
                return httpx.Response(429, headers={"retry-after": "3"}, json={"error": "rate"})
            self.small_calls += 1
            if n in self.broken:
                return httpx.Response(529, json={"error": "overloaded"})
            if n in self.truncate:
                return httpx.Response(200, json={"content": [{"type": "text", "text": '{"sentences": ['}], "stop_reason": "max_tokens",
                                                 "usage": {**usage, "output_tokens": body["max_tokens"]}})  # fmt: skip
            if n in self.empty:
                return httpx.Response(200, json={"content": [], "stop_reason": "end_turn", "usage": usage})
        user = body["messages"][0]["content"]
        m = re.search(r"\[([^\]]+)\] (.{40,})", user)
        src, text = (m.group(1), m.group(2)) if m else ("x", "")
        quote = " ".join(text.split()[:6])
        sentence = {"text": "Secondo la fonte citata.", "citations": [{"source": src, "quote": quote}]}
        answer = {"refused": False, "sentences": [sentence]} if "DOMANDA" in user else {"sentences": [sentence], "silent": False}
        return httpx.Response(
            200, json={"content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn", "usage": usage}
        )


def run(holdout: Path, tmp: Path, fake: Any, **kw: Any) -> dict[str, Any]:
    logs: list[str] = []
    res = live.run(
        str(holdout), max_usd=kw.pop("max_usd", 5.0), n_products=2, client=httpx.Client(transport=httpx.MockTransport(fake)),
        sleep=kw.pop("sleep", lambda s: None), cassette=tmp / "cassette", results_dir=tmp / "results", ledger_path=tmp / "ledger.sqlite",
        log=logs.append, **kw,
    )  # fmt: skip
    res["_log"] = logs
    return res


def test_live_run_counts_failures_retries_escalations_and_replays_offline(holdout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                          capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    sleeps: list[float] = []
    fake = FakeAnthropic(truncate={1}, empty={4}, rate_limited={2}, broken={6, 7, 8, 9, 10})  # 529 on all 5 attempts of one call
    res = run(holdout, tmp_path, fake, sleep=sleeps.append)
    calls = res["calls"]
    assert calls["planned"] == 22  # 2 products x 10 sections + 2 questions
    failures = " ".join(calls["failures"])
    assert "max_tokens" in failures and "empty answer" in failures and "HTTP 529" in failures
    assert calls["escalations"]["draft"] >= 3 and set(fake.models) == {live.SMALL, live.BIG}
    assert calls["retries"] >= 5 and 3.0 in sleeps  # retry-after honoured; 529 retried with backoff until it gave up
    assert res["tokens"]["output"] > 0 and res["cost_usd"]["total"] > 0
    assert set(res["cost_usd"]["by_model"]) == {live.SMALL, live.BIG}
    assert res["drafts"]["rules"]["sections"] == 20 and res["qa"]["rules"]["refused_right"] == 1
    assert res["drafts"]["model_after_routing"]["sections"] == 20
    out = tmp_path / "results" / f"live-{live.SMALL}-mini.json"
    assert out.exists()
    recorded = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "cassette").rglob("*.json")]
    assert any(r["answer"] is None and "max_tokens" in r["error"] for r in recorded)  # a truncated answer is kept as a failure
    ledger = llm.Ledger(tmp_path / "ledger.sqlite", 10)
    assert abs(ledger.total() - res["cost_usd"]["total"]) < 1e-4  # every reservation settled at the real cost
    ledger.close()

    def offline(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the replay must not touch the network")

    monkeypatch.delenv("ANTHROPIC_API_KEY")
    again = run(holdout, tmp_path, offline, verify=True)
    assert "replay matches" in again["_log"][-1] and {**again["calls"], "retries": 0} == {**calls, "retries": 0}
    printed = capsys.readouterr().out + " ".join(res["_log"]) + out.read_text(encoding="utf-8")
    assert KEY not in printed


def test_refusals_before_any_call(holdout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAnthropic()
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with pytest.raises(live.Refused, match="worst case"):
        run(holdout, tmp_path, fake, max_usd=0.0001)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(live.Refused, match="ANTHROPIC_API_KEY is not set"):
        run(holdout, tmp_path, fake)
    with pytest.raises(live.Refused, match="nothing to verify"):
        run(holdout, tmp_path, fake, verify=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    full = llm.Ledger(tmp_path / "ledger.sqlite", 10)
    full.settle(full.reserve("other process", "x", "draft", 9.99), 9.99)
    with pytest.raises(live.Refused, match="ledger has"):
        run(holdout, tmp_path, fake)
    full.close()
    assert fake.calls == 0
    assert run(holdout, tmp_path, fake, estimate_only=True)["estimate"]["calls"] == 22


def test_the_ledger_holds_across_processes(tmp_path: Path) -> None:
    a = llm.Ledger(tmp_path / "l.sqlite", 1.0)
    b = llm.Ledger(tmp_path / "l.sqlite", 1.0)  # another process on the same file
    rid = a.reserve("run-a", "m", "draft", 0.7)
    with pytest.raises(llm.LedgerFull):
        b.reserve("run-b", "m", "draft", 0.4)  # 0.7 reserved by a + 0.4 > 1.0
    a.settle(rid, 0.1)
    assert b.reserve("run-b", "m", "draft", 0.4) and round(b.total(), 6) == 0.5
    a.close()
    b.close()


def test_the_cap_inside_a_run_stops_spending(tmp_path: Path) -> None:
    ledger = llm.Ledger(tmp_path / "l.sqlite", 0.0005)
    fake = FakeAnthropic()
    prov = llm.AnthropicProvider(KEY, live.SMALL, client=httpx.Client(transport=httpx.MockTransport(fake)))
    gw = llm.Gateway(prov, cassette=tmp_path / "c", replay_only=False, max_usd=5, ledger=ledger, record_failures=True)
    with pytest.raises(llm.LedgerFull):
        gw.call(purpose="qa", prompt_version="v", system="s" * 9000, user="DOMANDA: x", schema={}, cache_id="1", max_tokens=1500)
    assert fake.calls == 0


def test_timeouts_are_counted_as_possibly_billed(tmp_path: Path) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    ledger = llm.Ledger(tmp_path / "l.sqlite", 1.0)
    prov = llm.AnthropicProvider(KEY, live.SMALL, client=httpx.Client(transport=httpx.MockTransport(slow)))
    gw = llm.Gateway(prov, cassette=tmp_path / "c", replay_only=False, max_usd=5, ledger=ledger, record_failures=True)
    with pytest.raises(llm.ModelUnavailable, match="timeout"):
        gw.call(purpose="qa", prompt_version="v", system="s", user="u", schema={}, cache_id="1", max_tokens=100)
    assert ledger.total() > 0  # a request that may have been processed is charged at its worst case
    ledger.close()

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(llm.ModelUnavailable, match="not reachable"):
        llm.AnthropicProvider(KEY, client=httpx.Client(transport=httpx.MockTransport(down))).complete_json("s", "u", {}, 10)


def test_command_line(holdout: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert (
        live.main(
            ["--provider", "anthropic", "--set", str(holdout), "--max-usd", "1", "--estimate-only", "--draft-products", "1"]
        )
        == 0
    )
    assert "worst case" in capsys.readouterr().out
    old = dict(llm.PRICES)
    try:
        assert live.main(["--provider", "anthropic", "--set", str(holdout), "--max-usd", "1", "--draft-products", "1",
                          "--price-small", "1,5", "--price-big", "3,15"]) == 2  # fmt: skip
        assert llm.PRICES[live.SMALL] == (1.0, 5.0)
        assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err
    finally:
        llm.PRICES.clear()
        llm.PRICES.update(old)
    assert live.reason_kind("boh") == "altro"
