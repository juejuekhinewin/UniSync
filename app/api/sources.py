from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import urlencode

from flask import Response, abort, current_app, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import IntegrityError

from app.api import api
from app.api.helpers import current_user_id, require_json
from app.api.serializers import source_card, source_detail
from app.extensions import db
from app.models import BlobRef, Course, Origin, Retention, Segment, Source, SourceKind, SourceState, SourceTag, Speaker, Tag, User
from app.services import related, storage, transcode, translate, youtube
from app.services.myanmar import normalize_text


def _source(source_id: int) -> Source:
    source = Source.query.filter_by(id=source_id, user_id=current_user_id()).one_or_none()
    if source is None:
        abort(404, description="This source was not found.")
    return source


def _queue(source: Source) -> None:
    from app.tasks.pipeline import process_source

    process_source(source.id)


@api.get("/sources")
@jwt_required()
def list_sources():
    user_id = current_user_id()
    query = Source.query.filter_by(user_id=user_id)
    if request.args.get("archived") != "1":
        query = query.filter_by(archived=False)
    kind = request.args.get("kind")
    if kind in {SourceKind.LECTURE, SourceKind.MEETING}:
        query = query.filter_by(kind=kind)
    sources = query.order_by(Source.created_at.desc()).all()
    return jsonify({"sources": [source_card(source) for source in sources]})


@api.get("/sources/<int:source_id>")
@jwt_required()
def get_source(source_id: int):
    return jsonify(source_detail(_source(source_id)))


@api.get("/sources/<int:source_id>/related")
@jwt_required()
def related_lectures(source_id: int):
    source = _source(source_id)
    if source.kind != SourceKind.LECTURE:
        abort(400, description="Related lectures are available only for lecture sources.")
    candidates = Source.query.filter_by(
        user_id=current_user_id(), kind=SourceKind.LECTURE,
        state=SourceState.READY, archived=False,
    ).all()
    project = []
    for item in related.rank_project_lectures(source, candidates):
        candidate = item["source"]
        project.append({
            "id": candidate.id,
            "title": candidate.title,
            "summary": candidate.summary_md or "",
            "duration_s": candidate.duration_s,
            "thumbnail": candidate.thumbnail_path,
            "origin": candidate.origin,
            "reason": item["reason"],
            "main_topics": item["candidate_topics"],
            "shared_topics": item["shared_topics"],
        })
    library_video_ids = {
        candidate.external_id for candidate in candidates if candidate.external_id
    }
    search_query = related.youtube_search_query(source)
    youtube_items, youtube_status = youtube.search_related_lectures(
        search_query, lang=source.lang, exclude_ids=library_video_ids, limit=4,
    )
    return jsonify({
        "project": project,
        "main_topics": related.extract_main_topics(source),
        "youtube": youtube_items,
        "youtube_status": youtube_status,
        "youtube_search_url": "https://www.youtube.com/results?" + urlencode({"search_query": search_query}),
    })


@api.get("/sources/<int:source_id>/status")
@jwt_required()
def source_status(source_id: int):
    source = _source(source_id)
    return jsonify({
        "state": source.state,
        "stage": source.state,
        "pct": source.pct,
        "eta_s": None,
        "error": source.error,
        "error_code": source.error_code,
        "retryable": source.retryable,
    })


@api.post("/sources/youtube")
@jwt_required()
@require_json
def create_youtube_source():
    data = request.get_json() or {}
    if data.get("kind", SourceKind.LECTURE) != SourceKind.LECTURE:
        abort(400, description="YouTube links are available only for lectures.")
    url = str(data.get("url") or "").strip()
    video_id = youtube.extract_video_id(url)
    if not video_id:
        abort(400, description="Paste a valid YouTube video link.")
    if youtube.is_playlist(url):
        abort(400, description="Playlist import is not available. Paste one lecture video link.")
    user_id = current_user_id()
    existing = Source.query.filter_by(
        user_id=user_id,
        external_id=video_id,
        kind=SourceKind.LECTURE,
    ).one_or_none()
    if existing:
        return jsonify({"source_id": existing.id, "state": existing.state, "deduped": True})
    source = Source(
        user_id=user_id,
        kind=SourceKind.LECTURE,
        title="Reading lecture details…",
        origin=Origin.YOUTUBE_CAPTIONS,
        external_id=video_id,
        state=SourceState.QUEUED,
        pct=2,
        keyterms_json=json.dumps(_keyterms(data.get("keyterms"))),
        retention=Retention.AUDIO,
        lang=str(data.get("lang") or "en")[:8],
    )
    db.session.add(source)
    db.session.commit()
    _queue(source)
    return jsonify({"source_id": source.id, "state": source.state}), 202


@api.post("/sources/upload")
@jwt_required()
def upload_source():
    file = request.files.get("file")
    if not file or not file.filename:
        abort(400, description="Choose an audio or video file.")

    stored = storage.store_stream(file.stream, kind="media")
    return _finish_upload(stored, file.filename, file.mimetype, request.form)


def _finish_upload(stored, filename: str, mimetype: str | None, form) -> tuple | Response:
    try:
        media = transcode.probe(stored.path)
    except transcode.MediaError as exc:
        if not stored.deduped:
            stored.path.unlink(missing_ok=True)
        abort(400, description=str(exc))
    if media.duration_s > current_app.config["MAX_DURATION_S"]:
        if not stored.deduped:
            stored.path.unlink(missing_ok=True)
        abort(413, description="This recording is longer than the 10-hour limit.")

    suffix = Path(filename).suffix.lower()
    format_names = set(str(media.format_name or "").lower().split(","))
    is_mp4 = media.has_video and (
        mimetype == "video/mp4" or suffix == ".mp4" or "mp4" in format_names
    )

    user = User.query.get_or_404(current_user_id())
    existing = Source.query.filter_by(user_id=user.id, digest=stored.digest).one_or_none()
    if existing:
        # Re-uploading an MP4 processed under the old audio-only policy restores
        # its original video without charging for transcription again.
        if is_mp4:
            needs_reference = (
                existing.retention != Retention.ORIGINAL
                or BlobRef.query.filter_by(digest=stored.digest, kind="media").one_or_none() is None
            )
            existing.mime = "video/mp4"
            existing.retention = Retention.ORIGINAL
            if needs_reference:
                storage.acquire(stored.digest, "media", stored.bytes)
            db.session.commit()
        return jsonify({"source_id": existing.id, "state": existing.state, "deduped": True})
    minutes = media.duration_s / 60
    if minutes > user.minutes_remaining:
        if not stored.deduped:
            stored.path.unlink(missing_ok=True)
        abort(402, description=f"This recording needs {minutes:.0f} minutes. You have {user.minutes_remaining:.0f} left.")

    kind = form.get("kind", SourceKind.LECTURE)
    if kind not in {SourceKind.LECTURE, SourceKind.MEETING}:
        kind = SourceKind.LECTURE
    retention = form.get("retention", user.retention_default)
    if retention not in {Retention.ORIGINAL, Retention.AUDIO, Retention.NONE}:
        retention = Retention.AUDIO
    # An uploaded MP4 remains an MP4. A compact audio copy may be made for the
    # transcription provider, but it never replaces the user's original video.
    if is_mp4:
        retention = Retention.ORIGINAL
    source = Source(
        user_id=user.id,
        kind=kind,
        title=(form.get("title") or Path(filename).stem or "Untitled")[:500],
        origin=Origin.UPLOAD,
        digest=stored.digest,
        mime="video/mp4" if is_mp4 else mimetype,
        bytes=stored.bytes,
        duration_s=media.duration_s,
        state=SourceState.QUEUED,
        pct=2,
        retention=retention,
        keyterms_json=json.dumps(_keyterms(form.get("keyterms", ""))),
        lang=(form.get("lang") or "en")[:8],
        minutes_charged=minutes,
    )
    user.minutes_used += minutes
    db.session.add(source)
    storage.acquire(stored.digest, "media", stored.bytes)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = Source.query.filter_by(user_id=user.id, digest=stored.digest).one()
        return jsonify({"source_id": existing.id, "state": existing.state, "deduped": True})
    _queue(source)
    return jsonify({"source_id": source.id, "state": source.state}), 202


def _keyterms(value) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").replace("\n", ",").split(",")
    out = []
    for item in raw:
        term = normalize_text(str(item)).strip()
        if term and term.lower() not in {x.lower() for x in out}:
            out.append(term[:120])
        if len(out) >= 100:
            break
    return out


# A small tus-compatible subset (create, HEAD offset, PATCH append). It keeps
# upload state on disk so a refresh or dropped mobile connection can resume.
@api.post("/uploads")
@jwt_required()
@require_json
def create_resumable_upload():
    data = request.get_json() or {}
    try:
        size = int(data.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0:
        abort(400, description="The file must not be empty.")
    upload_id = uuid.uuid4().hex
    directory = Path(current_app.config["TMP_DIR"]) / f"upload-{upload_id}"
    directory.mkdir(parents=True, exist_ok=False)
    metadata = {
        "user_id": current_user_id(), "size": size, "offset": 0,
        "filename": Path(str(data.get("filename") or "recording")).name[:255],
        "mimetype": str(data.get("mimetype") or "application/octet-stream")[:120],
        "kind": data.get("kind", SourceKind.LECTURE),
        "title": str(data.get("title") or "")[:500],
        "keyterms": data.get("keyterms", ""), "lang": data.get("lang", "en"),
        "retention": data.get("retention", "audio"),
    }
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (directory / "payload").touch()
    response = jsonify({"upload_id": upload_id, "offset": 0, "size": size})
    response.status_code = 201
    response.headers["Location"] = f"/api/uploads/{upload_id}"
    response.headers["Tus-Resumable"] = "1.0.0"
    return response


def _upload_state(upload_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
        abort(404, description="This upload was not found.")
    directory = Path(current_app.config["TMP_DIR"]) / f"upload-{upload_id}"
    try:
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        abort(404, description="This upload was not found or has expired.")
    if metadata.get("user_id") != current_user_id():
        abort(404, description="This upload was not found.")
    return directory, metadata


@api.route("/uploads/<upload_id>", methods=["HEAD"])
@jwt_required()
def resumable_upload_status(upload_id: str):
    _, metadata = _upload_state(upload_id)
    response = Response(status=204)
    response.headers.update({"Upload-Offset": str(metadata["offset"]),
                             "Upload-Length": str(metadata["size"]), "Tus-Resumable": "1.0.0"})
    return response


@api.patch("/uploads/<upload_id>")
@jwt_required()
def append_resumable_upload(upload_id: str):
    directory, metadata = _upload_state(upload_id)
    try:
        supplied_offset = int(request.headers.get("Upload-Offset", "-1"))
    except ValueError:
        supplied_offset = -1
    if supplied_offset != metadata["offset"]:
        abort(409, description=f"Resume this upload at byte {metadata['offset']}.")
    payload = directory / "payload"
    written = 0
    with payload.open("ab") as output:
        while chunk := request.stream.read(1024 * 1024):
            if metadata["offset"] + written + len(chunk) > metadata["size"]:
                abort(413, description="This chunk exceeds the declared upload size.")
            output.write(chunk); written += len(chunk)
    metadata["offset"] += written
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    if metadata["offset"] < metadata["size"]:
        response = Response(status=204)
        response.headers.update({"Upload-Offset": str(metadata["offset"]), "Tus-Resumable": "1.0.0"})
        return response
    stored = storage.store_file(payload, kind="media", move=True)
    try:
        result = _finish_upload(stored, metadata["filename"], metadata["mimetype"], metadata)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return result


@api.patch("/sources/<int:source_id>")
@jwt_required()
@require_json
def update_source(source_id: int):
    source = _source(source_id)
    data = request.get_json() or {}
    if "title" in data:
        source.title = str(data["title"] or "Untitled").strip()[:500]
    for field in ("favorite", "archived"):
        if field in data:
            setattr(source, field, bool(data[field]))
    if data.get("retention") in {Retention.ORIGINAL, Retention.AUDIO, Retention.NONE}:
        source.retention = (
            Retention.ORIGINAL if source.mime == "video/mp4" else data["retention"]
        )
    if "course_id" in data:
        if data["course_id"] in (None, ""):
            source.course_id = None
        else:
            course = Course.query.filter_by(id=data["course_id"], user_id=current_user_id()).one_or_none()
            if course is None:
                abort(400, description="Choose one of your courses.")
            if source.kind != SourceKind.LECTURE:
                abort(400, description="Courses can contain lecture sources only.")
            source.course_id = course.id
            shared = _keyterms(course.keyterms_json and json.loads(course.keyterms_json))
            source.keyterms_json = json.dumps(_keyterms(json.loads(source.keyterms_json or "[]") + shared), ensure_ascii=False)
    if "tags" in data:
        names = _keyterms(data["tags"])[:20]
        source.tag_links.clear()
        for name in names:
            tag = Tag.query.filter_by(user_id=current_user_id(), name=name).one_or_none()
            if tag is None:
                tag = Tag(user_id=current_user_id(), name=name[:80])
                db.session.add(tag); db.session.flush()
            source.tag_links.append(SourceTag(tag_id=tag.id))
    db.session.commit()
    return jsonify(source_card(source))


@api.delete("/sources/<int:source_id>")
@jwt_required()
def delete_source(source_id: int):
    source = _source(source_id)
    # Blob references make deletion safe even when two users uploaded the same
    # recording. The physical file is removed only after its final reference.
    storage.release(source.digest, "media")
    storage.release(source.audio_digest, "audio")
    translate.delete_source_translations(source)
    db.session.delete(source)
    db.session.commit()
    return "", 204


@api.post("/sources/<int:source_id>/retry")
@jwt_required()
def retry_source(source_id: int):
    source = _source(source_id)
    if source.state != SourceState.ERROR or not source.retryable:
        abort(409, description="This source cannot be retried.")
    source.state, source.pct, source.error, source.error_code = SourceState.QUEUED, 2, None, None
    db.session.commit()
    _queue(source)
    return jsonify({"source_id": source.id, "state": source.state}), 202


@api.get("/sources/<int:source_id>/media")
@jwt_required()
def source_media(source_id: int):
    source = _source(source_id)
    if not source.is_playable:
        abort(404, description="Playback is not available for this source.")
    digest, kind = source.playback_digest, source.playback_kind
    path = storage.path_for(digest, kind)
    if not path.exists():
        abort(404, description="The media file is missing.")
    if current_app.config["USE_X_ACCEL"]:
        response = Response(status=200, mimetype=source.playback_mime)
        response.headers["X-Accel-Redirect"] = f"{current_app.config['X_ACCEL_PREFIX']}/{kind}/{digest}"
        response.headers["Accept-Ranges"] = "bytes"
        return response
    return send_file(path, mimetype=source.playback_mime,
                     conditional=True, etag=True)


@api.get("/sources/<int:source_id>/speakers")
@jwt_required()
def speakers(source_id: int):
    return jsonify(source_detail(_source(source_id))["speakers"])


@api.patch("/sources/<int:source_id>/speakers")
@jwt_required()
@require_json
def update_speakers(source_id: int):
    source = _source(source_id)
    updates = request.get_json().get("speakers", [])
    by_id = {s.id: s for s in source.speakers}
    for raw in updates:
        speaker = by_id.get(int(raw.get("id", -1)))
        if speaker:
            speaker.name = str(raw.get("name") or "").strip()[:120] or None
            speaker.is_self = bool(raw.get("is_self"))
    source.speakers_named = all(s.name for s in source.speakers)
    db.session.commit()
    return jsonify(source_detail(source)["speakers"])


@api.patch("/segments/<int:segment_id>")
@jwt_required()
@require_json
def update_segment(segment_id: int):
    user_id = current_user_id()
    segment = (Segment.query.join(Source).filter(
        Segment.id == segment_id, Source.user_id == user_id
    ).one_or_none())
    if segment is None:
        abort(404, description="This transcript segment was not found.")
    data = request.get_json() or {}
    if "text" in data:
        text = str(data["text"] or "").strip()
        if not text:
            abort(400, description="A transcript segment cannot be empty.")
        segment.text, segment.edited = normalize_text(text), True
    if "speaker_id" in data:
        speaker = Speaker.query.filter_by(id=data["speaker_id"], source_id=segment.source_id).one_or_none()
        if not speaker:
            abort(400, description="Choose a speaker from this source.")
        segment.speaker_id = speaker.id
    db.session.commit()
    return jsonify({"id": segment.id, "text": segment.text, "edited": segment.edited})
