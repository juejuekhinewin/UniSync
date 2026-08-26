# Verified API behaviour (tested against live endpoints)

These notes record where the live APIs differ from `UniSyn-Technical-Plan.md`.
Everything here was confirmed with a real call, not assumed.

## DeepSeek

| Plan says | Reality | Consequence |
|---|---|---|
| `response_format={"type":"json_schema", ...}` | **400 — "This response_format type is unavailable now"** | Use `{"type":"json_object"}` and validate the shape ourselves in `services/schemas.py` |
| (not mentioned) | `deepseek-v4-flash` is a **reasoning model** | Reasoning tokens are billed as completion tokens and consume `max_tokens` *before* any answer is produced |
| (not mentioned) | `reasoning_effort: "none"` disables reasoning | ~9s vs ~22s on a trivial prompt |
| (not mentioned) | `usage.completion_tokens_details` is **absent** when reasoning is off | Never index it directly |

**The dangerous failure mode:** with `max_tokens` too low, the API returns HTTP 200 with an
**empty** `content` string because reasoning consumed the entire budget. This is not an error
response — it must be detected explicitly, or it silently produces a source with no artifacts.

Model IDs confirmed live: `deepseek-v4-flash`, `deepseek-v4-pro`, `deepseek-v4-flash-vision-exp`.
The legacy `deepseek-chat` / `deepseek-reasoner` aliases are indeed gone, as the plan states.

## ElevenLabs Scribe v2

Confirmed working: `POST /v1/speech-to-text`, `model_id=scribe_v2`, `diarize=true`,
`timestamps_granularity=word`.

Real response shape:

```json
{"language_code":"eng","language_probability":0.48,"text":"...",
 "words":[{"text":"...","start":0.0,"end":0.78,"type":"audio_event",
           "speaker_id":"speaker_0","logprob":-0.21}],
 "transcription_id":"...","audio_duration_secs":2.0}
```

- Speaker labels are **`speaker_0`** (lowercase, unpadded). The technical plan's data model
  says `SPEAKER_00`; the feature spec (B4) and the live API agree on `speaker_0`.
- `start` / `end` are **floats in seconds**, not milliseconds. Every artifact in this product is
  keyed on `ts_ms`, so conversion happens once, at the adapter boundary.
- `type` is one of `word` | `spacing` | `audio_event`. Feature spec B2 requires audio events be
  kept out of the lecture text — confirmed present in real output (`[beep]`).
- `logprob` is per word; there is no per-segment confidence, so segment confidence is derived
  as the mean word probability.

**Key scope:** the supplied key carries speech-to-text permission only. `/v1/user/subscription`
and `/v1/models` both return 401 `missing_permissions`. Remaining credits therefore cannot be
read programmatically — quota must be metered on our side (which the plan already requires).

## Spike result (technical plan step 1)

A 265-second synthetic lecture transcript through `generate_lecture`:

| Measure | Value |
|---|---|
| Latency | 52.8 s |
| Prompt tokens | 1,375 |
| Completion tokens | 7,202 — of which **4,992 reasoning** |
| Cost | ~$0.0083 |
| Items dropped by validator | none |

Output was 4 sections, 5 flashcards, 4 quiz items covering all four types, a
3-level mind map, and 10 concepts — every timestamp landing inside the recording.

**Cost model correction.** The plan budgets ~$0.004 of DeepSeek per *hour* of
audio. Reasoning tokens are billed as completion tokens, and this 4.4-minute
transcript alone cost twice that. A realistic figure is **$0.02–0.05 per hour**.
That does not change the plan's conclusion — transcription at ~$0.40/hour is
still an order of magnitude larger and still ~90-95% of unit cost — but the
per-call budget and any user-facing cost display should use the higher number.

**Latency.** Reasoning is slow: ~53 s on a tiny transcript. A 90-minute lecture
should be expected to take several minutes in the generation stage alone. This is
fine for an async pipeline, and is exactly why job status and push notification
are Essential rather than nice-to-have — but a synchronous request would time out.
