"""DeepSeek client.

Three things about this API drive the design, all verified against the live
endpoint (see docs/API-NOTES.md):

1. ``response_format={"type":"json_schema"}`` returns **400 — unavailable**.
   We use ``json_object`` and validate the shape ourselves.
2. ``deepseek-v4-flash`` is a **reasoning model**. Reasoning tokens are drawn
   from ``max_tokens`` before a single character of answer is emitted, so too
   small a ceiling yields HTTP 200 with an *empty* content string. That is a
   silent, total failure and is handled explicitly below.
3. Prefix caching only fires when the leading bytes are identical, so the
   system prompt is a constant and the variable part always goes last.
"""
from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass

import httpx

from app.config import Config

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4


class LLMError(Exception):
    def __init__(self, message: str, code: str = "llm_error", retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(slots=True)
class LLMResult:
    data: dict
    raw: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0

    @property
    def cost_usd(self) -> float:
        """Rough order-of-magnitude only. Transcription dominates unit cost by
        roughly 100x, so this exists for the usage dashboard, not billing."""
        cache_hit = self.cached_tokens
        cache_miss = max(0, self.prompt_tokens - cache_hit)
        return (cache_miss * 0.27 + cache_hit * 0.027 + self.completion_tokens * 1.10) / 1_000_000


def _client() -> httpx.Client:
    if not Config.DEEPSEEK_API_KEY:
        raise LLMError("DEEPSEEK_API_KEY is not configured.", "config_error", retryable=False)
    return httpx.Client(
        base_url=Config.DEEPSEEK_BASE_URL,
        headers={"Authorization": f"Bearer {Config.DEEPSEEK_API_KEY}",
                 "Content-Type": "application/json"},
        timeout=httpx.Timeout(Config.DEEPSEEK_TIMEOUT_S, connect=30.0),
    )


def complete_json(
    system: str,
    user: str,
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    temperature: float | None = None,
    thinking: bool | None = None,
) -> LLMResult:
    """One JSON-returning completion, with retries and empty-content recovery."""
    model = model or Config.DEEPSEEK_MODEL
    budget = max_tokens or Config.DEEPSEEK_MAX_TOKENS

    payload: dict = {
        "model": model,
        # System prompt first and byte-identical: this is what the prefix cache
        # keys on. The variable transcript goes last, deliberately.
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": budget,
    }
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
    if thinking is not None:
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
    if temperature is not None:
        payload["temperature"] = temperature

    last_error: str = "unknown"
    with _client() as client:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                resp = client.post("/chat/completions", json=payload)
            except httpx.TimeoutException:
                last_error = "request timed out"
                _backoff(attempt)
                continue
            except httpx.HTTPError as exc:
                last_error = str(exc)
                _backoff(attempt)
                continue

            if resp.status_code in RETRY_STATUS:
                last_error = f"HTTP {resp.status_code}"
                # A rate limit must never fail the job — and above all must
                # never cascade into re-transcription, which costs real money.
                _backoff(attempt, resp)
                continue

            if resp.status_code == 401:
                raise LLMError("DeepSeek rejected the API key.", "auth", retryable=False)

            if resp.status_code >= 400:
                detail = _detail(resp)
                # 400/422 are our bug, not a transient fault. Retrying an
                # identical malformed request just burns time.
                raise LLMError(f"DeepSeek rejected the request: {detail}",
                               "bad_request", retryable=False)

            body = resp.json()
            choice = (body.get("choices") or [{}])[0]
            content = (choice.get("message") or {}).get("content") or ""
            usage = body.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            reasoning = int(details.get("reasoning_tokens") or 0)

            if not content.strip():
                # The silent failure mode: reasoning ate the whole budget.
                finish = choice.get("finish_reason")
                if attempt < MAX_ATTEMPTS:
                    payload["max_tokens"] = min(budget * 2, 64000)
                    budget = payload["max_tokens"]
                    log.warning(
                        "empty content (finish=%s, reasoning=%s) — raising max_tokens to %s",
                        finish, reasoning, budget,
                    )
                    continue
                raise LLMError(
                    "The model returned an empty response. The recording may be "
                    "too long to summarise in one pass.", "empty_response",
                )

            try:
                data = json.loads(content)
            except json.JSONDecodeError:
                data = _salvage(content)
                if data is None:
                    last_error = "response was not valid JSON"
                    if attempt < MAX_ATTEMPTS:
                        continue
                    raise LLMError("The model returned malformed JSON.", "bad_json")

            return LLMResult(
                data=data,
                raw=content,
                model=model,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                reasoning_tokens=reasoning,
                cached_tokens=int(usage.get("prompt_cache_hit_tokens") or 0),
            )

    raise LLMError(f"DeepSeek was unreachable ({last_error}).", "unreachable")


def _detail(resp: httpx.Response) -> str:
    try:
        return str((resp.json().get("error") or {}).get("message") or resp.text[:200])
    except Exception:
        return resp.text[:200]


def _backoff(attempt: int, resp: httpx.Response | None = None) -> None:
    if resp is not None:
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            try:
                time.sleep(min(60.0, float(retry_after)))
                return
            except ValueError:
                pass
    # Jittered exponential backoff — without jitter, parallel workers retry in
    # lockstep and rebuild the very spike that rate-limited them.
    time.sleep(min(30.0, (2 ** attempt) + random.random()))


def _salvage(content: str) -> dict | None:
    """Recover JSON from a response wrapped in prose or a markdown fence."""
    text = content.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text[3:]
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None
