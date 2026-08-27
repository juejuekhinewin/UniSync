from __future__ import annotations

import unittest

from app.services.quizzes import normalize_mcq
from app.services.schemas import validate_lecture


class QuizRulesTest(unittest.TestCase):
    def test_normalizer_requires_four_unique_options_and_matching_answer(self):
        self.assertIsNone(normalize_mcq(["A", "B", "C"], "A"))
        self.assertIsNone(normalize_mcq(["A", "A", "B", "C"], "A"))
        self.assertIsNone(normalize_mcq(["A", "B", "C", "D"], "E"))
        self.assertEqual(
            normalize_mcq(["First", "Second", "Third", "Fourth"], "B"),
            (["First", "Second", "Third", "Fourth"], "Second"),
        )

    def test_lecture_validation_drops_every_non_mcq_shape(self):
        result = validate_lecture({
            "main_topics": ["Photosynthesis", "Plant energy", "Photosynthesis", "Too many"],
            "quiz": [
                {
                    "type": "mcq", "stem": "Valid?",
                    "options": ["One", "Two", "Three", "Four"], "answer": "Two",
                },
                {"type": "short", "stem": "Free text?", "answer": "No options"},
                {"type": "mcq", "stem": "Only three?", "options": ["A", "B", "C"], "answer": "A"},
            ],
        })
        self.assertEqual(result.main_topics, ["Photosynthesis", "Plant energy", "Too many"])
        self.assertEqual(len(result.quiz), 1)
        self.assertEqual(result.quiz[0].type, "mcq")
        self.assertEqual(len(result.quiz[0].options), 4)
        self.assertEqual(result.dropped["quiz"], 2)


if __name__ == "__main__":
    unittest.main()
