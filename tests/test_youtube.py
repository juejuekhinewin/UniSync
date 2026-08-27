from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.config import Config
from app.services import youtube


class YouTubeServiceTest(unittest.TestCase):
    def test_extracts_supported_video_links(self):
        video_id = "dQw4w9WgXcQ"
        for value in (
            video_id,
            f"https://www.youtube.com/watch?v={video_id}",
            f"youtube.com/watch?v={video_id}",
            f"https://youtu.be/{video_id}",
            f"https://www.youtube.com/shorts/{video_id}",
            f"https://www.youtube.com/live/{video_id}",
        ):
            with self.subTest(value=value):
                self.assertEqual(youtube.extract_video_id(value), video_id)
        self.assertIsNone(youtube.extract_video_id("https://example.com/video"))
        self.assertIsNone(youtube.extract_video_id(f"https://evilyoutube.com/watch?v={video_id}"))

    def test_data_api_metadata_is_parsed(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"items": [{
            "snippet": {
                "title": "Signals lecture",
                "channelTitle": "University",
                "liveBroadcastContent": "none",
                "thumbnails": {"high": {"url": "https://img.example/lecture.jpg"}},
            },
            "contentDetails": {"duration": "PT1H2M3S", "caption": "true"},
            "status": {"uploadStatus": "processed"},
        }]}
        with patch.object(Config, "YOUTUBE_API_KEY", "test-key"), \
             patch("app.services.youtube.httpx.get", return_value=response) as get:
            info = youtube.fetch_data_api_info("dQw4w9WgXcQ")
        self.assertEqual(info.title, "Signals lecture")
        self.assertEqual(info.duration_s, 3723)
        self.assertTrue(info.captions_available)
        self.assertEqual(get.call_args.kwargs["params"]["part"], "snippet,contentDetails,status")

    def test_related_search_uses_topic_query_and_filters_library_videos(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"items": [
            {
                "id": {"videoId": "aaaaaaaaaaa"},
                "snippet": {"title": "Already saved", "channelTitle": "Course"},
            },
            {
                "id": {"videoId": "bbbbbbbbbbb"},
                "snippet": {
                    "title": "Gradient Descent &amp; Backpropagation",
                    "channelTitle": "ML University",
                    "description": "A connected machine-learning lecture.",
                    "publishedAt": "2026-08-01T00:00:00Z",
                    "thumbnails": {"medium": {"url": "https://img.example/related.jpg"}},
                },
            },
        ]}
        youtube._related_cache.clear()
        with patch.object(Config, "YOUTUBE_API_KEY", "test-key"), \
             patch("app.services.youtube.httpx.get", return_value=response) as get:
            items, status = youtube.search_related_lectures(
                "neural networks gradient descent", lang="en-US",
                exclude_ids={"aaaaaaaaaaa"}, limit=4,
            )
        self.assertEqual(status, "ready")
        self.assertEqual([item["video_id"] for item in items], ["bbbbbbbbbbb"])
        self.assertEqual(items[0]["title"], "Gradient Descent & Backpropagation")
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["type"], "video")
        self.assertEqual(params["order"], "relevance")
        self.assertEqual(params["videoEmbeddable"], "true")
        self.assertEqual(params["relevanceLanguage"], "en")

    def test_related_search_without_api_key_is_optional(self):
        with patch.object(Config, "YOUTUBE_API_KEY", ""):
            items, status = youtube.search_related_lectures("neural networks")
        self.assertEqual(items, [])
        self.assertEqual(status, "not_configured")

    def test_extractor_tracks_are_merged_with_official_metadata(self):
        official = youtube.VideoInfo(
            "dQw4w9WgXcQ", "Official title", "University", 90, None, False, {}, {}, True,
        )
        extractor = MagicMock()
        extractor.extract_info.return_value = {
            "title": "Extractor title",
            "duration": 90,
            "subtitles": {"en": [{"ext": "vtt", "url": "https://captions.example/en"}]},
            "automatic_captions": {},
        }
        context = MagicMock()
        context.__enter__.return_value = extractor
        with patch("app.services.youtube.fetch_data_api_info", return_value=official), \
             patch("app.services.youtube._ydl", return_value=context):
            info = youtube.fetch_info("https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(info.title, "Official title")
        self.assertIn("en", info.subtitles)
        self.assertTrue(info.captions_available)

    def test_blocked_and_age_gated_errors_are_actionable(self):
        with patch("app.services.youtube.auth_status", return_value={"cookies_configured": False}):
            message, code, retryable = youtube._explain("Sign in to confirm you're not a bot")
        self.assertIn("cookie", message.lower())
        self.assertEqual(code, "blocked_by_youtube")
        self.assertTrue(retryable)

        message, code, retryable = youtube._explain("Sign in to confirm your age; age restricted")
        self.assertIn("age-verified", message)
        self.assertEqual(code, "age_gated")
        self.assertTrue(retryable)

    def test_json3_captions_become_timestamped_cues(self):
        cues = youtube._parse_json3(
            '{"events":[{"tStartMs":1000,"dDurationMs":2500,"segs":[{"utf8":"Hello "},{"utf8":"class"}]}]}'
        )
        self.assertEqual(cues, [{"start_ms": 1000, "end_ms": 3500, "text": "Hello class"}])

    def test_caption_download_falls_back_from_bad_json_to_vtt(self):
        info = youtube.VideoInfo(
            "dQw4w9WgXcQ", "Lecture", "University", 10, None, False,
            {"en": [
                {"ext": "json3", "url": "https://captions.example/bad-json"},
                {"ext": "vtt", "url": "https://captions.example/good-vtt"},
            ]},
            {},
        )
        bad = MagicMock(text="not json")
        good = MagicMock(text="WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nHello class\n")
        with patch("app.services.youtube.httpx.get", side_effect=[bad, good]) as get:
            track = youtube.fetch_captions(info)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(track.lang, "en")
        self.assertEqual(track.cues[0]["text"], "Hello class")


if __name__ == "__main__":
    unittest.main()
