from __future__ import annotations

import json
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import (
    ActionItem, BlobRef, Card, Commitment, Concept, ConceptLink, Decision, MindNode, OpenQuestion, QuizItem,
    Origin, Retention, Section, Segment, Source, SourceKind, SourceState, Speaker,
    Translation,
)
from app.services import generate
from app.services.deepseek import LLMResult


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)

        class LocalTestConfig(Config):
            TESTING = True
            AUTO_CREATE_DB = False
            ENABLE_DEMO = True
            HUEY_IMMEDIATE = True
            DATA_DIR = root
            DB_DIR = root / "db"
            MEDIA_DIR = root / "media"
            AUDIO_DIR = root / "audio"
            TMP_DIR = root / "tmp"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{DB_DIR / 'app.db'}"

        self.app = create_app(LocalTestConfig)
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()
        self.temp.cleanup()

    def demo_headers(self):
        response = self.client.post("/api/auth/demo")
        self.assertEqual(response.status_code, 200)
        return {"Authorization": f"Bearer {response.json['access_token']}"}

    def test_health_and_demo_library(self):
        self.assertEqual(self.client.get("/api/health").json["status"], "ok")
        headers = self.demo_headers()
        library = self.client.get("/api/sources", headers=headers)
        self.assertEqual(library.status_code, 200)
        self.assertEqual(len(library.json["sources"]), 2)
        lecture = next(x for x in library.json["sources"] if x["kind"] == "lecture")
        detail = self.client.get(f"/api/sources/{lecture['id']}", headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertGreaterEqual(len(detail.json["cards"]), 15)
        self.assertGreaterEqual(len(detail.json["quiz"]), 15)
        self.assertGreater(len(detail.json["segments"]), 0)
        self.assertGreater(len(detail.json["mindnodes"]), 0)
        self.assertTrue(all(
            item["type"] == "mcq" and len(item["options"]) == 4
            and item["answer"] in item["options"]
            for item in detail.json["quiz"]
        ))
        meeting = next(x for x in library.json["sources"] if x["kind"] == "meeting")
        meeting_detail = self.client.get(f"/api/sources/{meeting['id']}", headers=headers)
        self.assertEqual(meeting_detail.status_code, 200)
        for lecture_only in (
            "sections", "section_count", "cards", "card_count", "quiz", "mindnodes",
            "youtube_video_id",
        ):
            self.assertNotIn(lecture_only, meeting_detail.json)

    def test_concept_progress_does_not_inherit_whole_lecture_mastery(self):
        headers = self.demo_headers()
        lecture = Source.query.filter_by(kind=SourceKind.LECTURE).first()
        concept = Concept(
            user_id=lecture.user_id,
            name="Astronomy nebulae",
            slug="astronomy-nebulae",
        )
        db.session.add(concept)
        db.session.flush()
        db.session.add(ConceptLink(
            concept_id=concept.id,
            source_id=lecture.id,
            section_id=None,
            weight=1.0,
        ))
        db.session.commit()

        response = self.client.get("/api/learning/progress", headers=headers)
        self.assertEqual(response.status_code, 200, response.json)
        topic = next(row for row in response.json["topics"] if row["id"] == concept.id)
        source = next(row for row in response.json["sources"] if row["id"] == lecture.id)
        self.assertGreater(source["unit_total"], 0)
        self.assertEqual(topic["unit_total"], 0)
        self.assertEqual(topic["unit_completed"], 0)
        self.assertEqual(topic["mastery_pct"], 0)

    def test_register_login_and_private_route(self):
        payload = {"name": "Test", "email": "test@example.com", "password": "password123"}
        created = self.client.post("/api/auth/register", json=payload)
        self.assertEqual(created.status_code, 201)
        logged_in = self.client.post("/api/auth/login", json={
            "email": payload["email"], "password": payload["password"],
        })
        self.assertEqual(logged_in.status_code, 200)
        self.assertEqual(self.client.get("/api/sources").status_code, 401)

    def test_review_sync_is_idempotent(self):
        headers = self.demo_headers()
        due = self.client.get("/api/reviews/due?limit=1", headers=headers).json["cards"]
        payload = {"reviews": [{
            "card_id": due[0]["id"], "rating": 3,
            "client_id": "same-offline-review", "reviewed_at": "2026-08-25T10:00:00Z",
            "card": {"reps": 1, "lapses": 0, "state": 1},
        }]}
        first = self.client.post("/api/reviews/batch", headers=headers, json=payload)
        second = self.client.post("/api/reviews/batch", headers=headers, json=payload)
        self.assertEqual(first.json["accepted"], 1)
        self.assertEqual(second.json["accepted"], 0)

    def test_upload_without_file_reports_validation_error(self):
        headers = self.demo_headers()
        response = self.client.post("/api/sources/upload", headers=headers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json["message"], "Choose an audio or video file.")

    def test_resumable_upload_has_no_file_size_or_disk_percentage_limit(self):
        headers = self.demo_headers()
        previous_limit = 5 * 1024**3
        with patch("app.api.sources.storage.disk_usage_pct") as disk_usage:
            response = self.client.post(
                "/api/uploads",
                headers=headers,
                json={"filename": "large-recording.mp4", "size": previous_limit + 1},
            )

        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["size"], previous_limit + 1)
        disk_usage.assert_not_called()

    def test_resumable_upload_rejects_empty_files(self):
        headers = self.demo_headers()
        response = self.client.post(
            "/api/uploads", headers=headers, json={"filename": "empty.mp4", "size": 0},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json["message"], "The file must not be empty.")

    def test_youtube_link_creates_only_a_lecture(self):
        headers = self.demo_headers()
        with patch("app.api.sources._queue") as queue:
            response = self.client.post(
                "/api/sources/youtube",
                headers=headers,
                json={
                    "url": "https://youtu.be/dQw4w9WgXcQ",
                    "kind": "lecture",
                    "keyterms": "sampling, Nyquist",
                },
            )
        self.assertEqual(response.status_code, 202, response.json)
        source = db.session.get(Source, response.json["source_id"])
        self.assertEqual(source.kind, SourceKind.LECTURE)
        self.assertEqual(source.origin, Origin.YOUTUBE_CAPTIONS)
        self.assertEqual(source.external_id, "dQw4w9WgXcQ")
        self.assertEqual(source.state, SourceState.QUEUED)
        self.assertEqual(json.loads(source.keyterms_json), ["sampling", "Nyquist"])
        queue.assert_called_once_with(source)
        detail = self.client.get(f"/api/sources/{source.id}", headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json["youtube_video_id"], "dQw4w9WgXcQ")

    def test_youtube_link_is_rejected_for_meetings(self):
        headers = self.demo_headers()
        before = Source.query.count()
        with patch("app.api.sources._queue") as queue:
            response = self.client.post(
                "/api/sources/youtube",
                headers=headers,
                json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "kind": "meeting"},
            )
        self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(response.json["message"], "YouTube links are available only for lectures.")
        self.assertEqual(Source.query.count(), before)
        queue.assert_not_called()

    def test_youtube_link_validation_and_health(self):
        headers = self.demo_headers()
        invalid = self.client.post(
            "/api/sources/youtube", headers=headers, json={"url": "https://example.com/video"},
        )
        playlist = self.client.post(
            "/api/sources/youtube",
            headers=headers,
            json={"url": "https://youtube.com/watch?v=dQw4w9WgXcQ&list=PL123"},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(playlist.status_code, 400)
        health = self.client.get("/api/health/youtube")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(
            set(health.json),
            {"data_api_configured", "js_runtime", "js_runtime_ready", "cookies_configured"},
        )

    def test_related_lectures_include_project_and_youtube_results(self):
        headers = self.demo_headers()
        lecture = Source.query.filter_by(kind=SourceKind.LECTURE).one()
        connected = Source(
            user_id=lecture.user_id, kind=SourceKind.LECTURE, origin=Origin.UPLOAD,
            title="Gradient descent in practice", summary_md="Train neural networks with gradients.",
            duration_s=1200, state=SourceState.READY, pct=100, lang="en",
        )
        unrelated = Source(
            user_id=lecture.user_id, kind=SourceKind.LECTURE, origin=Origin.UPLOAD,
            title="Ancient Roman architecture", summary_md="Columns, arches, and aqueducts.",
            duration_s=900, state=SourceState.READY, pct=100, lang="en",
        )
        db.session.add_all([connected, unrelated]); db.session.flush()
        db.session.add(Section(
            source_id=connected.id, order=0, title="Backpropagation and gradient descent",
            start_ms=0, end_ms=1200_000, summary_md="Optimize network weights.",
        ))
        db.session.add(MindNode(
            source_id=connected.id, order=0, depth=0,
            label="How neural networks learn", ts_ms=0,
        ))
        db.session.commit()
        youtube_results = [{
            "video_id": "abcdefghijk", "title": "Neural networks visualized",
            "channel": "ML School", "description": "", "thumbnail": None,
            "published_at": "2026-08-01T00:00:00Z",
            "url": "https://www.youtube.com/watch?v=abcdefghijk",
        }]
        with patch(
            "app.api.sources.youtube.search_related_lectures",
            return_value=(youtube_results, "ready"),
        ) as search:
            response = self.client.get(f"/api/sources/{lecture.id}/related", headers=headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([item["id"] for item in response.json["project"]], [connected.id])
        self.assertIn("How neural networks learn", response.json["project"][0]["shared_topics"])
        self.assertLessEqual(len(response.json["main_topics"]), 3)
        self.assertEqual(response.json["youtube"], youtube_results)
        self.assertEqual(response.json["youtube_status"], "ready")
        self.assertIn("search_query=", response.json["youtube_search_url"])
        self.assertEqual(search.call_args.args[0], "How neural networks learn")

        meeting = Source.query.filter_by(kind=SourceKind.MEETING).one()
        rejected = self.client.get(f"/api/sources/{meeting.id}/related", headers=headers)
        self.assertEqual(rejected.status_code, 400)

    def test_related_lectures_require_a_main_topic_not_a_generic_shared_word(self):
        headers = self.demo_headers()
        user_id = Source.query.filter_by(kind=SourceKind.LECTURE).one().user_id
        qr = Source(
            user_id=user_id, kind=SourceKind.LECTURE, origin=Origin.UPLOAD,
            title="QR code generation with Python", summary_md="Create and customize QR codes.",
            duration_s=600, state=SourceState.READY, pct=100, lang="en",
        )
        scraping = Source(
            user_id=user_id, kind=SourceKind.LECTURE, origin=Origin.UPLOAD,
            title="Web scraping with Python", summary_md="Extract data from web pages.",
            duration_s=600, state=SourceState.READY, pct=100, lang="en",
        )
        advanced_qr = Source(
            user_id=user_id, kind=SourceKind.LECTURE, origin=Origin.UPLOAD,
            title="Advanced QR code generation", summary_md="Build robust custom QR codes.",
            duration_s=600, state=SourceState.READY, pct=100, lang="en",
        )
        db.session.add_all([qr, scraping, advanced_qr]); db.session.commit()
        with patch(
            "app.api.sources.youtube.search_related_lectures",
            return_value=([], "not_configured"),
        ):
            response = self.client.get(f"/api/sources/{qr.id}/related", headers=headers)
        related_ids = [item["id"] for item in response.json["project"]]
        self.assertIn(advanced_qr.id, related_ids)
        self.assertNotIn(scraping.id, related_ids)
        self.assertEqual(response.json["main_topics"], ["QR code generation with Python"])

    def test_mp4_upload_keeps_original_video_for_playback(self):
        headers = self.demo_headers()
        stored = SimpleNamespace(
            digest="a" * 64,
            path=Path(self.temp.name) / "stored-media",
            bytes=1234,
            deduped=False,
        )
        media = SimpleNamespace(
            duration_s=60.0, has_audio=True, has_video=True,
            mime_hint="video/mp4", format_name="mov,mp4,m4a,3gp,3g2,mj2",
        )
        with patch("app.api.sources.storage.store_stream", return_value=stored), \
             patch("app.api.sources.transcode.probe", return_value=media), \
             patch("app.api.sources._queue"):
            response = self.client.post(
                "/api/sources/upload", headers=headers,
                data={
                    "file": (io.BytesIO(b"fake mp4"), "lecture.mp4"),
                    "retention": Retention.AUDIO,
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 202, response.json)
        source = db.session.get(Source, response.json["source_id"])
        self.assertEqual(source.mime, "video/mp4")
        self.assertEqual(source.retention, Retention.ORIGINAL)
        self.assertEqual(source.playback_digest, stored.digest)
        self.assertEqual(source.playback_kind, "media")
        self.assertEqual(source.playback_mime, "video/mp4")
        detail = self.client.get(f"/api/sources/{source.id}", headers=headers)
        self.assertEqual(detail.json["media_kind"], "video")

        source.audio_digest = "b" * 64
        with patch("app.tasks.pipeline.storage.release") as release:
            from app.tasks.pipeline import _apply_retention
            _apply_retention(source)
        release.assert_called_once_with("b" * 64, "audio")
        self.assertIsNone(source.audio_digest)
        self.assertEqual(source.retention, Retention.ORIGINAL)

        # Re-uploading an MP4 from the old audio-only policy restores video
        # playback without creating or transcribing a second source.
        source.retention = Retention.AUDIO
        BlobRef.query.filter_by(digest=stored.digest, kind="media").delete()
        db.session.commit()
        with patch("app.api.sources.storage.store_stream", return_value=stored), \
             patch("app.api.sources.transcode.probe", return_value=media), \
             patch("app.api.sources._queue"):
            restored = self.client.post(
                "/api/sources/upload", headers=headers,
                data={"file": (io.BytesIO(b"fake mp4"), "lecture.mp4")},
                content_type="multipart/form-data",
            )
        self.assertTrue(restored.json["deduped"])
        self.assertEqual(restored.json["source_id"], source.id)
        self.assertEqual(source.retention, Retention.ORIGINAL)
        self.assertIsNotNone(BlobRef.query.filter_by(
            digest=stored.digest, kind="media"
        ).one_or_none())

    def test_summaries_can_be_read_updated_and_deleted(self):
        headers = self.demo_headers()
        source_id = self.client.get("/api/sources", headers=headers).json["sources"][0]["id"]
        self.assertEqual(self.client.get(f"/api/sources/{source_id}/summary", headers=headers).status_code, 200)
        saved = self.client.put(f"/api/sources/{source_id}/summary", headers=headers, json={"summary": "A shorter summary."})
        self.assertEqual(saved.json["summary"], "A shorter summary.")
        removed = self.client.delete(f"/api/sources/{source_id}/summary", headers=headers)
        self.assertEqual(removed.status_code, 204)

    def test_crud_for_every_generated_artifact_type(self):
        headers = self.demo_headers()
        sources = self.client.get("/api/sources", headers=headers).json["sources"]
        lecture_id = next(x["id"] for x in sources if x["kind"] == "lecture")
        meeting_id = next(x["id"] for x in sources if x["kind"] == "meeting")
        cases = [
            (lecture_id, "sections", {"title": "New section"}, {"title": "Updated section"}),
            (lecture_id, "cards", {"front": "Question?", "back": "Answer."}, {"front": "Updated question?"}),
            (lecture_id, "quiz", {
                "type": "mcq", "stem": "Quiz?",
                "options": ["Yes", "No", "Maybe", "Unknown"], "answer": "Yes",
            }, {"explanation": "Because."}),
            (lecture_id, "mindnodes", {"label": "New node"}, {"note": "Edited note"}),
            (meeting_id, "actions", {"text": "New action"}, {"status": "done"}),
            (meeting_id, "decisions", {"text": "New decision"}, {"text": "Updated decision"}),
            (meeting_id, "questions", {"text": "New question"}, {"resolved": True}),
            (meeting_id, "commitments", {"text": "New commitment"}, {"soft_deadline": "Friday"}),
        ]
        for source_id, kind, create, update in cases:
            with self.subTest(kind=kind, source_id=source_id):
                made = self.client.post(f"/api/sources/{source_id}/artifacts/{kind}", headers=headers, json=create)
                self.assertEqual(made.status_code, 201, made.json)
                item_id = made.json["id"]
                changed = self.client.patch(f"/api/artifacts/{kind}/{item_id}", headers=headers, json=update)
                self.assertEqual(changed.status_code, 200, changed.json)
                removed = self.client.delete(f"/api/artifacts/{kind}/{item_id}", headers=headers)
                self.assertEqual(removed.status_code, 204)
        for lecture_only, payload in (
            ("sections", {"title": "Not allowed"}),
            ("cards", {"front": "No", "back": "No"}),
            ("quiz", {"stem": "No", "answer": "No"}),
            ("mindnodes", {"label": "No"}),
        ):
            blocked = self.client.post(
                f"/api/sources/{meeting_id}/artifacts/{lecture_only}",
                headers=headers, json=payload,
            )
            self.assertEqual(blocked.status_code, 400)

    def test_quizzes_are_four_option_mcqs_and_attempts_feed_progress(self):
        headers = self.demo_headers()
        sources = self.client.get("/api/sources", headers=headers).json["sources"]
        lecture_id = next(x["id"] for x in sources if x["kind"] == "lecture")
        detail = self.client.get(f"/api/sources/{lecture_id}", headers=headers).json
        item = detail["quiz"][0]

        invalid = self.client.post(
            f"/api/sources/{lecture_id}/artifacts/quiz",
            headers=headers,
            json={"type": "short", "stem": "Explain this", "answer": "An answer"},
        )
        self.assertEqual(invalid.status_code, 400)

        rejected = self.client.post(
            f"/api/quiz/{item['id']}/attempts", headers=headers,
            json={"response": "not one of the options"},
        )
        self.assertEqual(rejected.status_code, 400)
        recorded = self.client.post(
            f"/api/quiz/{item['id']}/attempts", headers=headers,
            json={"response": item["answer"]},
        )
        self.assertEqual(recorded.status_code, 201, recorded.json)
        self.assertTrue(recorded.json["correct"])

        progress = self.client.get("/api/learning/progress", headers=headers)
        self.assertEqual(progress.status_code, 200, progress.json)
        self.assertEqual(progress.json["overview"]["quiz_attempt_count"], 1)
        self.assertGreaterEqual(progress.json["overview"]["topic_count"], 1)
        source = next(row for row in progress.json["sources"] if row["id"] == lecture_id)
        self.assertEqual(source["quiz_attempted"], 1)
        self.assertEqual(source["quiz_accuracy_pct"], 100)

        collections = self.client.get("/api/learning/collections", headers=headers)
        self.assertEqual(collections.status_code, 200, collections.json)
        self.assertEqual(collections.json["lecture_count"], 1)
        collection = collections.json["lectures"][0]
        self.assertEqual(collection["id"], lecture_id)
        self.assertGreaterEqual(collection["card_count"], 15)
        self.assertGreaterEqual(collection["quiz_count"], 15)
        attempted = next(row for row in collection["quiz"] if row["id"] == item["id"])
        self.assertTrue(attempted["attempted"])
        self.assertTrue(attempted["correct"])

    def test_source_can_be_deleted(self):
        headers = self.demo_headers()
        sources = self.client.get("/api/sources", headers=headers).json["sources"]
        source_id = next(x["id"] for x in sources if x["kind"] == "lecture")
        self.assertGreater(Card.query.filter_by(source_id=source_id).count(), 0)
        db.session.add(Translation(
            entity_type="source", entity_id=source_id, lang="my",
            field="summary_md", text="ဘာသာပြန်ချက်",
        ))
        db.session.commit()
        self.assertEqual(self.client.delete(f"/api/sources/{source_id}", headers=headers).status_code, 204)
        self.assertEqual(self.client.get(f"/api/sources/{source_id}", headers=headers).status_code, 404)
        self.assertIsNone(db.session.get(Source, source_id))
        for model in (
            Segment, Speaker, Section, Card, QuizItem, MindNode,
            ActionItem, Decision, OpenQuestion, Commitment,
        ):
            self.assertEqual(model.query.filter_by(source_id=source_id).count(), 0)
        self.assertEqual(Translation.query.filter_by(
            entity_type="source", entity_id=source_id
        ).count(), 0)

    def test_non_myanmar_sources_translate_once_and_cache_bilingual_content(self):
        headers = self.demo_headers()
        sources = self.client.get("/api/sources", headers=headers).json["sources"]
        lecture_id = next(x["id"] for x in sources if x["kind"] == "lecture")
        meeting_id = next(x["id"] for x in sources if x["kind"] == "meeting")

        def translate_payload(_system, user, **_kwargs):
            payload = json.loads(user)
            translated = {key: f"မြန်မာ — {value}" for key, value in payload.items()}
            return LLMResult(translated, json.dumps(translated), "test")

        with patch("app.services.translate.complete_json", side_effect=translate_payload) as complete:
            lecture = self.client.post(
                f"/api/sources/{lecture_id}/translate?lang=my", headers=headers
            )
            meeting = self.client.post(
                f"/api/sources/{meeting_id}/translate?lang=my", headers=headers
            )
        self.assertEqual(lecture.status_code, 200)
        self.assertTrue(lecture.json["summary_my"].startswith("မြန်မာ"))
        self.assertTrue(lecture.json["cards"][0]["front_my"].startswith("မြန်မာ"))
        self.assertTrue(lecture.json["quiz"][0]["stem_my"].startswith("မြန်မာ"))
        self.assertTrue(meeting.json["actions"][0]["text_my"].startswith("မြန်မာ"))
        self.assertEqual(complete.call_count, 2)
        due = self.client.get("/api/reviews/due?limit=30", headers=headers).json["cards"]
        translated_due = next(card for card in due if card["source_id"] == lecture_id)
        self.assertTrue(translated_due["front_my"].startswith("မြန်မာ"))

        with patch("app.services.translate.complete_json") as cached_call:
            cached = self.client.post(
                f"/api/sources/{lecture_id}/translate?lang=my", headers=headers
            )
        self.assertEqual(cached.status_code, 200)
        cached_call.assert_not_called()

    def test_myanmar_source_does_not_request_translation(self):
        headers = self.demo_headers()
        source_id = self.client.get("/api/sources", headers=headers).json["sources"][0]["id"]
        source = db.session.get(Source, source_id)
        source.lang = "my-MM"
        db.session.commit()
        with patch("app.services.translate.complete_json") as complete:
            response = self.client.post(
                f"/api/sources/{source_id}/translate?lang=my", headers=headers
            )
        self.assertEqual(response.status_code, 400)
        complete.assert_not_called()

    def test_generation_disables_thinking_for_faster_summaries(self):
        segment = SimpleNamespace(start_ms=0, text="The main point is concise.", speaker_label="speaker_0")
        lecture_result = LLMResult({
            "summary_md": "Lecture summary.",
            "flashcards": [
                {"front": f"Card {index}?", "back": f"Answer {index}", "ts_ms": 0}
                for index in range(15)
            ],
            "quiz": [
                {"type": "mcq", "stem": f"Quiz {index}?",
                 "options": ["A", "B", "C", "D"], "answer": "A", "ts_ms": 0}
                for index in range(15)
            ],
        }, "{}", "test")
        meeting_result = LLMResult({"summary_md": "Meeting summary."}, "{}", "test")
        with patch("app.services.generate.complete_json", side_effect=[lecture_result, meeting_result]) as complete:
            lecture, _ = generate.generate_lecture([segment], "Lecture", 1000)
            meeting, _ = generate.generate_meeting([segment], "Meeting", 1000, {"speaker_0"})
        self.assertEqual(lecture.summary_md, "Lecture summary.")
        self.assertEqual(meeting.summary_md, "Meeting summary.")
        self.assertFalse(hasattr(meeting, "mindmap"))
        self.assertFalse(complete.call_args_list[0].kwargs["thinking"])
        self.assertFalse(complete.call_args_list[1].kwargs["thinking"])
        self.assertEqual(complete.call_args_list[0].kwargs["max_tokens"], Config.DEEPSEEK_GENERATION_MAX_TOKENS)

    def test_generation_repairs_lecture_sets_below_fifteen(self):
        segment = SimpleNamespace(start_ms=0, text="A supported lecture fact.", speaker_label="speaker_0")
        initial = LLMResult({
            "flashcards": [
                {"front": f"Initial card {index}?", "back": "Fact", "ts_ms": 0}
                for index in range(14)
            ],
            "quiz": [
                {"type": "mcq", "stem": f"Initial quiz {index}?",
                 "options": ["A", "B", "C", "D"], "answer": "A", "ts_ms": 0}
                for index in range(14)
            ],
        }, "{}", "test")
        supplement = LLMResult({
            "flashcards": [{"front": "Supplemental card?", "back": "Fact", "ts_ms": 0}],
            "quiz": [{"type": "mcq", "stem": "Supplemental quiz?",
                      "options": ["A", "B", "C", "D"], "answer": "A", "ts_ms": 0}],
        }, "{}", "test")
        with patch("app.services.generate.complete_json", side_effect=[initial, supplement]) as complete:
            lecture, _ = generate.generate_lecture([segment], "Lecture", 1000)
        self.assertEqual(len(lecture.cards), 15)
        self.assertEqual(len(lecture.quiz), 15)
        self.assertEqual(complete.call_count, 2)
        self.assertIn("Add at least 1 flashcards and 1 quiz questions", complete.call_args_list[1].args[1])


if __name__ == "__main__":
    unittest.main()
