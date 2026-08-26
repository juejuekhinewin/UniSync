from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Attempt, Card, MindNode, QuizItem, Review, Source
from app.services import exports


class FeatureApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)

        class LocalTestConfig(Config):
            TESTING = True
            DEBUG = True
            AUTO_CREATE_DB = False
            ENABLE_DEMO = True
            HUEY_IMMEDIATE = True
            DEEPSEEK_API_KEY = ""
            DATA_DIR = root
            DB_DIR = root / "db"
            MEDIA_DIR = root / "media"
            AUDIO_DIR = root / "audio"
            TMP_DIR = root / "tmp"
            TTS_DIR = root / "tts"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{DB_DIR / 'app.db'}"

        self.app = create_app(LocalTestConfig)
        self.context = self.app.app_context(); self.context.push()
        db.create_all()
        self.client = self.app.test_client()
        session = self.client.post("/api/auth/demo").json
        self.headers = {"Authorization": f"Bearer {session['access_token']}"}
        sources = self.client.get("/api/sources", headers=self.headers).json["sources"]
        self.lecture_id = next(row["id"] for row in sources if row["kind"] == "lecture")
        self.meeting_id = next(row["id"] for row in sources if row["kind"] == "meeting")

    def tearDown(self):
        db.session.remove(); db.drop_all(); self.context.pop(); self.temp.cleanup()

    def test_search_chat_planning_and_organization(self):
        search = self.client.get("/api/search?q=gradient", headers=self.headers)
        self.assertEqual(search.status_code, 200)
        self.assertTrue(search.json["results"])

        chat = self.client.post(
            f"/api/sources/{self.lecture_id}/chat", headers=self.headers,
            json={"question": "What is gradient descent?"},
        )
        self.assertEqual(chat.status_code, 201)
        self.assertTrue(chat.json["citations"])

        course = self.client.post(
            "/api/courses", headers=self.headers,
            json={"name": "Signal Processing", "keyterms": ["Nyquist"]},
        ).json
        organized = self.client.patch(
            f"/api/sources/{self.lecture_id}", headers=self.headers,
            json={"course_id": course["id"], "tags": "exam, signals"},
        )
        self.assertEqual(organized.status_code, 200)
        self.assertEqual(organized.json["course"], "Signal Processing")
        self.assertEqual(set(organized.json["tags"]), {"exam", "signals"})

        plan = self.client.post(
            "/api/study-plans", headers=self.headers,
            json={"name": "Final", "exam_date": (date.today() + timedelta(days=7)).isoformat(),
                  "source_ids": [self.lecture_id]},
        )
        self.assertEqual(plan.status_code, 201)
        self.assertGreaterEqual(plan.json["daily_reviews"], 0)
        self.assertEqual(plan.json["source_ids"], [self.lecture_id])
        self.assertEqual(plan.json["sources"][0]["id"], self.lecture_id)

    def test_study_plan_counts_unique_completed_work_and_validates_sources(self):
        cards = Card.query.filter_by(source_id=self.lecture_id).all()
        quiz = QuizItem.query.filter_by(source_id=self.lecture_id).all()
        exam_date = (date.today() + timedelta(days=7)).isoformat()
        created = self.client.post(
            "/api/study-plans", headers=self.headers,
            json={"name": "Final", "exam_date": exam_date,
                  "source_ids": [self.lecture_id]},
        )
        self.assertEqual(created.status_code, 201, created.json)
        self.assertEqual(created.json["total_items"], len(cards) + len(quiz))
        self.assertEqual(created.json["completed_items"], 0)
        self.assertEqual(created.json["completion_pct"], 0)

        owner_id = db.session.get(Source, self.lecture_id).user_id
        db.session.add_all([
            Review(card_id=cards[0].id, user_id=owner_id, rating=3),
            Review(card_id=cards[0].id, user_id=owner_id, rating=4),
            Attempt(quiz_item_id=quiz[0].id, user_id=owner_id, response=quiz[0].answer,
                    correct=True, score=1),
            Attempt(quiz_item_id=quiz[0].id, user_id=owner_id, response=quiz[0].answer,
                    correct=True, score=1),
        ])
        db.session.commit()
        plan = self.client.get("/api/study-plans", headers=self.headers).json["plans"][0]
        self.assertEqual(plan["completed_items"], 2)
        self.assertEqual(plan["remaining_items"], plan["total_items"] - 2)
        self.assertEqual(plan["sources"][0]["completed_items"], 2)

        malformed = self.client.post(
            "/api/study-plans", headers=self.headers,
            json={"exam_date": exam_date, "source_ids": str(self.lecture_id)},
        )
        meeting = self.client.post(
            "/api/study-plans", headers=self.headers,
            json={"exam_date": exam_date, "source_ids": [self.meeting_id]},
        )
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(meeting.status_code, 400)

    def test_focused_pdf_exports_and_manual_mind_nodes(self):
        for fmt, content_type in (
            ("markdown", "text/markdown"), ("pdf", "application/pdf"),
        ):
            with self.subTest(fmt=fmt):
                response = self.client.get(
                    f"/api/sources/{self.lecture_id}/export/{fmt}", headers=self.headers,
                )
                self.assertEqual(response.status_code, 200, response.json)
                self.assertIn(content_type, response.content_type)
                self.assertGreater(len(response.data), 20)
        meeting_pdf = self.client.get(
            f"/api/sources/{self.meeting_id}/export/pdf", headers=self.headers,
        )
        self.assertEqual(meeting_pdf.status_code, 200)
        self.assertTrue(meeting_pdf.data.startswith(b"%PDF"))
        self.assertIn("detailed-meeting-minutes.pdf", meeting_pdf.headers["Content-Disposition"])

        lecture = db.session.get(Source, self.lecture_id)
        myanmar_pdf = exports.lecture_study_notes_pdf(lecture, {
            ("source", lecture.id, "summary_md"): "မြန်မာစာလုံးများ အစီအစဉ်မှန်ကန်စွာ ဖော်ပြရမည်။",
        })
        self.assertIn(b"NotoSansMyanmar-Regular", myanmar_pdf)

        for source_id, formats in (
            (self.lecture_id, ("apkg", "txt", "srt", "vtt", "markmap", "opml", "mm", "svg")),
            (self.meeting_id, ("txt", "srt", "vtt", "transcript-md", "followup", "ics", "markdown")),
        ):
            for fmt in formats:
                with self.subTest(source_id=source_id, removed_format=fmt):
                    response = self.client.get(
                        f"/api/sources/{source_id}/export/{fmt}", headers=self.headers,
                    )
                    self.assertEqual(response.status_code, 404)

        made = self.client.post(
            f"/api/sources/{self.lecture_id}/artifacts/mindnodes",
            headers=self.headers, json={"label": "My own branch"},
        )
        self.assertEqual(made.status_code, 201)
        self.assertTrue(db.session.get(MindNode, made.json["id"]).user_created)

    def test_pii_review_and_password_reset(self):
        source = db.session.get(Source, self.meeting_id)
        source.segments[0].text = "Email alex@example.com or call +1 555 123 4567 tomorrow."
        db.session.commit()
        highlighted = self.client.post(
            f"/api/sources/{self.meeting_id}/pii", headers=self.headers,
            json={"mode": "highlight"},
        )
        self.assertGreaterEqual(highlighted.json["count"], 2)
        masked = self.client.post(
            f"/api/sources/{self.meeting_id}/pii", headers=self.headers,
            json={"mode": "mask"},
        )
        self.assertEqual(masked.status_code, 200)
        self.assertIn("[EMAIL REDACTED]", source.segments[0].text)

        reset = self.client.post(
            "/api/auth/password-reset", json={"email": "demo@unisyn.local"},
        )
        token = reset.json["dev_reset_token"]
        confirmed = self.client.post(
            "/api/auth/password-reset/confirm", json={"token": token, "password": "new-demo-password"},
        )
        self.assertEqual(confirmed.status_code, 200)


if __name__ == "__main__":
    unittest.main()
