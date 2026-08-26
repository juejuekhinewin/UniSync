# UniSyn — Technical Plan

A self-hosted progressive web app that turns lectures and meeting recordings into
structured, studyable knowledge. Bilingual English / Myanmar.

**Two modules, one pipeline.** Learning (recording → notes, flashcards, quizzes)
and Meetings (audio → transcript, actions, decisions) share ingest, transcription,
storage, and search. Only the prompt and output schema differ.

---

## 1. Stack

| Layer | Choice | Why |
|---|---|---|
| API | Flask 3, app factory | Same language as the media tooling |
| WSGI | gunicorn + nginx | nginx buffers uploads, serves media |
| DB | SQLite + WAL | Single file, no server, ample at this scale |
| ORM | SQLAlchemy 2 + Flask-Migrate | Keeps a Postgres migration path open |
| Queue | Huey (`SqliteHuey`) | File-backed, no Redis process |
| ASR | ElevenLabs Scribe v2 | Diarization + word timestamps in one call |
| LLM | DeepSeek `v4-flash` (escalate `v4-pro`) | 1M context, JSON schema, very cheap |
| Full-text | SQLite FTS5 | Built in; trigram tokenizer for Burmese |
| Vectors | sqlite-vec | Loadable extension, replaces pgvector |
| Media | Local disk, content-addressed | No cloud dependency |
| Client | React + Vite + Workbox | Same-origin, served from Flask static |
| Auth | flask-jwt-extended | Tokens reachable from the service worker |
| Scheduler | FSRS (`ts-fsrs`), client-side | Reviews work fully offline |
| DB backup | Litestream | Continuous, point-in-time |
| File backup | restic | Nightly, dedup-friendly |

Two processes, one repo: `web` (gunicorn) and `worker` (Huey). Both CPU-only —
no GPU anywhere in the system.

**Core AI dependencies:** ElevenLabs and DeepSeek. YouTube lecture-link ingest
optionally uses the official YouTube Data API and uses `yt-dlp` for caption/audio
extraction. File uploads and meeting capture continue to run without YouTube.

---

## 2. Repository layout

```
unisyn/
├── app/
│   ├── __init__.py            # create_app()
│   ├── config.py
│   ├── extensions.py          # db, migrate, jwt, huey
│   ├── models/
│   │   ├── user.py
│   │   ├── source.py          # Source, Segment, Speaker
│   │   ├── learn.py           # Section, Card, Review, QuizItem, Attempt
│   │   └── meeting.py         # ActionItem, Decision, OpenQuestion
│   ├── api/
│   │   ├── auth.py
│   │   ├── sources.py         # upload, ingest, status
│   │   ├── learn.py           # cards, reviews, quiz
│   │   ├── meetings.py
│   │   ├── media.py           # authed X-Accel-Redirect
│   │   ├── search.py          # FTS5 + sqlite-vec
│   │   └── webhooks.py        # Scribe callback
│   ├── services/
│   │   ├── storage.py         # content-addressed disk store
│   │   ├── transcode.py       # ffmpeg
│   │   ├── scribe.py          # ElevenLabs client
│   │   ├── deepseek.py        # LLM client
│   │   ├── schemas.py         # JSON schemas for LLM output
│   │   ├── search.py          # isolate FTS5/sqlite-vec here
│   │   ├── translate.py       # EN → MY
│   │   └── myanmar.py         # Zawgyi detect/convert, syllable breaks
│   ├── tasks/
│   │   ├── ingest.py
│   │   ├── generate.py
│   │   ├── poll.py            # webhook fallback
│   │   └── maintenance.py     # orphan sweep, quota, retention
│   └── static/                # built client lands here
├── client/                    # React + Vite PWA
├── migrations/
├── data/                      # gitignored, persistent volume
├── wsgi.py
└── worker.py
```

---

## 3. Pipeline

```
                   Lecture URL                         File/live upload
                        │                                      │
            YouTube metadata + captions                       ▼
                        │                             nginx buffers → Flask
              ┌─────────┴─────────┐                            │
          captions found       no captions            store() + dedupe
              │                    │                            │
              │            yt-dlp audio download               │
              │                    └────────────┬───────────────┘
              │                                 ▼
              │                  ffmpeg → mono 16kHz opus 24k
              │                                 │
              │                                 ▼
              │                 ElevenLabs Scribe v2 + keyterms
              │                                 │
              └─────────────────┬───────────────┘
                                ▼
                     Segments + Speakers → SQLite
                                          │
                              speaker naming UI (user)
                                          │
                                          ▼
                      DeepSeek V4 Flash — one call, JSON schema
                                          │
                ┌─────────────────────────┴─────────────────────────┐
                ▼                                                   ▼
        LECTURE artifacts                                   MEETING artifacts
   sections · flashcards · quiz                     actions · decisions · questions
      all timestamp-anchored                          owner · due · timestamp
                └─────────────────────────┬─────────────────────────┘
                                          ▼
                          FTS5 index + sqlite-vec embeddings
                                          │
                                          ▼
                        Web Push → client → IndexedDB (offline)
```

Each stage is a separate Huey task so failures retry independently. A DeepSeek
rate-limit must never trigger re-transcription — that costs real money.

---

## 4. Data model

```
User        id, email, pw_hash, locale, minutes_used, minutes_quota

Source      id, user_id, kind(lecture|meeting), title,
            origin(upload|youtube_captions|youtube_asr), external_id,
            digest, audio_digest, mime, duration_s, bytes,
            state, el_task_id, keyterms_json, lang,
            retention(original|audio|none), error, created_at
            UNIQUE(user_id, digest)

Segment     id, source_id, start_ms, end_ms, speaker_id, text, confidence
            → FTS5 virtual table mirrors `text`

Speaker     id, source_id, label(SPEAKER_00), name, sample_start_ms, talk_ms

Section     id, source_id, order, start_ms, end_ms, title, summary_md, terms_json
Card        id, source_id, section_id, front, back, ts_ms, difficulty
Review      id, card_id, user_id, rating, reviewed_at, fsrs_state_json
QuizItem    id, source_id, type, stem, options_json, answer, explanation, ts_ms
Attempt     id, quiz_item_id, user_id, response, correct, answered_at

ActionItem  id, source_id, text, owner_speaker_id, due_date, ts_ms,
            confidence, status
Decision    id, source_id, text, ts_ms
OpenQuestion id, source_id, text, ts_ms

Translation id, entity_type, entity_id, lang, field, text
            UNIQUE(entity_type, entity_id, lang, field)

Concept     id, user_id, name, name_my
ConceptLink id, concept_id, source_id, section_id, weight
```

**Translation as a side table**, not columns. The toggle becomes one indexed
lookup, translations generate lazily, and adding a third language costs nothing.

**Store DeepSeek's raw JSON too**, on Source. You will change your schema often
early on and re-parsing beats re-generating.

---

## 5. Critical configuration

### SQLite pragmas — set on every connection

```python
@event.listens_for(Engine, "connect")
def _pragmas(conn, _):
    c = conn.cursor()
    c.execute("PRAGMA journal_mode=WAL")     # readers don't block writers
    c.execute("PRAGMA busy_timeout=5000")    # wait, don't fail
    c.execute("PRAGMA synchronous=NORMAL")   # safe under WAL, much faster
    c.execute("PRAGMA foreign_keys=ON")      # OFF by default
    c.close()
```

Only one writer at a time is permitted. **Never hold a transaction open across an
HTTP call** to ElevenLabs or DeepSeek. Fetch first, commit second.

Keep `queue.db` in a separate file from `app.db` — the queue is write-churny and
would block application reads.

### Storage — content-addressed, atomic

```
data/
├── db/app.db  db/queue.db
├── media/ab/cd/<sha256>          originals
├── audio/ab/cd/<sha256>.opus     16kHz mono, what Scribe gets
└── tmp/                          same filesystem, for atomic rename
```

Stream in 1 MB chunks, hash while writing, `os.replace()` from `tmp/` into place.
Never `read()` a whole file. Never use the client's filename as a path.
Dedupe on digest — the same lecture uploaded twice is one file *and* one
transcription charge.

### nginx

```nginx
client_max_body_size 0;          # no request-size cap
proxy_request_buffering on;      # absorb slow clients, protect gunicorn

location /_media/ {
    internal;                    # only reachable via X-Accel-Redirect
    alias /var/lib/unisyn/;
}
```

`gunicorn --timeout 300 --worker-class gevent`. Flask leaves
`MAX_CONTENT_LENGTH` unset; large recordings use the resumable chunk endpoint.

### Media serving

Authenticate in Flask, delegate bytes to nginx via `X-Accel-Redirect`. Range
requests are **required** — seek-to-timestamp is the core feature and without
Range the browser downloads the whole file before seeking. `media/` must not sit
inside any publicly served directory; unguessable names are not authorization.

---

## 6. ElevenLabs Scribe v2

```python
result = client.speech_to_text.convert(
    file=open(audio_path, "rb"),
    model_id="scribe_v2",
    diarize=True,
    timestamps_granularity="word",
    keyterms=source.keyterms,          # glossary — big accuracy win
    webhook=True, callback_url=cfg.CALLBACK_URL,
)
```

- **Keyterm prompting** (up to 1000 terms) is the highest-leverage option. Pass
  the syllabus glossary, lecturer name, and jargon. Wrong jargon transcription
  silently corrupts every flashcard downstream. Store keyterms on the course and
  reuse across its lectures.
- **Entity detection** flags PII/PHI/payment data with timestamps — ship this as
  a "redact" toggle for meeting transcripts.
- **Multi-language in one file** handles Burmese–English code-switching natively.
- **Diarization** returns `SPEAKER_00`, up to 32 speakers.

### Webhook receiver — verify and be idempotent

```python
@bp.post("/webhooks/elevenlabs")
def done():
    raw = request.get_data()
    expected = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get("ElevenLabs-Signature",""), expected):
        abort(401)
    src = Source.query.filter_by(el_task_id=request.json["task_id"]).one_or_none()
    if not src or src.state == "transcribed":
        return "", 200                 # unknown or duplicate — ack anyway
    save_transcript(src, request.json)
    generate_artifacts(src.id)
    return "", 200
```

This endpoint is public and unauthenticated. Signature check and idempotency are
both mandatory — webhooks are re-delivered.

**Polling fallback** (Huey periodic task, every 15s) for any source stuck in
`transcribing` past 60s. You need this behind NAT and in local development;
`cloudflared tunnel` covers dev if you'd rather use webhooks there.

---

## 7. DeepSeek V4

```python
resp = client.chat.completions.create(
    model="deepseek-v4-flash",
    messages=[
        {"role": "system", "content": LECTURE_SYSTEM},   # byte-identical every call
        {"role": "user",   "content": transcript_json},  # variable part LAST
    ],
    response_format={"type": "json_schema", "json_schema": LECTURE_SCHEMA},
)
```

- Prefix caching fires only when the stable prefix is byte-identical and comes
  first. Cached input is ~98% cheaper. Never interpolate a timestamp or user ID
  into the system prompt.
- 1M context means a 3-hour lecture (~40K tokens) fits in one call — no
  map-reduce chunking needed.
- Escalate to `v4-pro` only on validation failure or user thumbs-down.
- Off-peak scheduling halves cost; peak is 01:00–04:00 and 06:00–10:00 UTC.
- Legacy `deepseek-chat` / `deepseek-reasoner` aliases are retired — use the
  explicit `v4-flash` / `v4-pro` IDs.

### Lecture schema (shape)

```json
{
  "lang": "en",
  "sections": [{
    "title": "", "start_ms": 0, "end_ms": 0,
    "summary_md": "", "key_terms": [{"term": "", "definition": ""}]
  }],
  "flashcards": [{"front": "", "back": "", "ts_ms": 0, "difficulty": 1-5}],
  "quiz": [{
    "type": "mcq",
    "stem": "", "options": ["", "", "", ""], "answer": "", "explanation": "",
    "ts_ms": 0, "bloom": "recall|apply|analyze"
  }],
  "prerequisites": [""],
  "concepts": [""]
}
```

### Meeting schema (shape)

```json
{
  "speaker_count": 0,
  "summary_md": "",
  "action_items": [{
    "text": "", "owner": "SPEAKER_01", "due_date": "YYYY-MM-DD|null",
    "ts_ms": 0, "confidence": 0.0-1.0
  }],
  "decisions": [{"text": "", "ts_ms": 0}],
  "open_questions": [{"text": "", "ts_ms": 0}],
  "commitments": [{"text": "", "owner": "", "soft_deadline": "", "ts_ms": 0}]
}
```

**Every artifact carries `ts_ms`.** This is not decoration — it is the product.
Quiz validation requires exactly four unique options and an answer equal to one
of them. Invalid shapes are dropped before persistence.

---

## 8. Myanmar language layer

| Problem | Fix |
|---|---|
| Zawgyi vs Unicode encoding | Google `myanmar-tools`, detect + convert on all text input |
| Tofu boxes | Bundle Noto Sans Myanmar / Pyidaungsu as a webfont |
| No spaces → broken line wrap | Syllable-aware zero-width space insertion |
| FTS5 tokenizer fails | Use `trigram` tokenizer for Burmese content |
| Technical terms mistranslated | Instruct DeepSeek to preserve English jargon + Myanmar gloss |

**Term policy:** a student studying biology in Myanmar needs "mitochondria" to
stay "mitochondria," because that is what the exam says. Generate bilingual term
pairs, never a full replacement.

Translate lazily on first toggle, then cache in the `Translation` table forever.

Scribe v2 handles Burmese directly, so ASR in Burmese is viable — but test it on
your own real classroom recordings before betting features on it.

---

## 9. Features

### MVP
- Audio and video file upload ingest
- Timestamped structured summary (sections, key terms)
- Flashcards with FSRS scheduling
- Quiz generation with explanations
- Meeting: speaker count, diarized transcript, action items, decisions, todos
- EN ⇄ MY toggle
- PWA install + offline review

### Essential — the app feels broken without these
- **Timestamp jump-back everywhere.** Card → tap → video at 14:32. The core loop.
- **Speaker naming UI.** Play 5s of each speaker, user types a name. Twenty
  seconds of work that transforms every downstream artifact.
- **Keyterm entry at upload.** Paste a syllabus; reuse per course.
- **Editable transcript + regenerate.** ASR is never perfect and one bad word
  poisons a flashcard.
- **Confidence flags on action items.** Low confidence surfaces for review rather
  than silently entering someone's todo list.
- **Job status polling + Web Push.** Processing takes minutes; users must be able
  to close the app.
- **Per-user audio-minute quota**, enforced server-side.
- **Retention choice per source**: keep original / audio only / discard.
- **Zawgyi handling, Myanmar webfont, trigram FTS.**

### Differentiators
- **Ask-the-lecture RAG chat** with timestamp citations (sqlite-vec).
- **Cross-source concept graph.** The same concept across three lectures links
  together — "everything I have on Fourier transforms." This is the *Syn*; without
  it UniSyn is two unrelated tools sharing a login.
- **Study plan + exam countdown.** FSRS state × quiz performance × exam date →
  "here's your 30 minutes today."
- **Focused exports.** Detailed bilingual lecture study notes, study-note
  Markdown, and comprehensive bilingual meeting minutes with the full script.
- **File Handling API** — open `.mp3` recordings directly into the app.
- **PII redaction toggle** for meetings, from Scribe entity detection.
- **Speaking-time distribution** per participant.

---

## 10. Cost model

Per hour of audio:

| Item | Cost |
|---|---|
| Scribe v2 | ~$0.40 |
| DeepSeek Flash (~15K in / 8K out) | ~$0.004 |
| **Total** | **~$0.40** |

**Transcription is ~99% of unit cost.** The main consequence:

1. **Meter the free tier in audio-minutes, not uploads.** "10 uploads/month" is
   meaningless when one upload is a 4-hour recording.

Dedupe by digest also cuts cost directly — two students uploading the same
lecture pay once.

ElevenLabs credits and concurrency are shared across their whole platform, so
don't add TTS features casually; they eat transcription capacity.

---

## 11. Operations

**Disk is now a failure mode.**
- Do not block uploads based on disk-use percentage. Monitor free space and show
  operational warnings, while allowing users to continue uploading.
- Weekly orphan sweep: delete files whose reference count is zero (refcount, not
  existence — you are deduping).
- Retention policy keeps this bounded; audio-only is ~1.5% of original size and
  still supports seek playback.

**Backups — two systems, both required.**
```bash
litestream replicate data/db/app.db file:///backup/app     # continuous, PITR
restic backup data/media data/audio                        # nightly
```
Content-addressed files never change, so restic incrementals are tiny. Test a
restore once, before you need it.

**Persistent volume.** `data/` must live on a real disk. Most PaaS ephemeral
filesystems delete it on redeploy. Never `cp` a live `.db` — use `VACUUM INTO`.

**Environment**
```
FLASK_SECRET, JWT_SECRET
ELEVENLABS_API_KEY, EL_WEBHOOK_SECRET, CALLBACK_URL
DEEPSEEK_API_KEY
DATA_DIR=/var/lib/unisyn
VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY
```

---

## 12. Build order

1. **Spike.** No auth, no UI polish: recording → transcript → DeepSeek → JSON on
   screen. Proves your prompts and schemas before anything else is built.
2. Auth, models, migrations, storage service, upload + ffmpeg.
3. Scribe integration, webhook + polling fallback, speaker naming.
4. Flashcards + FSRS + quiz.
5. Meeting module — mostly a second prompt over the same pipeline.
6. PWA shell, IndexedDB, offline review, Web Push.
7. Myanmar layer.
8. RAG chat, concept graph, exports.

Myanmar goes late deliberately. Retrofitting translation onto a settled schema is
easy; maintaining two languages against a schema still in flux halves your speed.

---

## 13. Risks

| Risk | Mitigation |
|---|---|
| SQLite single-writer contention | Short transactions; never write across an API call |
| Ephemeral filesystem wipes `data/` | Persistent volume, verified before launch |
| Diarization degrades on crosstalk / bad mics | Present speaker count as an estimate in UI |
| Burmese ASR accuracy unknown | Test on your own recordings before shipping features |
| Webhook unreachable behind NAT | Polling fallback shipped from day one |
| Runaway transcription cost | Minute quota + content-addressed dedupe |
| Uploads tie up workers | nginx buffering; resumable chunked upload later |

---

## 14. Migration path (if you outgrow SQLite)

Realistic ceiling is low thousands of users; the read-heavy review workload suits
SQLite well. If write contention bites:

- Stay inside SQLAlchemy; avoid SQLite-specific SQL in models.
- Isolate FTS5 and sqlite-vec behind `services/search.py` — those are the only
  two pieces that don't port. Swapping to Postgres + tsvector + pgvector becomes
  a one-file change.
- Swap `SqliteHuey` → `RedisHuey` (same task API).
- Swap disk storage → S3/R2 behind `services/storage.py` (same interface).

Every cloud-shaped dependency is already behind a service module, on purpose.
