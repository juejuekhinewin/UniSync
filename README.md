# UniSyn

UniSyn turns lectures into timestamped notes, flashcards, quizzes, and mind maps.
Meetings produce summaries, transcripts, actions, decisions, questions, and
commitments. It supports English and Myanmar content.

## What works now

- Account registration, login, JWT sessions, and a local demo account
- YouTube URL ingest for lectures only, with captions-first processing and audio transcription fallback
- Audio/video uploads with hashing, deduplication, and ffmpeg conversion
- Resumable chunk uploads that survive page refreshes and dropped connections
- ElevenLabs Scribe transcription and speaker segmentation
- DeepSeek artifact generation with strict local validation
- Lecture summaries, sections, transcript editing, FSRS flashcards, and four-option MCQ quizzes
- Interactive lecture mind maps powered by React Flow with automatic Dagre layout
- Learning progress by topic and lecture/video source, based on real card reviews and quiz attempts
- Exam countdown plans, cross-source concept pages, library-wide search, and transcript-grounded Q&A
- Lecture-only flashcards, quizzes, sections, and mind maps; meetings never create them
- Meeting summaries, decisions, open questions, commitments, and action status
- Detailed meeting-minutes PDF, PII review, and carried-forward open questions
- Faster DeepSeek generation with thinking disabled for structured extraction and smaller artifact sets
- Create, view, edit, and delete summaries and every generated lecture or meeting item
- Live meeting microphone recording with a level meter and playback preview
- Original MP4 preservation and in-page video playback after transcription
- Lazy English–Myanmar bilingual summaries, notes, flashcards, and quizzes with cached translations
- Zawgyi-to-Unicode input normalization, Myanmar-safe rendering, and on-demand read-aloud
- Detailed lecture study-notes PDF, study-note Markdown, and detailed meeting-minutes PDF exports
- Responsive installable PWA with offline review/quiz queues, Web Push, and file handling
- Courses, tags, usage tracking, password reset, and scheduled maintenance tasks
- Local SQLite storage with WAL safety settings

## Run it

1. Copy `.env.example` to `.env` and add the AI API keys.
2. Install the backend packages:

   ```bash
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. Build the interface:

   ```bash
   cd client
   npm install
   npm run build
   cd ..
   ```

4. Start the web app:

   ```bash
   .venv/bin/flask --app wsgi:app run
   ```

5. In a second terminal, start the processing worker:

   ```bash
   .venv/bin/huey_consumer.py worker.huey
   ```

Open `http://127.0.0.1:5000`. Select **Explore the demo** to see a ready lecture
and meeting without spending API credits.

### YouTube lecture links

The lecture capture card accepts individual YouTube video URLs. Meetings do not
accept YouTube links; upload a meeting recording or use live recording instead.

`YOUTUBE_API_KEY` is optional but recommended for reliable title, duration, and
availability checks through the official YouTube Data API. Caption discovery and
audio fallback use `yt-dlp` and a JavaScript runtime such as Node. If YouTube
blocks anonymous access, set `YTDLP_COOKIE_FILE` to a fresh Netscape-format
cookie export from a YouTube account you are authorized to use. The health route
`GET /api/health/youtube` reports configuration booleans without exposing keys,
cookies, or local paths.

## Test it

```bash
.venv/bin/python -m unittest discover -s tests -v
cd client && npm run build
```

The Flask development server is only for local work. Production should use the
nginx and gunicorn setup described in `UniSyn-Technical-Plan.md`.

The spec footer previously claimed 59 features, but only 51 numbered sections
exist. The corrected count and implementation map are in
[`docs/FEATURE-COVERAGE.md`](docs/FEATURE-COVERAGE.md).
