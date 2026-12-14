# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The model layer: one gateway, three providers (Anthropic, OpenAI, a local Ollama), strict JSON, a cassette, a spend cap.

Every provider speaks plain HTTP (no vendor SDK) and asks for output that follows a JSON schema:

* Anthropic Messages API, ``output_config.format = {type: json_schema, schema}``;
* OpenAI Chat Completions, ``response_format = {type: json_schema, json_schema: {strict: true, schema}}``;
* Ollama ``/api/chat`` with ``format = <schema>`` and temperature 0.

None of them has been called against the live service from this repository: there is no key here and Ollama is not
installed. They are tested with fake HTTP transports that check the request and feed back recorded response shapes.

The gateway looks in the cassette first (``evals/cassettes/<purpose>/<hash>.json``); with ``PIF_MODEL_CALLS`` unset (the
default, also in CI and in the container) a missing answer raises ``ModelUnavailable`` and the caller keeps the rules.
Spend is capped per process (``PIF_MAX_USD``, default 0.50): a call whose worst case could pass the cap is refused.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from pifdesk.paths import EVALS

CASSETTE = Path(os.environ.get("PIF_CASSETTE", EVALS / "cassettes"))
# USD per million tokens (input, output). ASSUMED list prices for the cap only; check the provider's page before relying on
# them. An unknown model is charged at the most expensive row, so the cap errs on the safe side.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
    "gpt-5-mini": (0.25, 2.0),
    "local": (0.0, 0.0),
}
WORST = (15.0, 75.0)
_DROP = {"default", "maxLength", "minLength", "title", "examples", "minimum", "maximum", "pattern", "format"}


class ModelUnavailable(RuntimeError):
    """No answer: no cassette entry with calls off, no key, the cap, a refusal, a malformed or truncated answer. Rules stay.

    ``usage`` carries the tokens of a call that was billed but gave nothing usable (an empty or truncated answer), and
    ``billed`` says whether the provider may have charged for it."""

    def __init__(self, message: str, usage: Usage | None = None, billed: bool = False) -> None:
        super().__init__(message)
        self.usage = usage
        self.billed = billed


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    ms: int = 0
    cost_usd: float = 0.0
    cached: bool = False
    provider: str = ""
    model: str = ""


def strict_schema(schema: Any) -> Any:
    """Every object closed (additionalProperties false) and every property required, as strict modes demand."""
    if isinstance(schema, list):
        return [strict_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict_schema(v) for k, v in schema.items() if k not in _DROP}
    if out.get("type") == "object" and "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out["properties"])
    return out


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = (0.0, 0.0) if model.startswith("fake") else PRICES.get(model, WORST)
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


class Provider(Protocol):
    name: str
    model: str

    def complete_json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], Usage]: ...


def _json_text(text: str) -> dict[str, Any]:
    try:
        out = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelUnavailable(f"malformed JSON: {exc}") from exc
    if not isinstance(out, dict):
        raise ModelUnavailable("the answer is not a JSON object")
    return out


RETRY_STATUS = {429, 500, 502, 503, 504, 529}


@dataclass
class AnthropicProvider:
    """Messages API with a JSON-schema output format and extended thinking explicitly disabled.

    Without ``thinking: disabled`` a model that thinks by default spends ``max_tokens`` on its thinking and the answer comes
    back empty: that case (no text, or ``stop_reason`` ``max_tokens``) is a billed failure, never an answer. Status 429 and
    5xx are retried with exponential backoff (``retry-after`` honoured, at most ``max_retries`` times)."""

    api_key: str
    model: str = "claude-haiku-5-5"
    base_url: str = "https://api.anthropic.com"
    client: httpx.Client | None = None
    name: str = "anthropic"
    max_retries: int = 4
    backoff_s: float = 2.0
    sleep: Callable[[float], None] = time.sleep
    retries: int = 0  # how many retries this provider has made (for the results file)

    def complete_json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], Usage]:
        c = self.client or httpx.Client(timeout=120)
        t0 = time.perf_counter()
        body_out = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "disabled"},
            "output_config": {"format": {"type": "json_schema", "schema": strict_schema(schema)}},
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        for attempt in range(self.max_retries + 1):
            try:
                r = c.post(f"{self.base_url}/v1/messages", headers=headers, json=body_out)
            except httpx.TimeoutException as exc:  # the request may have been processed: count it as possibly billed
                raise ModelUnavailable(f"anthropic timeout: {type(exc).__name__}", billed=True) from exc
            except httpx.HTTPError as exc:
                raise ModelUnavailable(f"anthropic not reachable: {type(exc).__name__}") from exc
            if r.status_code in RETRY_STATUS and attempt < self.max_retries:
                wait = self.backoff_s * (2**attempt)
                with contextlib.suppress(ValueError):
                    wait = max(wait, float(r.headers.get("retry-after", "0")))
                self.retries += 1
                self.sleep(min(wait, 60.0))
                continue
            break
        if r.status_code != 200:
            raise ModelUnavailable(f"anthropic HTTP {r.status_code}")
        body = r.json()
        u = body.get("usage", {})
        usage = Usage(u.get("input_tokens", 0), u.get("output_tokens", 0), int((time.perf_counter() - t0) * 1000))
        text = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")
        stop = body.get("stop_reason")
        if stop in ("refusal", "max_tokens"):
            raise ModelUnavailable(f"anthropic stop_reason {stop}", usage=usage, billed=True)
        if not text.strip():
            raise ModelUnavailable("anthropic empty answer (no text block)", usage=usage, billed=True)
        try:
            return _json_text(text), usage
        except ModelUnavailable as exc:
            raise ModelUnavailable(str(exc), usage=usage, billed=True) from exc


@dataclass
class OpenAIProvider:
    api_key: str
    model: str = "gpt-5-mini"
    base_url: str = "https://api.openai.com"
    client: httpx.Client | None = None
    name: str = "openai"

    def complete_json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], Usage]:
        c = self.client or httpx.Client(timeout=60)
        t0 = time.perf_counter()
        r = c.post(
            f"{self.base_url}/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "content-type": "application/json"},
            json={
                "model": self.model,
                "max_completion_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "pif_answer", "strict": True, "schema": strict_schema(schema)},
                },
            },
        )
        if r.status_code != 200:
            raise ModelUnavailable(f"openai HTTP {r.status_code}")
        body = r.json()
        choice = (body.get("choices") or [{}])[0]
        msg = choice.get("message", {})
        if msg.get("refusal"):
            raise ModelUnavailable("openai refusal")
        if choice.get("finish_reason") == "length":
            raise ModelUnavailable("openai answer cut by the token limit")
        u = body.get("usage", {})
        usage = Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), int((time.perf_counter() - t0) * 1000))
        return _json_text(msg.get("content") or ""), usage


@dataclass
class OllamaProvider:
    """A local model through Ollama's HTTP API. Not installed here: tested with a fake transport only."""

    model: str = "qwen3:8b"
    base_url: str = "http://127.0.0.1:11434"
    client: httpx.Client | None = None
    name: str = "ollama"

    def complete_json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], Usage]:
        c = self.client or httpx.Client(timeout=300)
        t0 = time.perf_counter()
        try:
            r = c.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": strict_schema(schema),
                    "options": {"temperature": 0, "num_predict": max_tokens},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
            )
        except httpx.HTTPError as exc:
            raise ModelUnavailable(f"ollama not reachable: {type(exc).__name__}") from exc
        if r.status_code != 200:
            raise ModelUnavailable(f"ollama HTTP {r.status_code}")
        body = r.json()
        usage = Usage(body.get("prompt_eval_count", 0), body.get("eval_count", 0), int((time.perf_counter() - t0) * 1000))
        return _json_text(body.get("message", {}).get("content") or ""), usage


@dataclass
class FakeProvider:
    """For tests and evals: answers with a function of the prompt, records nothing outside."""

    fn: Callable[[str, str, dict[str, Any]], dict[str, Any]]
    model: str = "fake"
    name: str = "fake"
    calls: int = 0

    def complete_json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], Usage]:
        self.calls += 1
        out = self.fn(system, user, schema)
        return out, Usage(len(system + user) // 4, len(json.dumps(out)) // 4, 0)


class LedgerFull(ModelUnavailable):
    """The shared spend ledger would pass its cap with this call."""


class Ledger:
    """Spend shared by every process that uses the same file (SQLite, one write transaction per reservation).

    Before a call the worst case is **reserved**; after it the reservation is **settled** at the real cost. The total is
    settled costs plus open reservations, so a cap holds even when several processes run at once or one dies mid-call
    (its reservation stays counted at the worst case)."""

    def __init__(self, path: Path, cap_usd: float) -> None:
        import sqlite3

        self.path, self.cap_usd = Path(path), float(cap_usd)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=30, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS spend(id INTEGER PRIMARY KEY, at TEXT, run TEXT, model TEXT, purpose TEXT, reserved REAL,"
            " actual REAL, note TEXT)"
        )

    def total(self) -> float:
        row = self.db.execute("SELECT coalesce(sum(coalesce(actual, reserved)), 0) FROM spend").fetchone()
        return float(row[0])

    def reserve(self, run: str, model: str, purpose: str, usd: float) -> int:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            spent = self.total()
            if spent + usd > self.cap_usd:
                raise LedgerFull(f"ledger cap: {spent:.4f} + up to {usd:.4f} > {self.cap_usd} USD ({self.path.name})")
            cur = self.db.execute(
                "INSERT INTO spend(at, run, model, purpose, reserved) VALUES (datetime('now'), ?, ?, ?, ?)",
                (run, model, purpose, usd),
            )
            rid = int(cur.lastrowid or 0)
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")
        return rid

    def settle(self, rid: int, usd: float, note: str = "") -> None:
        self.db.execute("UPDATE spend SET actual = ?, note = ? WHERE id = ?", (round(usd, 6), note[:200], rid))

    def close(self) -> None:
        self.db.close()


@dataclass
class Gateway:
    provider: Provider | None
    cassette: Path = CASSETTE
    replay_only: bool = field(default_factory=lambda: os.environ.get("PIF_MODEL_CALLS") != "1")
    max_usd: float = field(default_factory=lambda: float(os.environ.get("PIF_MAX_USD", "0.50")))
    spent_usd: float = 0.0
    record: bool = True
    refresh: bool = False  # re-ask and overwrite the cassette (used to re-record the fake model)
    ledger: Ledger | None = None  # shared spend across processes (the live evaluation)
    run_id: str = ""
    record_failures: bool = False  # keep billed failures (empty, truncated) in the cassette, so a replay counts them too
    lock: threading.Lock = field(default_factory=threading.Lock)

    def key(self, purpose: str, prompt_version: str, cache_id: str) -> Path:
        model = self.provider.model if self.provider else "none"
        name = self.provider.name if self.provider else "none"
        digest = hashlib.sha256(f"{purpose}|{prompt_version}|{name}|{model}|{cache_id}".encode()).hexdigest()[:24]
        return self.cassette / purpose / f"{digest}.json"

    def worst_usd(self, system: str, user: str, max_tokens: int) -> float:
        model = self.provider.model if self.provider else "none"
        return cost_usd(model, (len(system) + len(user)) // 3 + 50, max_tokens)

    def write(self, path: Path, entry: dict[str, Any]) -> None:
        if not self.record:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass  # a read-only disk must not lose the answer for this call

    def call(
        self,
        *,
        purpose: str,
        prompt_version: str,
        system: str,
        user: str,
        schema: dict[str, Any],
        cache_id: str,
        max_tokens: int = 1500,
    ) -> tuple[dict[str, Any], Usage]:
        path = self.key(purpose, prompt_version, cache_id)
        if path.exists() and not self.refresh:
            hit = json.loads(path.read_text(encoding="utf-8"))
            usage = Usage(**{**hit["usage"], "cached": True})
            if hit.get("answer") is None:  # a recorded failure: replayed as a failure
                raise ModelUnavailable(str(hit.get("error", "recorded failure")), usage=usage, billed=usage.cost_usd > 0)
            return hit["answer"], usage
        if self.provider is None:
            raise ModelUnavailable("no model configured")
        if self.replay_only and self.provider.name != "fake":
            raise ModelUnavailable("answer not in the cassette and model calls are off (PIF_MODEL_CALLS != 1)")
        worst = self.worst_usd(system, user, max_tokens)
        with self.lock:
            if self.spent_usd + worst > self.max_usd:
                raise ModelUnavailable(f"spend cap: {self.spent_usd:.4f} + up to {worst:.4f} > {self.max_usd} USD")
        rid = self.ledger.reserve(self.run_id, self.provider.model, purpose, worst) if self.ledger else 0
        head = {"purpose": purpose, "prompt_version": prompt_version, "cache_id": cache_id}
        try:
            answer, usage = self.provider.complete_json(system, user, schema, max_tokens)
        except ModelUnavailable as exc:
            usage = exc.usage or Usage()
            usage.provider, usage.model = self.provider.name, self.provider.model
            billed = (
                cost_usd(self.provider.model, usage.input_tokens, usage.output_tokens)
                if exc.usage
                else (worst if exc.billed else 0.0)
            )
            usage.cost_usd = round(billed, 6)
            with self.lock:
                self.spent_usd += billed
            if self.ledger:
                self.ledger.settle(rid, billed, str(exc))
            if self.record_failures:  # billed or not: a replay must fail in the same way
                self.write(path, {**head, "answer": None, "error": str(exc), "usage": usage.__dict__})
            exc.usage = usage
            raise
        usage.provider, usage.model = self.provider.name, self.provider.model
        usage.cost_usd = round(cost_usd(self.provider.model, usage.input_tokens, usage.output_tokens), 6)
        with self.lock:
            self.spent_usd += usage.cost_usd
        if self.ledger:
            self.ledger.settle(rid, usage.cost_usd)
        self.write(path, {**head, "answer": answer, "usage": usage.__dict__})
        return answer, usage


def from_env(client: httpx.Client | None = None) -> Provider | None:
    """The provider named in PIF_PROVIDER (anthropic | openai | ollama); its key is read from the environment at call time."""
    name = os.environ.get("PIF_PROVIDER", "")
    if name == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
        return AnthropicProvider(os.environ["ANTHROPIC_API_KEY"], os.environ.get("PIF_MODEL", "claude-haiku-5-5"), client=client)
    if name == "openai" and os.environ.get("OPENAI_API_KEY"):
        return OpenAIProvider(os.environ["OPENAI_API_KEY"], os.environ.get("PIF_MODEL", "gpt-5-mini"), client=client)
    if name == "ollama":
        return OllamaProvider(
            os.environ.get("PIF_MODEL", "qwen3:8b"), os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"), client
        )
    return None
