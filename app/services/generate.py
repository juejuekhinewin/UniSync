"""Transcript -> validated artifacts. One LLM call per source.

The 1M context window means a 3-hour lecture (~40K tokens) fits in a single
call, so there is no map-reduce chunking here and no cross-chunk stitching bugs
to go with it.
"""
from __future__ import annotations

import logging

from app.config import Config
from app.services import prompts, schemas
from app.services.deepseek import LLMError, LLMResult, complete_json

log = logging.getLogger(__name__)

# ~4 chars per token; leave generous room for reasoning + output inside 1M.
MAX_TRANSCRIPT_CHARS = 1_600_000


def format_transcript(segments, multi_speaker: bool = False,
                      speaker_names: dict[str, str] | None = None) -> str:
    """Render segments as the model's input.

    Every line is prefixed with its millisecond offset — this is what lets the
    model attach an honest ts_ms to each artifact instead of guessing one.
    """
    names = speaker_names or {}
    lines: list[str] = []
    for seg in segments:
        start = getattr(seg, "start_ms", 0) or 0
        text = (getattr(seg, "text", "") or "").strip()
        if not text:
            continue
        if multi_speaker:
            label = getattr(seg, "speaker_label", None)
            if label is None:
                sp = getattr(seg, "speaker", None)
                label = getattr(sp, "label", None) or "speaker_0"
            lines.append(f"[{start}] {names.get(label, label)}: {text}")
        else:
            # Single-speaker lectures: dropping the label saves real tokens
            # across a 90-minute transcript and adds nothing.
            lines.append(f"[{start}] {text}")

    body = "\n".join(lines)
    if len(body) > MAX_TRANSCRIPT_CHARS:
        head = body[: MAX_TRANSCRIPT_CHARS // 2]
        tail = body[-MAX_TRANSCRIPT_CHARS // 2:]
        body = f"{head}\n\n[... middle of transcript omitted for length ...]\n\n{tail}"
        log.warning("transcript truncated to fit context window")
    return body


def _user_message(title: str, kind_line: str, transcript: str) -> str:
    return f"{kind_line}\nTitle: {title}\n\nTRANSCRIPT (each line prefixed with milliseconds):\n{transcript}"


def generate_lecture(segments, title: str, duration_ms: int,
                     multi_speaker: bool = False,
                     model: str | None = None) -> tuple[schemas.LectureArtifacts, LLMResult]:
    transcript = format_transcript(segments, multi_speaker)
    if not transcript.strip():
        raise LLMError("The transcript is empty, so there is nothing to summarise.",
                       "no_speech", retryable=False)
    result = complete_json(
        prompts.LECTURE_SYSTEM,
        _user_message(title, "Source type: lecture.", transcript),
        model=model,
        max_tokens=Config.DEEPSEEK_GENERATION_MAX_TOKENS,
        thinking=False,
    )
    return schemas.validate_lecture(result.data, duration_ms), result


def generate_meeting(segments, title: str, duration_ms: int,
                     speaker_labels: set[str] | None = None,
                     speaker_names: dict[str, str] | None = None,
                     model: str | None = None) -> tuple[schemas.MeetingArtifacts, LLMResult]:
    transcript = format_transcript(segments, multi_speaker=True, speaker_names=speaker_names)
    if not transcript.strip():
        raise LLMError("The transcript is empty, so there is nothing to summarise.",
                       "no_speech", retryable=False)
    result = complete_json(
        prompts.MEETING_SYSTEM,
        _user_message(title, "Source type: meeting.", transcript),
        model=model,
        max_tokens=Config.DEEPSEEK_GENERATION_MAX_TOKENS,
        thinking=False,
    )
    return schemas.validate_meeting(result.data, duration_ms, speaker_labels), result


def escalate_model() -> str:
    """v4-pro is used only on validation failure or an explicit thumbs-down —
    never by default."""
    return Config.DEEPSEEK_MODEL_PRO
