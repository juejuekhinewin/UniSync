# UniSyn feature coverage

The product specification defines **51** numbered features, not 59. The former
footer totals were each larger than the actual headings: T1 had 16 (not 17), T2
had 22 (not 23), and T3 had 13 (not 19).

All 51 named feature areas now have an implementation path in the application:

- **Ingest (A1–A6):** lecture-only YouTube ingest, streamed/deduplicated file
  upload, resumable chunk upload, transcode, retention, disk and minute quotas.
- **Transcription (B1–B7):** Scribe pipeline, segments, keyterms, speaker naming,
  transcript correction/merge/regeneration, persistent job stages, and PII
  highlighting or masking.
- **Learning (C1–C9):** timestamped summaries, 15+ editable cards and MCQs per
  lecture, FSRS review, adaptive daily practice/review plans with stable assignments,
  in-plan practice popups, saved daily recaps, weak-area recovery, and rolling schedules,
  completion celebrations, lecture-grouped study sets,
  jump-back/player resume, exam plans, cross-source concepts,
  editable/exportable lecture mind maps, and progress analytics.
- **Meetings (D1–D8):** diarized transcript, editable actions, decisions, carried
  questions, commitments, speaking-time distribution, and detailed PDF minutes.
- **Bilingual (E1–E6):** cached EN/Myanmar content, technical-term glossary,
  Zawgyi detection/conversion, bundled Myanmar fonts and wrapping, Myanmar-safe
  substring search, and on-demand cached ElevenLabs TTS with browser fallback.
- **PWA (F1–F4):** installable shell, IndexedDB review/quiz caching and replay,
  VAPID push, and MP3/M4A file handling.
- **Discovery (G1–G2):** library-wide typed search and a floating, source-scoped
  assistant with timestamp citations and an explicit not-covered response.
- **Related learning (G3):** coverage-tested primary-topic extraction,
  phrase-level project matches, and optional official YouTube recommendations
  with quota-conscious caching.
- **Exports (H1–H4):** detailed bilingual lecture study-notes PDF, lecture
  study-note Markdown, detailed bilingual meeting-minutes PDF, and an enforced
  focused-export policy that rejects the removed legacy formats.
- **Account/operations (I1–I5):** JWT auth plus SMTP password reset, courses/tags,
  usage and learning dashboards, scheduled cleanup/recovery/quota/disk tasks,
  and actionable retryable error messages.

Some external-service paths require their corresponding environment settings
(DeepSeek, ElevenLabs, VAPID, SMTP, and YouTube). When a service is absent, the
application either uses a safe local fallback or reports the missing operator
configuration without exposing secrets.
