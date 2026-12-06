import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from analystmock.ai import AIUnavailable
from analystmock.db import Store
from analystmock.models import Feedback, IndependentReview, Quiz
from analystmock.service import TrainingService, UserNotice
from analystmock.sql_bank import SQL_QUESTIONS
from analystmock.sql_verification import verify_sql


LAST_ORDER = SQL_QUESTIONS[4]
DISTINCT_ON = (
    "SELECT DISTINCT ON (user_id) user_id, id, created_at FROM orders "
    "ORDER BY user_id, created_at DESC, id DESC;"
)
FIRST_GRADE = Feedback(
    correctness=4, completeness=2, clarity=2, strengths=[], errors=["Раздели строки по user_id."],
    improvement="Повтори оконные функции.", sample_answer=LAST_ORDER.reference_answer,
    uncertain=False, uncertainty_reason="",
)


class SQLVerificationTests(unittest.TestCase):
    def test_alternative_select_and_incorrect_tie_break(self):
        self.assertTrue(verify_sql(LAST_ORDER, DISTINCT_ON).matches)
        self.assertFalse(verify_sql(LAST_ORDER, DISTINCT_ON.replace("id DESC", "id ASC")).matches)

    def test_multiple_statements_have_no_verification(self):
        self.assertIsNone(verify_sql(LAST_ORDER, DISTINCT_ON + " SELECT 2;"))

    def test_extended_bank_queries_run_on_both_fixtures(self):
        for question in SQL_QUESTIONS[6:]:
            with self.subTest(prompt=question.prompt):
                result = verify_sql(question, question.reference_answer)
                self.assertIsNotNone(result)
                self.assertEqual(result.fixture_count, 2)
                self.assertTrue(result.matches)


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "test.sqlite3"
        self.store = Store(self.path)
        self.trainer = type("Trainer", (), {})()
        self.trainer.grade = AsyncMock(return_value=FIRST_GRADE)
        self.trainer.review = AsyncMock(return_value=IndependentReview(
            **FIRST_GRADE.model_dump(exclude={"mode"}), reason="В ORDER BY нужно учесть id.",
        ))
        self.service = TrainingService(self.store, self.trainer)
        self.quiz = Quiz(questions=[LAST_ORDER, SQL_QUESTIONS[0], SQL_QUESTIONS[1]])

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    async def test_sql_conflict_automatically_changes_score_and_preserves_original(self):
        self.store.create(11, "SQL", self.quiz)
        feedback, _ = await self.service.answer(11, 1, DISTINCT_ON)
        self.assertEqual(feedback.score, 10)
        self.trainer.review.assert_awaited_once_with(LAST_ORDER, DISTINCT_ON, role="product_analyst")
        self.assertEqual((await self.service.review_latest(11)).trigger, "automatic")
        self.trainer.review.assert_awaited_once()
        self.store.close()
        self.store = Store(self.path)
        outcome = self.store.answer_review(11, self.store.latest_answer(11).id)
        self.assertEqual(outcome.original.score, 8)
        self.assertEqual(outcome.independent.score, 8)
        self.assertEqual(outcome.accepted.score, 10)
        self.assertEqual(self.store.statistics(11)["topics"][0]["average"], 10)

    async def test_manual_review_can_retry_after_failure(self):
        session = self.store.create(11, "SQL", self.quiz)
        self.store.save_answer(session, 1, DISTINCT_ON, FIRST_GRADE)
        self.trainer.review.side_effect = AIUnavailable("Сервис недоступен.")
        with self.assertRaises(UserNotice):
            await self.service.review_latest(11)
        self.assertTrue(self.store.latest_answer(11).flagged)
        self.assertEqual(self.store.statistics(11)["topics"], [])
        self.trainer.review.side_effect = None
        outcome = await self.service.review_latest(11)
        self.assertEqual(outcome.trigger, "user")
        self.assertEqual(outcome.accepted.score, 10)
        self.assertFalse(self.store.latest_answer(11).flagged)

    async def test_without_evidence_disagreement_is_excluded_from_results(self):
        session = self.store.create(11, "SQL", self.quiz)
        self.store.save_answer(session, 1, "Использую оконную функцию.", FIRST_GRADE)
        self.trainer.review.return_value = self.trainer.review.return_value.model_copy(update={"correctness": 2})
        outcome = await self.service.review_latest(11)
        self.assertIsNone(outcome.accepted)
        self.assertEqual(self.store.statistics(11)["topics"], [])
