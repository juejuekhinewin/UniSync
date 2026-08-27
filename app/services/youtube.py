"""Best-effort YouTube lecture ingestion with official metadata first."""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from app.services.storage import new_tmp

log = logging.getLogger(__name__)

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
}
_DATA_API_URL = "https://www.googleapis.com/youtube/v3/videos"
_SEARCH_API_URL = "https://www.googleapis.com/youtube/v3/search"
_ISO_DURATION = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?"
    r"(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)
_VTT_TIME = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*"
    r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})"
)
MAX_DURATION_S = 10 * 3600
RELATED_CACHE_TTL_S = 6 * 3600
_related_cache: dict[tuple, tuple[float, list[dict]]] = {}


class YouTubeError(Exception):
    """An ingest error carrying safe UI metadata."""

    def __init__(self, message: str, code: str = "youtube_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(slots=True)
class VideoInfo:
    video_id: str
    title: str
    channel: str
    duration_s: float
    thumbnail: str | None
    is_live: bool
    subtitles: dict
    automatic_captions: dict
    captions_available: bool = False


@dataclass(slots=True)
class CaptionTrack:
    lang: str
    is_generated: bool
    cues: list[dict]


def extract_video_id(url: str) -> str | None:
    value = (url or "").strip()
    if _VIDEO_ID.fullmatch(value):
        return value
    candidate = value if "://" in value else f"https://{value}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/", 1)[0]
        return video_id if _VIDEO_ID.fullmatch(video_id) else None
    if host not in _YOUTUBE_HOSTS:
        return None
    if parsed.path.rstrip("/") == "/watch":
        video_id = (parse_qs(parsed.query).get("v") or [""])[0]
    else:
        parts = [part for part in parsed.path.split("/") if part]
        video_id = parts[1] if len(parts) >= 2 and parts[0] in {"embed", "v", "shorts", "live"} else ""
    return video_id if _VIDEO_ID.fullmatch(video_id) else None


def is_playlist(url: str) -> bool:
    value = (url or "").strip()
    if not value:
        return False
    candidate = value if "://" in value else f"https://{value}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False
    return parsed.path.rstrip("/") == "/playlist" or bool(parse_qs(parsed.query).get("list"))


def _ydl(**overrides):
    import yt_dlp

    options = _ydl_options()
    options.update(overrides)
    return yt_dlp.YoutubeDL(options)


def _ydl_options() -> dict:
    """Build extractor options without logging cookie paths or contents."""
    from app.config import Config

    runtime = (Config.YTDLP_JS_RUNTIME or "node").strip().lower()
    runtime_path = (Config.YTDLP_JS_RUNTIME_PATH or "").strip() or shutil.which(runtime)
    options = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": 30,
        "retries": 3,
        "extractor_retries": 3,
        "js_runtimes": {runtime: {"path": runtime_path}} if runtime else {},
    }
    cookie_path = Path(Config.YTDLP_COOKIE_FILE).expanduser() if Config.YTDLP_COOKIE_FILE else None
    if cookie_path and cookie_path.is_file():
        options["cookiefile"] = str(cookie_path.resolve())
    return options


def auth_status() -> dict:
    """Return booleans only; never expose credentials or filesystem paths."""
    from app.config import Config

    cookie_path = Path(Config.YTDLP_COOKIE_FILE).expanduser() if Config.YTDLP_COOKIE_FILE else None
    runtime = (Config.YTDLP_JS_RUNTIME or "node").strip().lower()
    runtime_path = (Config.YTDLP_JS_RUNTIME_PATH or "").strip() or shutil.which(runtime)
    return {
        "data_api_configured": bool((Config.YOUTUBE_API_KEY or "").strip()),
        "js_runtime": runtime,
        "js_runtime_ready": bool(runtime_path and Path(runtime_path).exists()),
        "cookies_configured": bool(cookie_path and cookie_path.is_file()),
    }


def _duration_seconds(value: str) -> float:
    match = _ISO_DURATION.fullmatch(value or "")
    if not match:
        return 0.0
    parts = {name: float(raw or 0) for name, raw in match.groupdict().items()}
    return (
        parts["days"] * 86400
        + parts["hours"] * 3600
        + parts["minutes"] * 60
        + parts["seconds"]
    )


def fetch_data_api_info(url: str) -> VideoInfo | None:
    """Fetch canonical metadata, or return ``None`` for a usable fallback."""
    from app.config import Config

    video_id = extract_video_id(url)
    if not video_id:
        raise YouTubeError("That does not look like a YouTube link.", "bad_url")
    api_key = (Config.YOUTUBE_API_KEY or "").strip()
    if not api_key:
        return None
    try:
        response = httpx.get(
            _DATA_API_URL,
            params={
                "part": "snippet,contentDetails,status",
                "id": video_id,
                "key": api_key,
            },
            timeout=20,
        )
    except httpx.HTTPError:
        # The exception URL contains the API key, so never log the exception.
        log.warning("YouTube Data API request failed for video %s", video_id)
        return None
    if response.status_code >= 400:
        log.warning(
            "YouTube Data API returned HTTP %s for video %s; using fallback",
            response.status_code, video_id,
        )
        return None
    try:
        payload = response.json()
    except (TypeError, ValueError):
        log.warning("YouTube Data API returned invalid JSON for video %s", video_id)
        return None
    items = payload.get("items") or []
    if not items:
        raise YouTubeError(
            "This video is private, removed, or unavailable through YouTube.",
            "unavailable", False,
        )

    item = items[0]
    snippet = item.get("snippet") or {}
    details = item.get("contentDetails") or {}
    status = item.get("status") or {}
    if snippet.get("liveBroadcastContent") in {"live", "upcoming"}:
        raise YouTubeError(
            "This livestream or premiere has not finished. Try again when the recording is available.",
            "is_live", False,
        )
    if status.get("uploadStatus") not in {None, "processed"}:
        raise YouTubeError(
            "This video is still processing or unavailable.", "unavailable", True,
        )
    duration = _duration_seconds(str(details.get("duration") or ""))
    _check_duration(duration)
    thumbnails = snippet.get("thumbnails") or {}
    thumbnail = next((
        (thumbnails.get(size) or {}).get("url")
        for size in ("maxres", "standard", "high", "medium", "default")
        if (thumbnails.get(size) or {}).get("url")
    ), None)
    return VideoInfo(
        video_id=video_id,
        title=(snippet.get("title") or "Untitled")[:500],
        channel=(snippet.get("channelTitle") or "")[:200],
        duration_s=duration,
        thumbnail=thumbnail,
        is_live=False,
        subtitles={},
        automatic_captions={},
        captions_available=str(details.get("caption")).lower() == "true",
    )


def search_related_lectures(query: str, *, lang: str | None = None,
                            exclude_ids: set[str] | None = None,
                            limit: int = 4) -> tuple[list[dict], str]:
    """Return relevant embeddable YouTube videos using the official Data API.

    The API no longer documents the old ``relatedToVideoId`` filter, so this
    uses a topic query derived from the lecture structure. Results are cached
    briefly in-process to avoid spending search quota on repeated page views.
    """
    from app.config import Config

    api_key = (Config.YOUTUBE_API_KEY or "").strip()
    if not api_key:
        return [], "not_configured"
    clean_query = re.sub(r"\s+", " ", str(query or "")).strip()[:240]
    if not clean_query:
        return [], "unavailable"
    excluded = frozenset(exclude_ids or set())
    language = (lang or "").split("-")[0].lower()
    if not re.fullmatch(r"[a-z]{2,3}", language):
        language = ""
    cache_key = (clean_query.casefold(), language, excluded, int(limit))
    cached = _related_cache.get(cache_key)
    now = time.monotonic()
    if cached and cached[0] > now:
        return [dict(item) for item in cached[1]], "ready"
    params = {
        "part": "snippet",
        "q": clean_query,
        "type": "video",
        "maxResults": min(12, max(1, int(limit)) + len(excluded) + 2),
        "order": "relevance",
        "safeSearch": "moderate",
        "videoEmbeddable": "true",
        "key": api_key,
    }
    if language:
        params["relevanceLanguage"] = language
    try:
        response = httpx.get(_SEARCH_API_URL, params=params, timeout=20)
    except httpx.HTTPError:
        log.warning("YouTube related-lecture search request failed")
        return [], "unavailable"
    if response.status_code >= 400:
        log.warning("YouTube related-lecture search returned HTTP %s", response.status_code)
        return [], "unavailable"
    try:
        payload = response.json()
    except (TypeError, ValueError):
        return [], "unavailable"
    results = []
    for item in payload.get("items") or []:
        video_id = str((item.get("id") or {}).get("videoId") or "")
        if not _VIDEO_ID.fullmatch(video_id) or video_id in excluded:
            continue
        snippet = item.get("snippet") or {}
        thumbnails = snippet.get("thumbnails") or {}
        thumbnail = next((
            (thumbnails.get(size) or {}).get("url")
            for size in ("high", "medium", "default")
            if (thumbnails.get(size) or {}).get("url")
        ), None)
        results.append({
            "video_id": video_id,
            "title": unescape(str(snippet.get("title") or "Untitled"))[:500],
            "channel": unescape(str(snippet.get("channelTitle") or ""))[:200],
            "description": unescape(str(snippet.get("description") or ""))[:600],
            "thumbnail": thumbnail,
            "published_at": snippet.get("publishedAt"),
            "url": f"https://www.youtube.com/watch?v={video_id}",
        })
        if len(results) >= limit:
            break
    if len(_related_cache) >= 64:
        expired = [key for key, value in _related_cache.items() if value[0] <= now]
        for key in expired or list(_related_cache)[:16]:
            _related_cache.pop(key, None)
    _related_cache[cache_key] = (now + RELATED_CACHE_TTL_S, results)
    return [dict(item) for item in results], "ready"


def _check_duration(duration: float) -> None:
    if duration > MAX_DURATION_S:
        raise YouTubeError(
            f"This video is {duration / 3600:.1f} hours long. The limit is 10 hours.",
            "too_long", False,
        )


def fetch_info(url: str) -> VideoInfo:
    """Use official metadata first and yt-dlp only for extractable tracks."""
    import yt_dlp

    video_id = extract_video_id(url)
    if not video_id:
        raise YouTubeError("That does not look like a YouTube link.", "bad_url")
    official = fetch_data_api_info(video_id)
    try:
        with _ydl() as ydl:
            raw = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    except yt_dlp.utils.DownloadError as exc:
        if official:
            log.info("Caption discovery unavailable for video %s; using official metadata", video_id)
            return official
        raise YouTubeError(*_explain(str(exc))) from exc
    except Exception as exc:  # noqa: BLE001 - extractor raises several implementation exceptions
        if official:
            log.info("Caption discovery failed for video %s; using official metadata", video_id)
            return official
        log.exception("YouTube metadata extraction failed for video %s", video_id)
        raise YouTubeError(
            "YouTube processing is temporarily unavailable. Upload the recording instead.",
            "extractor_unavailable", True,
        ) from exc
    if not raw:
        raise YouTubeError("This video could not be read.", "no_info", True)

    live = bool(raw.get("is_live") or raw.get("live_status") in {"is_live", "is_upcoming"})
    if live:
        raise YouTubeError(
            "This livestream or premiere has not finished. Try again when the recording is available.",
            "is_live", False,
        )
    duration = float(raw.get("duration") or 0)
    _check_duration(duration)
    extracted = VideoInfo(
        video_id=video_id,
        title=(raw.get("title") or "Untitled")[:500],
        channel=(raw.get("uploader") or raw.get("channel") or "")[:200],
        duration_s=duration,
        thumbnail=raw.get("thumbnail"),
        is_live=False,
        subtitles=raw.get("subtitles") or {},
        automatic_captions=raw.get("automatic_captions") or {},
        captions_available=bool(raw.get("subtitles") or raw.get("automatic_captions")),
    )
    if not official:
        return extracted
    official.subtitles = extracted.subtitles
    official.automatic_captions = extracted.automatic_captions
    official.captions_available = official.captions_available or extracted.captions_available
    return official


def _explain(message: str) -> tuple[str, str, bool]:
    """Map extractor output to stable, actionable UI errors."""
    value = message.lower()
    if "private" in value:
        return "This video is private and cannot be processed.", "private", False
    if "members-only" in value or "join this channel" in value:
        return "This video is available only to channel members.", "members_only", False
    if "age" in value and ("confirm" in value or "restricted" in value or "sign in" in value):
        return (
            "This video requires an age-verified YouTube session. Configure fresh cookies or upload the recording.",
            "age_gated", True,
        )
    if "not available in your country" in value or "geo" in value or "region" in value:
        return "This video is not available in the server's region.", "region_blocked", False
    if "removed" in value or "does not exist" in value or "terminated" in value:
        return "This video has been removed or does not exist.", "unavailable", False
    if "sign in" in value or "bot" in value or "captcha" in value:
        if auth_status()["cookies_configured"]:
            return (
                "YouTube rejected the configured session. Export fresh cookies and try again.",
                "youtube_cookies_expired", True,
            )
        return (
            "YouTube blocked anonymous access. Configure a cookie file or upload the recording.",
            "blocked_by_youtube", True,
        )
    if "unavailable" in value:
        return "This video is unavailable.", "unavailable", False
    return (
        "YouTube processing is temporarily unavailable. Upload the recording instead.",
        "extractor_unavailable", True,
    )


def pick_caption_track(info: VideoInfo, prefer_lang: str = "en") -> tuple[str, dict, bool] | None:
    def match(tracks: dict, language: str) -> tuple[str, dict] | None:
        if language in tracks:
            return language, tracks[language]
        return next((
            (key, value) for key, value in tracks.items()
            if key.split("-")[0] == language
        ), None)

    for tracks, generated in ((info.subtitles, False), (info.automatic_captions, True)):
        if not tracks:
            continue
        for language in (prefer_lang, "en"):
            hit = match(tracks, language)
            if hit:
                return hit[0], hit[1], generated
        first = next(iter(tracks.items()), None)
        if first:
            return first[0], first[1], generated
    return None


def fetch_captions(info: VideoInfo, prefer_lang: str = "en") -> CaptionTrack | None:
    picked = pick_caption_track(info, prefer_lang)
    if not picked:
        return None
    language, formats, generated = picked
    for candidate in ("json3", "vtt"):
        hits = [
            item for item in formats
            if item.get("ext") == candidate and item.get("url")
        ]
        for hit in hits:
            try:
                response = httpx.get(hit["url"], timeout=60, follow_redirects=True)
                response.raise_for_status()
            except httpx.HTTPError:
                log.warning(
                    "A %s caption download failed for video %s; trying another format",
                    candidate, info.video_id,
                )
                continue
            cues = _parse_json3(response.text) if candidate == "json3" else _parse_vtt(response.text)
            if cues:
                return CaptionTrack(language, generated, cues)
    return None


def _parse_json3(body: str) -> list[dict]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return []
    cues = []
    for event in data.get("events") or []:
        text = "".join(segment.get("utf8", "") for segment in event.get("segs") or []).strip()
        if not text or text == "\n":
            continue
        start = int(event.get("tStartMs") or 0)
        duration = int(event.get("dDurationMs") or 0)
        cues.append({"start_ms": start, "end_ms": start + duration, "text": text})
    return cues


def _parse_vtt(body: str) -> list[dict]:
    cues: list[dict] = []
    current: dict | None = None
    for line in body.splitlines():
        match = _VTT_TIME.search(line)
        if match:
            if current and current["text"]:
                cues.append(current)
            h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(value) for value in match.groups())
            current = {
                "start_ms": ((h1 * 60 + m1) * 60 + s1) * 1000 + ms1,
                "end_ms": ((h2 * 60 + m2) * 60 + s2) * 1000 + ms2,
                "text": "",
            }
        elif current is not None:
            text = re.sub(r"<[^>]+>", "", line).strip()
            if text and not text.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
                current["text"] = f"{current['text']} {text}".strip()
    if current and current["text"]:
        cues.append(current)
    deduped: list[dict] = []
    for cue in cues:
        if deduped and (
            cue["text"] == deduped[-1]["text"]
            or cue["text"].startswith(deduped[-1]["text"])
        ):
            deduped[-1] = cue
        else:
            deduped.append(cue)
    return deduped


def download_audio(url: str, video_id: str) -> Path:
    """Download only the best audio stream for ASR fallback."""
    import yt_dlp

    output_stem = new_tmp("")
    try:
        with _ydl(
            skip_download=False,
            format="bestaudio/best",
            outtmpl=f"{output_stem}.%(ext)s",
            postprocessors=[],
        ) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
    except yt_dlp.utils.DownloadError as exc:
        raise YouTubeError(*_explain(str(exc))) from exc
    except Exception as exc:  # noqa: BLE001
        raise YouTubeError(
            "This video's audio could not be downloaded. Upload the recording instead.",
            "download_failed", True,
        ) from exc
    produced = sorted(output_stem.parent.glob(f"{output_stem.name}.*"))
    if not produced:
        extension = (info or {}).get("ext")
        candidate = Path(f"{output_stem}.{extension}") if extension else None
        if candidate and candidate.exists():
            produced = [candidate]
    if not produced:
        raise YouTubeError("The download produced no audio file.", "download_empty", True)
    return produced[0]
