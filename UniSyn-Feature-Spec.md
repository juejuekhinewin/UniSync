# UniSyn — Detailed Feature Specification

Companion to `UniSyn-Technical-Plan.md`. Every feature across all three tiers,
written as: what it does, how it behaves, what data it touches, endpoints,
edge cases, and how you know it's finished.

**Legend** — `[T1]` MVP · `[T2]` Essential · `[T3]` Differentiator · **P#** build phase

---

# A. Ingest

## A1. YouTube lecture URL `[T1]` **P1**

**Behavior**
1. The YouTube URL option is shown only in the Learning/lecture capture card. Meetings support file upload and live recording only.
2. Accept one video URL, normalize it to an 11-character video ID, and reject playlists, malformed links, live/upcoming broadcasts, private videos, and recordings over 10 hours.
3. Use the official YouTube Data API for canonical title, duration, thumbnail, caption availability, and upload status when `YOUTUBE_API_KEY` is configured.
4. Prefer manual captions, then automatic captions. Convert caption cues directly to timestamped transcript segments without charging transcription minutes.
5. If captions are unavailable, download audio with `yt-dlp` and pass it through the normal Scribe pipeline. Signed-in cookie configuration is optional and never exposed by the health endpoint.

**Endpoint** `POST /api/sources/youtube` with `{url, kind: "lecture", keyterms?}` → `{source_id}`

**Edge cases** A request with `kind: "meeting"` is rejected before a source is created · duplicate video IDs return the existing lecture · anonymous/age-gated blocks produce actionable retryable errors · expired cookies never silently fall back to a misleading success state

**Done when** A captioned lecture produces ready timestamped study artifacts without Scribe usage, and the same URL cannot be added as a meeting.

---

## A2. File upload `[T1]` **P1**

**Behavior**
1. Client checks file size and duration locally, warns before starting if it exceeds remaining quota.
2. nginx buffers the body; Flask streams to `tmp/` in 1 MB chunks, hashing as it writes.
3. On completion: `os.replace()` into `media/ab/cd/<sha256>`. If the digest already exists, discard the temp file and link the existing one — dedupe.
4. Sniff MIME from content, never trust the extension or filename.
5. Enqueue transcode.

**Accepted** Audio: MP3, WAV, M4A, FLAC, OGG, WebM, AAC, AIFF, Opus · Video: MP4, AVI, MKV, MOV, WMV, FLV, WebM, MPEG, 3GPP

**Endpoints** `POST /api/sources/upload` (multipart) → `{source_id}`

**Edge cases**
- Disk usage is monitored and alerted, but never used to reject an upload
- Upload aborted mid-stream → `tmp/` file orphaned; swept hourly
- Zero-byte or corrupt file → ffmpeg probe fails → mark `error`, refund quota
- File > 10 hours → reject at validation because it exceeds the transcription provider's duration ceiling; file size itself is unlimited
- Same file uploaded by two users → one file on disk, two `Source` rows, one transcription charge

**Done when** A 1 GB MOV uploads on a slow connection without tying up a worker or timing out.

---

## A3. Resumable chunked upload `[T3]` **P8**

**Purpose** Intermittent connections — directly relevant to Myanmar users on mobile data.

**Behavior** Uppy on the client, tus protocol. Chunks land in `tmp/<upload_id>/`, concatenated and hashed on the final chunk. Upload state survives a page refresh and a network drop.

**Build this when** upload failures become your top support complaint — not before.

---

## A4. Transcode `[T1]` **P1**

**Behavior** ffmpeg → mono, 16 kHz, Opus @ 24 kbps. A 90-minute lecture goes from ~1 GB to ~16 MB with no accuracy loss, since ASR discards everything above 8 kHz anyway.

```
ffmpeg -i src -vn -ac 1 -ar 16000 -c:a libopus -b:a 24k -y dst
```

**Edge cases** No audio stream in the video → error early with a useful message · DRM-protected file → ffmpeg fails, report plainly · 30-minute timeout on the subprocess · Store `audio_digest` separately so retention can drop the original while keeping playback audio

---

## A5. Retention policy `[T2]` **P1**

**Purpose** Your disk is finite now. This is what keeps it bounded.

**Behavior** Per-source choice, defaulting from a user-level preference:

| Mode | Keeps | Size | Playback |
|---|---|---|---|
| `original` | Source video/audio | 100% | Full video |
| `audio` | Opus only | ~1.5% | Audio + seek |
| `none` | Transcript only | ~0% | No playback |

Applied after successful transcription and artifact generation, never before. Deletion decrements a refcount and only unlinks at zero — files are shared by dedupe.

**Edge cases** User changes retention after deletion → cannot restore; warn explicitly at the point of choice · Never delete on a failed run, the file may be needed for a retry

---

## A6. Storage quota + minute quota `[T2]` **P1**

**Purpose** Transcription is ~99% of unit cost. Metering uploads is meaningless when one upload can be four hours.

**Behavior**
- `User.minutes_quota` / `minutes_used`, reset monthly
- Checked **before** enqueueing transcription, using probed duration
- Dedupe hits consume zero minutes
- Refund on failure
- Show remaining minutes in the upload dialog and a warning banner at 80%

**Endpoints** `GET /api/me/usage` → `{minutes_used, minutes_quota, bytes_used, resets_at}`

**Edge cases** Duration unknown until probe → reserve an estimate, reconcile after · Concurrent uploads racing the quota → check inside the same transaction as the reservation

---

# B. Transcription

## B1. Scribe v2 integration `[T1]` **P2**

**Call**
```python
result = client.speech_to_text.convert(
    file=f, model_id="scribe_v2",
    diarize=True, timestamps_granularity="word",
    keyterms=source.keyterms[:100],
    language_code=source.lang or None,
)
```

**Behavior** Blocking call inside a Huey task. Raise the HTTP timeout and `task_time_limit` above your longest expected file. Retry 3× with backoff on 429 and 5xx; never retry on 422.

**Store** `result.text`, `language_code`, `language_probability`, full word array as JSON on the Source, plus derived Segments.

**Edge cases** 401 → surface as a config error to the operator, not the user · 429 → back off, don't fail the job · Silence or music-only audio → empty transcript; mark `error='no_speech'` rather than generating nonsense artifacts · Language probability < 0.6 → flag for user confirmation

---

## B2. Word → Segment adapter `[T1]` **P2**

**Purpose** Scribe returns a flat word array; everything downstream wants speaker-grouped chunks.

**Rules** Start a new segment on: speaker change, pause > 0.8s, or segment length > 30s. Skip `spacing` for Burmese (no spaces). Store `audio_event` words separately — laughter and applause are useful meeting signals but noise in a lecture.

**Result** Segments short enough to be good jump targets, clean units for FTS5 and embeddings.

---

## B3. Keyterm prompting `[T2]` **P2**

**Purpose** The highest-leverage accuracy control you have. Mis-transcribed jargon silently corrupts every flashcard built on it.

**Behavior**
- Free-text or paste box at upload: glossary, lecturer name, course-specific jargon
- Stored on the Course and reused for every lecture in it
- Hard cap 100 terms — rank by rarity, drop common words automatically
- After the first lecture in a course, offer to auto-suggest terms from its extracted key terms

**Edge cases** > 100 supplied → truncate with a visible notice, don't silently drop · Terms in Myanmar script → pass through unchanged

---

## B4. Speaker naming `[T2]` **P2**

**Purpose** Scribe returns `speaker_0`. Twenty seconds of user work transforms every downstream artifact.

**Behavior**
1. After transcription, if `speaker_count > 1`, show a naming card before artifacts are generated
2. For each speaker: a 5-second audio sample from their longest uninterrupted turn, total talk time, and a name field
3. Optional "this is me" flag → links to the user account
4. Names propagate into action item owners, transcript labels, and speaking-time charts
5. Skippable — falls back to "Speaker 1", "Speaker 2"

**Data** `Speaker(label, name, sample_start_ms, talk_ms, is_self)`

**Endpoints** `GET /api/sources/{id}/speakers` · `PATCH /api/sources/{id}/speakers`

**Edge cases** Diarization merges two quiet speakers → allow manual split later, or at minimum let the user note it · 15+ speakers → show top 8 by talk time, collapse the rest · Single speaker → skip the step entirely

---

## B5. Editable transcript + regenerate `[T2]` **P2**

**Purpose** ASR is never perfect. One wrong word poisons a flashcard permanently.

**Behavior**
- Transcript view synced to playback; the active segment highlights as audio plays
- Click any segment to edit text inline; word timings are preserved proportionally
- Reassign a segment's speaker from a dropdown
- Merge and split segments
- Edited segments flagged `edited=true` and excluded from confidence warnings
- A "Regenerate artifacts" button re-runs DeepSeek on the corrected transcript

**Regeneration rules** Preserve FSRS review history for cards whose `front` is unchanged. Warn that edited or removed cards lose their history. Never silently reset progress.

**Endpoints** `PATCH /api/segments/{id}` · `POST /api/sources/{id}/regenerate`

**Edge cases** Regeneration is a full-price DeepSeek call — cheap (~$0.004), but rate-limit to a few per hour per source · Concurrent edits from two tabs → last write wins, with a stale-version warning

---

## B6. Job status + progress `[T2]` **P2**

**Behavior** `GET /api/sources/{id}/status` → `{state, stage, pct, eta_s, error}`. Client polls every 2s while the tab is visible; stops when hidden and relies on push.

**Stages** `queued → downloading → transcoding → transcribing → generating → embedding → ready` (or `error`)

**Edge cases** Job stuck > 60s past expected → a periodic Huey task marks it stalled and retries once · Worker crash mid-job → state is persisted per stage, so retry resumes rather than restarting

---

## B7. PII redaction `[T3]` **P8**

**Purpose** Meeting transcripts routinely contain account numbers, addresses, and health details.

**Behavior** Scribe entity detection returns categories with timestamps. Toggle per source: highlight only, or mask in the stored transcript. Masking is applied before artifact generation so DeepSeek never sees the raw values. Original remains recoverable for 30 days unless the user chooses hard redaction.

**Edge cases** False positives on course numbers and dates → require review before hard redaction, never auto-destroy

---

# C. Learning module

## C1. Structured summary with timestamps `[T1]` **P3**

**Behavior** One DeepSeek call returns ordered sections, each with title, `start_ms`/`end_ms`, a markdown summary, and key terms with definitions. Rendered as a collapsible outline; every section header is a play button.

**Data** `Section(order, start_ms, end_ms, title, summary_md, terms_json)`

**Edge cases** Very short source (< 5 min) → single section, don't force structure · Rambling or unstructured audio → the model will invent structure; instruct it to prefer fewer, honest sections over many artificial ones

---

## C2. Flashcards `[T1]` **P3**

**Behavior** Generate 15–20 cards per lecture, distributed across its sections,
with front, back, source timestamp, and a 1–5 difficulty. If validation drops
malformed output below 15, run a bounded supplement pass for new, transcript-
supported cards. Finishing every card in a set opens a congratulations dialog.

**Card quality rules in the prompt**
- One fact per card, never compound
- Front must be answerable without seeing the back
- No "What did the lecturer say about X?" — test the concept, not the recording
- Cloze cards where a definition has a single key term

**User controls** Edit front/back inline · delete · flag as bad (feeds prompt tuning) · manually add a card at the current playback timestamp · suspend without deleting

**Data** `Card(section_id, front, back, ts_ms, difficulty, suspended, user_created)`

---

## C3. FSRS spaced repetition `[T2]` **P3**

**Purpose** Without scheduling, flashcards are just a list. This is what makes it a learning system.

**Behavior**
- `ts-fsrs` runs entirely client-side, so reviews work offline
- Four ratings: Again / Hard / Good / Easy
- Review queue spans all sources, not per-lecture — this is the point of a unified library
- Daily new-card limit, user-configurable, default 20
- FSRS state stored per card per user, synced when online
- Optional parameter optimization once a user has 1000+ reviews

**Data** `Review(card_id, user_id, rating, reviewed_at, fsrs_state_json)`

**Endpoints** `GET /api/reviews/due?limit=` · `POST /api/reviews/batch` (offline sync)

**Edge cases** Offline reviews sync out of order → server sorts by `reviewed_at`, replays in sequence · Same card reviewed on two devices → last-write-wins on `reviewed_at`, keep both in history · Regenerating artifacts must not orphan review history (see B5)

---

## C4. Quiz and practice questions `[T1]` **P3**

**Only one item type:** every question is an `mcq` with exactly four distinct,
non-empty options and one correct answer. Distractors come from plausible
misconceptions in the material. Cloze, short-answer, true/false, and ordering
questions are not generated, stored through the API, or shown in the client.

**Behavior** Generate 15–20 validated MCQs per lecture. Each item carries an
explanation and `ts_ms`. If validation leaves fewer than 15, run a bounded
supplement pass without duplicating existing stems. Wrong answer → show the
explanation plus a "watch this part" button. Completing the full quiz opens a
congratulations dialog. A dedicated study-sets page groups all flashcards and
quiz questions by their lecture and shows completion status.

**Modes** Practice (immediate feedback, no score) · Test (scored, feedback at end) · Weak-areas (drawn from concepts with low mastery)

**Data** `QuizItem(type="mcq", stem, options_json[4], answer, explanation, ts_ms, bloom)` · `Attempt(quiz_item_id, response, correct, answered_at)`

**Edge cases** Generation returns fewer or more than four options, duplicates,
or an answer outside the options → drop that item during validation rather than
silently changing its format.

---

## C5. Timestamp jump-back `[T2]` **P3**

**This is the product.** Not a feature — the core loop.

**Behavior** Every card, quiz item, key term, section, and search result carries `ts_ms`. Tapping any of them seeks the player to `ts_ms - 3000` (three seconds of lead-in for context) and plays. A persistent mini-player stays docked so a review session never loses context.

**Requires** HTTP Range support on media (`X-Accel-Redirect` to nginx). Without Range, the browser downloads the entire file before seeking and the feature is unusable.

**Edge cases** Retention set to `none` → hide jump-back, don't show a dead button · Audio-only retention → still works, show a waveform instead of video

---

## C6. Media player `[T1]` **P3**

**Behavior** Playback speed 0.5–2×, transcript-synced highlighting, chapter markers from sections, keyboard shortcuts (space, ←/→ 10s, ↑/↓ speed), resume from last position per source.

---

## C7. Study plan + exam countdown `[T3]` **P8**

**Behavior** User sets an exam date and selects sources in scope. The planner combines FSRS due dates, latest quiz accuracy, incorrect answers, unfinished cards, and days remaining. It produces stable assignments for every day: due spaced reviews first, active-recall flashcards second, then closed-book quiz practice focused on the weakest lecture. Assigned cards and questions open in a focused popup inside the study-plan page instead of sending the learner back to a lecture.

The plan stores completion separately for each calendar day, retains a recap of what was learned, and restores that state when a past, current, or future session is reopened. "Again" and "Hard" cards plus incorrect quiz answers are automatically assigned to the next available day. The plan includes a rolling 14-day window, next-day, three-day, and seven-day consolidation reviews, recovery days, estimated session time and breaks, lecture priority, progress, weak-question count, and projected exam-day coverage. It flags cram mode honestly when time is tight.

**Edge cases** Exam sooner than FSRS intervals allow → switch to cram mode, prioritize coverage over retention, and say so explicitly · Needs real usage data to tune; expect to rewrite the heuristic after launch

---

## C8. Concept graph — the "Syn" `[T3]` **P8**

**Purpose** Without this, UniSyn is two unrelated tools sharing a login. This is what the name promises.

**Behavior**
1. DeepSeek already returns a `concepts` array per lecture
2. Normalize: embed each concept name with sqlite-vec, cluster by cosine similarity above a threshold, merge variants ("Fourier transform" / "Fourier transforms" / "FT")
3. Link concepts to sections across all sources
4. Views: **list** (every concept, source count, mastery), **detail** (all sections across all lectures mentioning it, chronologically), **graph** (force-directed, related concepts by co-occurrence)
5. Mastery per concept, computed from quiz accuracy and card review performance on items tagged with it

**Ship order** List view first — it delivers most of the value. Graph visualization last; it is the expensive, low-value part.

**Data** `Concept(name, name_my)` · `ConceptLink(concept_id, source_id, section_id, weight)`

**Edge cases** Over-merging distinct concepts → tune the threshold conservatively and let users split · Long tail of one-off concepts → hide below a frequency floor · This is the hardest feature in the spec; budget two weeks alone

---

## C9. Mind map `[T2]` **P3**

**Purpose** A hierarchical visual view of a single lecture's structure. Distinct
from C8 — the concept graph is a *network across all sources*; the mind map is a
*tree within one source*. Different data, different value, both worth having.

**Structure**

```
Lecture title (root)
└── Section                          ← ts_ms, jump-back
    ├── Key concept                  ← ts_ms
    │   ├── Supporting detail
    │   └── Example
    └── Key concept
```

Cap at four levels. Deeper trees stop being readable and start being an outline
with extra steps.

**Generation** Extend the lecture schema — DeepSeek returns a nested `mindmap`
array alongside sections, built from the same single call, so it costs nothing
extra. Each node: `label`, `ts_ms`, `children`, optional `note`.

```json
"mindmap": {
  "label": "Fourier Analysis",
  "children": [
    {"label": "Time vs frequency domain", "ts_ms": 124000,
     "children": [{"label": "Why decompose signals", "ts_ms": 156000}]}
  ]
}
```

**Behavior**
- Radial or horizontal tree, pan and zoom, collapse/expand per branch
- Collapsed below level 2 by default; a 90-minute lecture otherwise renders as a hairball
- **Every node is a jump-back target** — click seeks the player to `ts_ms - 3000`
- **Mastery colouring**: nodes tint by performance on cards and quiz items tagged to that section — green mastered, amber shaky, grey unseen. This is what makes it a *study* tool rather than a generic mind map; the map doubles as a progress dashboard showing exactly where the weak branches are
- Focus mode: click a node to re-root the tree on it
- Search highlights matching nodes and auto-expands to reveal them

**Editing** Add, rename, move, and delete nodes. Manually created nodes flagged
`user_created` and **preserved across regeneration** (same rule as C2 cards) —
users will invest real effort here and losing it once destroys trust.

Mind maps are lecture-only. Meetings retain their overview, transcript, and
actions/decisions views.

**Data**
```
MindNode  id, source_id, parent_id, order, label, label_my,
          ts_ms, note, user_created, collapsed_default
```
Adjacency list rather than nested JSON, so nodes can be edited individually and
joined to mastery data without rewriting the whole tree.

**Endpoints**
`GET /api/sources/{id}/mindmap?lang=` → tree with mastery per node
`PATCH /api/mindnodes/{id}` · `POST /api/sources/{id}/mindnodes` · `DELETE`

Mind maps stay interactive inside the lecture workspace. Standalone mind-map
exports are intentionally not offered.

**Offline** The tree is small JSON — cache it in IndexedDB with the source.
Fully viewable offline; edits queue and sync like reviews.

**Myanmar** Node labels translate via the standard `Translation` path. Two layout
consequences: Burmese renders wider than English at the same point size, so node
boxes need dynamic width, and long labels need syllable-aware wrapping (E4)
rather than mid-word truncation.

**Edge cases**
- Unstructured or rambling audio → the model will invent hierarchy; instruct it to prefer a flat, honest tree over a fabricated deep one
- Very short source (< 5 min) → skip the map, an outline is clearer
- 200+ nodes → virtualize rendering, collapse aggressively, warn before expanding all
- User restructures heavily, then edits the transcript and regenerates → diff by label, keep user nodes, flag orphans for review rather than silently dropping them

**Done when** A user can open a 90-minute lecture, see its whole structure on one
screen, spot their weakest branch by colour, and click straight into that moment
of the video.

---

# D. Meeting module

## D1. Speaker count and diarized transcript `[T1]` **P4**

**Behavior** `speaker_count` from distinct `speaker_id` values. Present as an **estimate** in the UI, not a fact — diarization degrades badly with crosstalk and poor microphones. Transcript renders grouped by speaker with names from B4.

---

## D2. Action items `[T1]` **P4**

**Extracted fields** text · owner (speaker) · due date (parsed from natural language: "by Friday" → resolved against meeting date) · `ts_ms` · confidence 0–1 · status (open / done / dismissed)

**Behavior** Low confidence (< 0.7) items are visually flagged and grouped under "Review these" rather than mixed into the confirmed list. User confirms, edits, or dismisses. Confirmed items can be filtered to "my actions" using the `is_self` speaker flag.

**Edge cases** Owner unclear from context → `owner=null`, prompt the user to assign · Relative dates with no meeting date → leave null, don't guess · Hypothetical statements ("we could ask Sarah") must not become action items — instruct the model explicitly

---

## D3. Decisions log `[T1]` **P4**

**Purpose** Decisions have no owner and no due date, which is exactly why they get lost — and why they matter most three months later.

**Behavior** Separate list from actions. Each with `ts_ms` and jump-back. Searchable across all meetings ("when did we decide to drop feature X?").

---

## D4. Open questions `[T2]` **P4**

**Behavior** Things raised and left unresolved. Carried forward: when a new meeting is created, offer to include the previous meeting's unresolved questions as an agenda prompt.

---

## D5. Commitments `[T2]` **P4**

**Behavior** Distinct from formal action items — soft verbal promises ("I'll send that over"). Extracted with owner and soft deadline, presented as "things people said they'd do" so nothing depends on them formally but nothing is forgotten.

---

## D6. Speaking-time distribution `[T3]` **P4**

**Behavior** Horizontal bar per speaker, percentage and duration, computed from segment durations. Optional interruption count. Useful for meeting-health reflection; present neutrally, without judgement.

---

## D7. Follow-up email draft `[T3]` **P8**

**Behavior** DeepSeek generates a summary email: decisions, action items with owners and dates, open questions. Editable before use. **Never sends** — copy to clipboard or open in the user's mail client only.

---

## D8. Calendar export `[T3]` **P8**

**Behavior** Action items with due dates export as `.ics`, one VEVENT or VTODO each, with the meeting title and jump-back URL in the description.

---

# E. Bilingual layer

## E1. EN ⇄ MY toggle `[T1]` **P6**

**Behavior** Single toggle in the header, persisted per user. Switches all generated content: summaries, card fronts and backs, quiz stems and explanations, action items. Transcript stays in its source language always — it is a record, not generated content.

**Implementation** Translations live in a side table keyed by `(entity_type, entity_id, lang, field)`, never as columns. Generated lazily on first toggle, then cached permanently. Adding a third language costs nothing structurally.

**Endpoints** `POST /api/sources/{id}/translate?lang=my` · `GET` returns translated fields when `?lang=my` is set

**Edge cases** Translation in progress → show original with a spinner, never a blank · Partial failure → translate what succeeded, retry the rest

---

## E2. Technical term policy `[T2]` **P6**

**Purpose** A student studying biology in Myanmar needs "mitochondria" to stay "mitochondria" — that is what the exam says.

**Behavior** DeepSeek is instructed to preserve English technical terms and supply a Myanmar gloss alongside, never a replacement. Rendered as `mitochondria (မိုက်တိုကွန်ဒြီးယား)`. A glossary view lists every bilingual pair for a course.

---

## E3. Zawgyi handling `[T2]` **P6**

**Behavior** Google `myanmar-tools` detects Zawgyi on every text input (transcript edits, keyterms, notes) and converts to Unicode before storage. Storage is always Unicode. Optional Zawgyi output mode for users on legacy devices.

**Edge cases** Mixed Zawgyi/Unicode in one input → detect per paragraph · False detection on short strings → skip detection below ~20 characters

---

## E4. Myanmar rendering `[T2]` **P6**

**Behavior** Bundle Noto Sans Myanmar / Pyidaungsu as a self-hosted webfont — never rely on system fonts, or many users see tofu boxes. Burmese has no spaces, so implement syllable-aware line breaking (zero-width space insertion) or text wraps mid-syllable. Increase line-height for Myanmar script; stacked diacritics clip at Latin defaults.

---

## E5. Burmese search `[T2]` **P6**

**Behavior** FTS5 default tokenizer splits on whitespace and fails completely for Burmese. Use the `trigram` tokenizer for Myanmar-language content, the standard tokenizer for English, selected per source by `Source.lang`.

---

## E6. Read-aloud TTS `[T3]` **P8**

**Behavior** `eleven_multilingual_v2` generates audio for section summaries and flashcard answers, in either language. Commute study and an accessibility win.

**Cost control** ElevenLabs credits and concurrency are **shared with transcription**. Generate only on explicit user action, never pre-emptively. Cache generated audio by content hash. Consider a separate quota.

---

# F. PWA

## F1. Install and app shell `[T1]` **P5**

**Behavior** Manifest with icons, standalone display, theme color. Custom install prompt after a user's second successful source — not on first load. iOS install instructions shown separately, since iOS Safari has no `beforeinstallprompt`.

---

## F2. Offline review `[T2]` **P5**

**Purpose** Processing needs a network; studying should not. Critical for intermittent connections.

**Behavior** Workbox precaches the shell. IndexedDB stores due cards, quiz items, section summaries, and translations for sources the user has opened. Reviews and attempts queue locally and sync on reconnect via Background Sync. A clear offline indicator shows what is and isn't available.

**Not offline** Transcription, artifact generation, RAG chat, media playback for large files (unless explicitly downloaded).

**Edge cases** Storage pressure → evict least-recently-opened sources, never the review queue · Sync conflicts → server sorts by client timestamp

---

## F3. Web Push `[T2]` **P5**

**Behavior** VAPID push notifying "Your lecture is ready" with a deep link. Optional daily review reminder at a user-set time. Permission requested after the first successful processing, never on first load.

---

## F4. File Handling API `[T3]` **P5**

**Behavior** Registered handler for `.mp3` and `.m4a` so recordings open directly into UniSyn from the file manager. Chromium-only; degrade silently elsewhere.

---

# G. Search and RAG

## G1. Full-text search `[T2]` **P7**

**Behavior** FTS5 across transcript segments, section summaries, cards, action items, and decisions. Results grouped by type, each with source, timestamp, and jump-back. Snippet highlighting via FTS5 `snippet()`.

**Filters** source type · date range · speaker · language

---

## G2. Source-aware RAG chat `[T3]` **P7**

**Purpose** Surprisingly cheap once transcripts exist — mostly wiring — and users hit it constantly.

**Behavior**
1. Embed segments with sqlite-vec at generation time
2. Lecture question → use the YouTube/upload title, outline, key terms, and transcript to define the topic boundary → DeepSeek may add accurate general knowledge only inside that boundary
3. Meeting question → answer only from the recorded meeting transcript; source summaries and general knowledge are not evidence
4. Source-supported claims cite timestamps; citations are clickable and seek the player
5. The assistant opens from a persistent floating launcher so learners can ask without leaving the transcript, overview, flashcards, quiz, or meeting artifacts
6. Conversation history and draft state are isolated per source; the responsive panel becomes a bottom sheet on narrow screens

**Edge cases** A lecture question outside the source topic is declined even when the model knows the answer · a meeting question unsupported by the transcript is declined even when it matches the meeting topic · cross-source questions retrieve across sources and cite each · long conversations retain recent turns for follow-ups

---

## G3. Related lectures `[T2]` **P3**

**Behavior** Lecture generation extracts 1-3 canonical main topics that pass a coverage test: each must describe a substantial portion of the lecture, never merely an example, tool, definition, side comment, or prerequisite. Every lecture overview shows these topics and two recommendation groups. "In your project" requires a strong phrase-level match between primary topics; generic shared words and course membership cannot create a match. Selecting a result opens it in UniSync. "From YouTube" searches the official YouTube Data API using only those extracted primary topics, excludes videos already saved in the project, and opens selections on YouTube. Repeated YouTube searches are cached to protect quota.

**Edge cases** Lectures that share only a language, tool, or generic word are not related (for example, two unrelated Python lectures) · meetings never show lecture recommendations · older sources fall back to their title as one narrow topic · no related project lecture shows a useful empty state · a missing API key, exhausted quota, or transient YouTube failure never blocks the lecture page and provides a direct topic-search fallback · stale responses from a previously opened lecture are ignored.

---

# H. Exports

## H1. Detailed lecture study notes PDF `[T3]` **P8**

**Behavior** Export a print-ready guide containing the detailed summary, topic
roadmap, section notes, key terms, four-option practice MCQs, answer explanations,
and compact review prompts. English and Myanmar use larger, separately tuned
type styles with the project fonts embedded from `fonts/`.

---

## H2. Markdown / Obsidian `[T3]` **P8**

**Behavior** Lecture-only study-note Markdown with front-matter metadata, sections
as headings, timestamp links, key terms, and four-option practice questions.

---

## H3. Detailed meeting minutes PDF `[T3]` **P8**

**Behavior** Export complete meeting minutes with a detailed summary, action plan
and to-do table, decisions, commitments, open questions, speaker participation,
speaker mentions, and the chronological speaker-labelled script. Embed the
Myanmar regular and bold fonts from `fonts/`.

---

## H4. Focused export policy `[T2]` **P7**

**Behavior** Do not offer Anki, transcript TXT/SRT/VTT/Markdown, mind-map,
follow-up-draft, or calendar-action downloads. The focused PDF exports carry the
useful study or meeting detail without presenting formats that are hard to use or
easy to misinterpret.

---

# I. Account and operations

## I1. Auth `[T1]` **P1**

Email + password, JWT access and refresh tokens (reachable from the service worker, unlike cookies). Password reset by email. Optional passkey later.

---

## I2. Library and organization `[T1]` **P3**

Sources listed with thumbnail, title, duration, date, type, and processing state. **Courses** group lecture sources and carry shared keyterms. Tags, favorites, archive. Search and filter across the library.

---

## I3. Usage dashboard `[T2]` **P1**

Minutes used and remaining, storage used, sources processed, reviews completed, current streak. Shows minutes saved by caption hits and dedupe — this teaches users the cheap path.

---

## I4. Maintenance tasks `[T2]` **P1**

| Task | Schedule | Action |
|---|---|---|
| Orphan sweep | Weekly | Delete files with refcount zero |
| Temp cleanup | Hourly | Remove aborted uploads from `tmp/` |
| Stalled jobs | Every 5 min | Retry or fail jobs stuck past expected duration |
| Quota reset | Monthly | Reset `minutes_used` |
| Disk check | Every 15 min | Alert operators as disk use rises; never reject an upload based on a percentage threshold |
| Litestream | Continuous | SQLite WAL replication |
| restic | Nightly | `media/` and `audio/` backup |

---

## I5. Error surface `[T2]` **P2**

Every failure state produces a user-readable reason and a suggested next step. Never "processing failed." Retryable errors expose a retry button; permanent ones explain why and refund quota.

---

# Cut list — deliberately not building

| Item | Reason |
|---|---|
| Real-time transcription | `scribe_v2_realtime` has no diarization; wrong tool for recorded content |
| Team workspaces / sharing | Solve single-user thoroughly first |
| Native mobile apps | The PWA is the point |
| Video frame analysis | Transcripts carry the information at ~10% the cost |
| Live meeting bot | Large scope, different product |
| Browser extension | Web Share Target covers most of the need |

---

# Feature count by tier

- **T1 (MVP):** 16 features
- **T2 (Essential):** 22 features
- **T3 (Differentiator):** 13 features
- **Total: 51 defined features**

The previous footer said 59, but the document defines only 51 numbered feature
sections (A1–I5). The eight-feature difference had no names or requirements, so
it was a counting error rather than an implementation backlog.

If you build only four things beyond MVP, make them **C5 timestamp jump-back**,
**B4 speaker naming**, **B5 editable transcript**, and **C3 FSRS**. Those four are
the difference between a learning product and a demo that generates plausible text.
