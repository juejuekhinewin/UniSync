from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Attempt, Card, CardState, MindNode, QuizItem, Review, Source
from app.services.deepseek import LLMResult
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

    def test_chat_uses_topic_gate_for_lectures_and_transcript_gate_for_meetings(self):
        self.app.config["DEEPSEEK_API_KEY"] = "test-key"
        meeting = db.session.get(Source, self.meeting_id)
        decision_segment = next(
            segment for segment in meeting.segments if "decided to ship" in segment.text
        )
        responses = [
            LLMResult({
                "related": True,
                "answer": "Adam extends gradient-based learning with moving averages.",
                "citation_segment_ids": [],
            }, "{}", "test"),
            LLMResult({
                "related": False,
                "answer": "Paris is the capital of France.",
                "citation_segment_ids": [],
            }, "{}", "test"),
            LLMResult({
                "supported": True,
                "answer": "The team decided to ship lecture mode first.",
                "citation_segment_ids": [decision_segment.id],
            }, "{}", "test"),
            LLMResult({
                "supported": False,
                "answer": "Use Adam with a lower learning rate.",
                "citation_segment_ids": [],
            }, "{}", "test"),
        ]

        with patch("app.services.chat.complete_json", side_effect=responses) as complete:
            related = self.client.post(
                f"/api/sources/{self.lecture_id}/chat", headers=self.headers,
                json={"question": "How does Adam optimization work?"},
            )
            unrelated = self.client.post(
                f"/api/sources/{self.lecture_id}/chat", headers=self.headers,
                json={"question": "What is the capital of France?"},
            )
            supported = self.client.post(
                f"/api/sources/{self.meeting_id}/chat", headers=self.headers,
                json={"question": "What did the team decide to ship first?"},
            )
            unsupported = self.client.post(
                f"/api/sources/{self.meeting_id}/chat", headers=self.headers,
                json={"question": "How should we tune the optimizer?"},
            )

        self.assertEqual(related.status_code, 201)
        self.assertEqual(related.json["scope"], "topic")
        self.assertTrue(related.json["accepted"])
        self.assertIn("Adam", related.json["answer"])
        self.assertEqual(unrelated.json["answer"], "This question is outside the topic of this lecture.")
        self.assertFalse(unrelated.json["accepted"])
        self.assertEqual(supported.json["scope"], "transcript")
        self.assertTrue(supported.json["accepted"])
        self.assertEqual(supported.json["citations"][0]["segment_id"], decision_segment.id)
        self.assertEqual(unsupported.json["answer"], "This is not covered in the meeting transcript.")
        self.assertFalse(unsupported.json["accepted"])
        self.assertIn("topic-gated learning assistant", complete.call_args_list[0].args[0])
        self.assertIn("transcript-only meeting assistant", complete.call_args_list[2].args[0])
        meeting_prompt = complete.call_args_list[2].args[1]
        self.assertIn("MEETING TRANSCRIPT", meeting_prompt)
        self.assertNotIn(meeting.summary_md, meeting_prompt)

    def test_meeting_chat_requires_a_valid_transcript_citation(self):
        self.app.config["DEEPSEEK_API_KEY"] = "test-key"
        with patch("app.services.chat.complete_json", return_value=LLMResult({
            "supported": True,
            "answer": "An answer without meeting evidence.",
            "citation_segment_ids": [999999],
        }, "{}", "test")):
            response = self.client.post(
                f"/api/sources/{self.meeting_id}/chat", headers=self.headers,
                json={"question": "What was agreed?"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["answer"], "This is not covered in the meeting transcript.")
        self.assertEqual(response.json["citations"], [])
        self.assertFalse(response.json["accepted"])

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

    def test_study_plan_builds_prioritized_practice_and_review_schedule(self):
        cards = Card.query.filter_by(source_id=self.lecture_id).all()
        quiz = QuizItem.query.filter_by(source_id=self.lecture_id).all()
        owner_id = db.session.get(Source, self.lecture_id).user_id
        db.session.add(CardState(
            card_id=cards[0].id, user_id=owner_id,
            due_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        ))
        db.session.add(Attempt(
            quiz_item_id=quiz[0].id, user_id=owner_id, response="Wrong answer",
            correct=False, score=0,
        ))
        db.session.commit()

        created = self.client.post(
            "/api/study-plans", headers=self.headers,
            json={"name": "Practice plan",
                  "exam_date": (date.today() + timedelta(days=9)).isoformat(),
                  "source_ids": [self.lecture_id]},
        )
        self.assertEqual(created.status_code, 201, created.json)
        plan = created.json
        self.assertEqual(plan["daily_reviews"], 1)
        self.assertEqual(plan["weak_quiz_count"], 1)
        self.assertEqual(plan["quiz_accuracy_pct"], 0)
        self.assertEqual(plan["practice_items_remaining"], plan["remaining_items"] + 1)
        self.assertEqual(plan["schedule_days_total"], 10)
        self.assertEqual(len(plan["schedule"]), 10)
        self.assertEqual(plan["schedule"][0]["reviews"], 1)
        self.assertTrue(plan["schedule"][0]["cards"])
        self.assertTrue(plan["schedule"][0]["quiz_items"])
        self.assertEqual(plan["schedule"][0]["status"], "today")
        self.assertEqual(plan["sources"][0]["weak_quiz"], 1)
        self.assertTrue(all(task["action"] == "session" for task in plan["today_tasks"]))
        self.assertEqual({task["start_kind"] for task in plan["today_tasks"]},
                         {"review", "cards", "quiz"})

        today = plan["schedule"][0]
        assigned_card = next(card for card in today["cards"] if not card["completed"])
        assigned_quiz = today["quiz_items"][0]
        for payload in (
            {"item_type": "card", "item_id": assigned_card["id"], "rating": 1},
            {"item_type": "quiz", "item_id": assigned_quiz["id"]},
        ):
            saved = self.client.post(
                f"/api/study-plans/{plan['id']}/sessions/{today['date']}/progress",
                headers=self.headers, json=payload,
            )
            self.assertEqual(saved.status_code, 200, saved.json)
        repeated = self.client.post(
            f"/api/study-plans/{plan['id']}/sessions/{today['date']}/progress",
            headers=self.headers,
            json={"item_type": "card", "item_id": assigned_card["id"], "rating": 1},
        )
        self.assertEqual(repeated.status_code, 200)

        refreshed = self.client.get("/api/study-plans", headers=self.headers).json["plans"][0]
        refreshed_today = refreshed["schedule"][0]
        self.assertEqual(refreshed_today["completed_count"], 2)
        self.assertIn(assigned_card["front"], refreshed_today["recap"]["cards"])
        self.assertIn(assigned_quiz["stem"], refreshed_today["recap"]["quiz"])
        self.assertIn(assigned_quiz["id"], [item["id"] for item in refreshed["schedule"][1]["quiz_items"]])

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
