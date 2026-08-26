"""Word array -> segments (feature spec B2).

Scribe returns a flat list of words; every consumer downstream — the transcript
view, FTS5, embeddings, jump-back targets — wants speaker-grouped chunks that
are short enough to be a useful seek destination but long enough to carry
meaning.

Split on any of: speaker change, a pause longer than 0.8s, or 30s of elapsed
segment. Those three together produce natural conversational turns.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# Boundary rules
PAUSE_SPLIT_MS = 800
MAX_SEGMENT_MS = 30_000

# Burmese has no inter-word spaces, so Scribe's `spacing` tokens must not be
# concatenated into the text or every word gains a space that does not belong.
NO_SPACE_LANGS = {"mya", "my", "bur", "tha", "th", "lo", "km", "zh", "ja"}

MYANMAR_RANGE = re.compile(r"[က-႟ꩠ-ꩿꧠ-꧿]")


@dataclass(slots=True)
class SegmentDraft:
    start_ms: int
    end_ms: int
    speaker_label: str
    text: str
    confidence: float | None = None


@dataclass(slots=True)
class AudioEvent:
    ts_ms: int
    label: str


@dataclass(slots=True)
class SpeakerStat:
    label: str
    talk_ms: int = 0
    sample_start_ms: int = 0
    sample_end_ms: int = 0
    _best_run_ms: int = field(default=0, repr=False)


@dataclass(slots=True)
class Transcription:
    segments: list[SegmentDraft]
    speakers: list[SpeakerStat]
    audio_events: list[AudioEvent]
    duration_ms: int


def _ms(value) -> int:
    """Scribe reports seconds as floats; the whole product is keyed on ms."""
    try:
        return int(round(float(value) * 1000))
    except (TypeError, ValueError):
        return 0


def _prob(logprob) -> float | None:
    """logprob -> probability. Scribe gives no segment-level confidence."""
    try:
        return math.exp(float(logprob))
    except (TypeError, ValueError, OverflowError):
        return None


def is_burmese(text: str, threshold: float = 0.2) -> bool:
    if not text:
        return False
    hits = len(MYANMAR_RANGE.findall(text))
    return hits / max(1, len(text)) >= threshold


def words_to_segments(words: list[dict], lang: str | None = None,
                      duration_s: float = 0.0) -> Transcription:
    lang_key = (lang or "").lower()[:3]
    keep_spacing = lang_key not in NO_SPACE_LANGS

    segments: list[SegmentDraft] = []
    events: list[AudioEvent] = []
    stats: dict[str, SpeakerStat] = {}

    cur_words: list[str] = []
    cur_probs: list[float] = []
    cur_speaker: str | None = None
    cur_start = 0
    cur_end = 0
    prev_end: int | None = None
    pending_space = False   # a spacing token was seen since the last word

    def flush() -> None:
        nonlocal cur_words, cur_probs, cur_speaker, cur_start, cur_end
        text = "".join(cur_words).strip()
        if text and cur_speaker is not None:
            conf = sum(cur_probs) / len(cur_probs) if cur_probs else None
            segments.append(SegmentDraft(cur_start, max(cur_end, cur_start),
                                         cur_speaker, text, conf))
            st = stats.setdefault(cur_speaker, SpeakerStat(cur_speaker))
            run = max(0, cur_end - cur_start)
            st.talk_ms += run
            # The naming UI plays the speaker's longest uninterrupted turn —
            # the most representative 5 seconds we can offer without analysis.
            if run > st._best_run_ms:
                st._best_run_ms = run
                st.sample_start_ms = cur_start
                st.sample_end_ms = cur_end
        cur_words, cur_probs = [], []
        cur_speaker = None

    for w in words or []:
        wtype = w.get("type", "word")
        start, end = _ms(w.get("start")), _ms(w.get("end"))

        # Laughter and applause are meeting signal but lecture noise: recorded,
        # never mixed into the transcript text.
        if wtype == "audio_event":
            events.append(AudioEvent(start, str(w.get("text") or "").strip("[] ")))
            continue

        if wtype == "spacing":
            pending_space = True
            continue

        speaker = w.get("speaker_id") or "speaker_0"
        gap = (start - prev_end) if prev_end is not None else 0
        too_long = cur_words and (end - cur_start) > MAX_SEGMENT_MS
        speaker_changed = cur_speaker is not None and speaker != cur_speaker

        if cur_words and (speaker_changed or gap > PAUSE_SPLIT_MS or too_long):
            flush()

        if not cur_words:
            cur_start = start
            cur_speaker = speaker
        elif keep_spacing:
            # Insert a separator when Scribe emitted a spacing token, and also
            # when it did not but the language needs one — never rely on the
            # provider to supply whitespace we can infer.
            last = cur_words[-1]
            if pending_space or not (last.endswith(" ") or last.endswith("\n")):
                cur_words.append(" ")

        pending_space = False
        cur_words.append(str(w.get("text") or ""))
        p = _prob(w.get("logprob"))
        if p is not None:
            cur_probs.append(p)
        cur_end = end
        prev_end = end

    flush()

    duration_ms = _ms(duration_s) or (segments[-1].end_ms if segments else 0)
    speakers = sorted(stats.values(), key=lambda s: -s.talk_ms)
    return Transcription(segments, speakers, events, duration_ms)


def captions_to_segments(cues: list[dict]) -> Transcription:
    """Convert timed lecture caption cues to the shared transcript shape."""
    segments = [
        SegmentDraft(
            int(cue["start_ms"]), int(cue["end_ms"]), "speaker_0",
            str(cue.get("text", "")).strip(), None,
        )
        for cue in cues if str(cue.get("text", "")).strip()
    ]
    total = segments[-1].end_ms if segments else 0
    speakers = [SpeakerStat(
        "speaker_0", talk_ms=total, sample_start_ms=0, sample_end_ms=min(5000, total),
    )]
    return Transcription(segments, speakers, [], total)
