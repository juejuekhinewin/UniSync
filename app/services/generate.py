"""Transcript -> validated artifacts. One LLM call per source.

The 1M context window means a 3-hour lecture (~40K tokens) fits in a single
call, so there is no map-reduce chunking here and no cross-chunk stitching bugs
to go with it.
"""
from __future__ import annotations

import json
import logging

from app.config import Config
from app.services import prompts, schemas
from app.services.deepseek import LLMError, LLMResult, complete_json

log = logging.getLogger(__name__)

# ~4 chars per token; leave generous room for reasoning + output inside 1M.
MAX_TRANSCRIPT_CHARS = 1_600_000
MIN_LECTURE_CARDS = 15
MIN_LECTURE_QUIZ = 15
MAX_SUPPLEMENT_ATTEMPTS = 2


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
    artifacts = schemas.validate_lecture(result.data, duration_ms)
    supplement_raw = []
    for _ in range(MAX_SUPPLEMENT_ATTEMPTS):
        missing_cards = max(0, MIN_LECTURE_CARDS - len(artifacts.cards))
        missing_quiz = max(0, MIN_LECTURE_QUIZ - len(artifacts.quiz))
        if not missing_cards and not missing_quiz:
            break
        existing = {
            "flashcard_fronts": [item.front for item in artifacts.cards],
            "quiz_stems": [item.stem for item in artifacts.quiz],
        }
        try:
            extra = complete_json(
                prompts.LECTURE_SUPPLEMENT_SYSTEM,
                (
                    f"Source type: lecture.\nTitle: {title}\n"
                    f"Add at least {missing_cards} flashcards and {missing_quiz} quiz questions.\n"
                    f"EXISTING ITEMS (do not duplicate):\n{json.dumps(existing, ensure_ascii=False)}\n\n"
                    f"TRANSCRIPT (each line prefixed with milliseconds):\n{transcript}"
                ),
                model=model,
                max_tokens=Config.DEEPSEEK_GENERATION_MAX_TOKENS,
                thinking=False,
            )
        except LLMError:
            log.warning("lecture supplement generation failed", exc_info=True)
            break
        supplement = schemas.validate_lecture(extra.data, duration_ms)
        _merge_supplement(artifacts, supplement)
        supplement_raw.append(extra.raw)
        result.prompt_tokens += extra.prompt_tokens
        result.completion_tokens += extra.completion_tokens
        result.reasoning_tokens += extra.reasoning_tokens
        result.cached_tokens += extra.cached_tokens
    if supplement_raw:
        result.raw = json.dumps({"initial": result.raw, "supplements": supplement_raw},
                                ensure_ascii=False)
    if len(artifacts.cards) < MIN_LECTURE_CARDS or len(artifacts.quiz) < MIN_LECTURE_QUIZ:
        log.warning(
            "lecture generation ended below target: %s cards, %s quiz questions",
            len(artifacts.cards), len(artifacts.quiz),
        )
    return artifacts, result


def _merge_supplement(target: schemas.LectureArtifacts,
                      supplement: schemas.LectureArtifacts) -> None:
    card_fronts = {item.front.casefold() for item in target.cards}
    for item in supplement.cards:
        if len(target.cards) >= schemas.MAX_FLASHCARDS:
            break
        if item.front.casefold() not in card_fronts:
            target.cards.append(item)
            card_fronts.add(item.front.casefold())
    quiz_stems = {item.stem.casefold() for item in target.quiz}
    for item in supplement.quiz:
        if len(target.quiz) >= schemas.MAX_QUIZ_ITEMS:
            break
        if item.stem.casefold() not in quiz_stems:
            target.quiz.append(item)
            quiz_stems.add(item.stem.casefold())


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
