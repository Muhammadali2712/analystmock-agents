import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from analystmock.db import Store
from analystmock.models import Feedback, IndependentReview, Question, Quiz, ReviewOutcome
from analystmock.roles import DEFAULT_ROLE
from analystmock.service import TrainingService
from analystmock.sql_bank import make_sql_quiz
from analystmock.vacancies import Vacancy
from analystmock.webapp import create_web_app

TOKEN = "123:miniapp-test"


def signed_data(user_id=11, *, age=0):
    values = {
        "auth_date": str(int(time()) - age),
        "user": json.dumps({"id": user_id, "first_name": "Анна"}),
        "query_id": "test",
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.digest(b"WebAppData", TOKEN.encode(), hashlib.sha256)
    return urlencode({**values, "hash": hmac.digest(secret, check_string.encode(), hashlib.sha256).hex()})


class MiniAppTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = SimpleNamespace(
            telegram_token=TOKEN, public_access=False, allowed_user_ids={11}, provider="openai",
        )
        self.store = Mock()
        self.store.statistics.return_value = {
            "completed": 1, "answers": 3, "topics": [{"topic": "SQL", "count": 3, "average": 8.0}],
            "scores": [8, 8, 8], "uncertain": 0, "flagged": 0,
        }
        self.store.active.return_value = None
        self.store.latest_answer.return_value = None
        self.store.latest_completed.return_value = None
        self.store.history.side_effect = lambda user_id: [{"id": user_id}]
        self.store.selected_role.return_value = DEFAULT_ROLE
        service = TrainingService(self.store, None)
        self.client = TestClient(TestServer(create_web_app(self.settings, service, None, "AnalystMockBot")))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_profile_uses_signed_identity_and_is_not_cached(self):
        response = await self.client.post("/api/overview?user_id=99", data=signed_data())
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        profile = await response.json()
        self.assertEqual(profile["history"], [{"id": 11}])
        self.assertEqual(profile["average"], 8.0)
        self.assertEqual(profile["topics"][0]["state"], "confirmed")
        self.assertEqual(profile["topics"][1]["state"], "unmeasured")
        self.store.statistics.assert_called_once_with(11)

    async def test_hero_uses_webp_media_type(self):
        response = await self.client.get("/hero.webp")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/webp")
        self.assertEqual((await response.read())[8:12], b"WEBP")

    async def test_invalid_expired_and_disallowed_data_cannot_read_profile(self):
        link = "/api/overview"
        edited = signed_data().replace("%3A+11%2C", "%3A+99%2C")
        self.assertEqual((await self.client.post(link, data=edited)).status, 401)
        self.assertEqual((await self.client.post(link, data="hash=%D1%8F")).status, 401)
        self.assertEqual((await self.client.post(link, data=signed_data(age=3601))).status, 401)
        self.assertEqual((await self.client.post(link, data=signed_data(99))).status, 403)
        self.store.statistics.assert_not_called()


class MiniAppTrainingTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / "training.sqlite3")
        self.addCleanup(self.store.close)
        quiz = Quiz(questions=[Question(
            topic="Статистика",
            prompt=f"Задание {position + 1}. Когда использовать медиану?",
            reference_answer="Медиана устойчива к выбросам.",
            criteria=["Назвать свойство медианы", "Привести пример распределения"],
        ) for position in range(5)])
        feedback = Feedback(
            correctness=4, completeness=3, clarity=1, strengths=["Подход верный"], errors=[],
            improvement="Добавь пример.", sample_answer="Медиана устойчива к выбросам.",
            uncertain=False, uncertainty_reason="",
        )
        self.trainer = SimpleNamespace(
            generate=AsyncMock(return_value=quiz),
            grade=AsyncMock(return_value=feedback),
            review=AsyncMock(return_value=IndependentReview(
                **feedback.model_dump(exclude={"mode"}), reason="Баллы подтверждены.",
            )),
        )
        self.service = TrainingService(self.store, self.trainer)
        vacancy = Vacancy("12345", "Продуктовый аналитик", "Команда", "Москва",
                          "Готовить отчёты по продукту и анализировать данные пользователей.", ("SQL",))
        self.headhunter = SimpleNamespace(
            vacancy=AsyncMock(return_value=vacancy), search=AsyncMock(return_value=[vacancy]),
        )
        settings = SimpleNamespace(
            telegram_token=TOKEN, public_access=False, allowed_user_ids={11, 22}, provider="openai",
        )
        app = create_web_app(settings, self.service, self.headhunter, "AnalystMockBot")
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def act(self, action, user_id=11, expected_status=200, **values):
        response = await self.client.post("/api/training", json={
            "init_data": signed_data(user_id), "action": action, **values,
        })
        payload = await response.json()
        self.assertEqual(response.status, expected_status, payload.get("error"))
        return payload["profile"]

    async def test_completes_five_questions_and_reviews_inside_webapp(self):
        profile = await self.act("start", topic="Смешанная тренировка")
        session = profile["training"]["active"]
        self.assertEqual(session["position"], 0)
        self.assertEqual(session["total"], 5)
        self.assertNotIn("reference_answer", session)
        self.assertNotIn("criteria", session)
        session_id = session["id"]
        for position in range(5):
            profile = await self.act("answer", session_id=session_id, position=position, text="Медиана устойчива.")
            report = profile["training"]["report"]
            self.assertIn("8/10", report["body"])
            self.assertEqual(report["answer"], "Медиана устойчива.")
            if position < 4:
                self.assertTrue(profile["training"]["active"]["awaiting_next"])
                profile = await self.act("next", session_id=session_id, position=position)
                self.assertEqual(profile["training"]["active"]["position"], position + 1)

        self.assertIsNone(profile["training"]["active"])
        self.assertEqual(profile["completed"], 1)
        self.assertEqual(profile["history"][0]["status"], "completed")
        summary = profile["training"]["summary"]
        self.assertEqual(summary["id"], session_id)
        self.assertEqual((summary["answered"], summary["graded"], summary["average"]), (5, 5, 8))
        profile = await self.act("review", answer_id=report["id"])
        self.assertIn("Баллы подтверждены", profile["training"]["report"]["body"])
        self.assertFalse(profile["training"]["report"]["can_review"])
        self.assertEqual(self.trainer.grade.await_count, 5)
        self.trainer.review.assert_awaited_once()

    async def test_summary_excludes_disputed_scores_and_updates_after_review(self):
        source = self.trainer.generate.return_value.questions
        topics = ["Статистика", "Статистика", "SQL", "Статистика", "A/B-тесты"]
        quiz = Quiz(questions=[
            question.model_copy(update={"topic": topic}) for question, topic in zip(source, topics, strict=True)
        ])
        session = self.store.create(11, "Смешанная тренировка", quiz)
        baseline = self.trainer.grade.return_value
        strong = baseline.model_copy(update={"correctness": 5, "completeness": 3, "clarity": 2})
        error = "Не указан объём выборки."
        grades = [
            baseline.model_copy(update={"correctness": 2, "completeness": 2, "errors": [error, error]}),
            baseline.model_copy(update={"correctness": 3, "completeness": 2, "errors": [error.lower().rstrip(".")]}),
            strong,
            baseline.model_copy(update={"uncertain": True, "errors": [error]}),
            baseline.model_copy(update={"errors": [error]}),
        ]
        for position, feedback in enumerate(grades):
            self.store.save_answer(session, position + 1, "Ответ пользователя.", feedback)
            if position + 1 < len(grades):
                session = self.store.next_question(11)
        self.store.flag_latest(11)

        async def overview(user_id=11):
            response = await self.client.post("/api/overview", data=signed_data(user_id))
            self.assertEqual(response.status, 200)
            return (await response.json())["training"]["summary"]

        summary = await overview()
        self.assertEqual((summary["answered"], summary["graded"], summary["average"]), (5, 3, 7))
        self.assertEqual(summary["next_topic"], {"name": "Статистика", "count": 2, "average": 5.5})
        self.assertEqual(summary["repeated_errors"], [{"text": error, "count": 2}])
        self.assertEqual([row["score"] for row in summary["questions"]], [5, 6, 10, None, None])
        self.assertEqual(summary["losses"], [
            {"name": name, "count": 2} for name in ("Правильность", "Полнота", "Понятность")
        ])
        self.assertIsNone(await overview(22))

        answer = self.store.latest_answer(11)
        self.store.save_review(11, answer.id, ReviewOutcome(
            original=answer.feedback,
            independent=IndependentReview(**strong.model_dump(exclude={"mode"}), reason="Критерии выполнены."),
            accepted=strong, reason="Критерии выполнены.", trigger="user",
        ))
        updated = await overview()
        self.assertEqual((updated["graded"], updated["average"]), (4, 7.75))
        self.assertEqual(updated["questions"][-1]["score"], 10)
        profile = await self.act("select_role", role="backend")
        self.assertIsNone(profile["training"]["summary"])

    async def test_three_question_session_can_resume_and_repeated_answers_are_not_regraded(self):
        quiz = Quiz(questions=self.trainer.generate.return_value.questions[:3])
        session = self.store.create(11, "Статистика", quiz)
        response = await self.client.post("/api/overview", data=signed_data())
        profile = await response.json()
        self.assertEqual(profile["training"]["active"]["id"], session.id)
        self.assertEqual(profile["training"]["active"]["total"], 3)

        async def answer():
            response = await self.client.post("/api/training", json={
                "init_data": signed_data(), "action": "answer", "session_id": session.id,
                "position": 0, "text": "Медиана устойчива.",
            })
            await response.read()
            return response.status

        self.assertCountEqual(await asyncio.gather(answer(), answer()), [200, 409])
        self.trainer.grade.assert_awaited_once()
        profile = await self.act("cancel", session_id=session.id, position=0)
        self.assertIsNone(profile["training"]["active"])
        self.assertEqual(profile["history"][0]["status"], "cancelled")
        self.assertEqual(profile["answers"], 1)

    async def test_another_user_or_unsigned_request_cannot_change_session(self):
        session = await self.service.start(11, "Статистика")
        profile = await self.act("cancel", user_id=22, expected_status=409, session_id=session.id, position=0)
        self.assertEqual(profile["history"], [])
        self.assertIsNone(profile["training"]["active"])
        no_auth = await self.client.post("/api/training", json={"action": "cancel", "session_id": session.id, "position": 0})
        self.assertEqual(no_auth.status, 401)
        self.assertEqual(self.store.active(11).id, session.id)

    async def test_starts_by_topic_and_from_vacancy_text_or_card(self):
        for command in (
            {"action": "start", "topic": "Статистика"},
            {"action": "start", "topic": "По вакансии",
             "text": "Собирать данные для еженедельных отчётов и анализировать продуктовые метрики."},
            {"action": "start_vacancy", "vacancy_id": "12345"},
        ):
            profile = await self.act(**command)
            active = profile["training"]["active"]
            self.assertEqual(active["label"], command.get("topic", "По вакансии"))
            await self.act("cancel", session_id=active["id"], position=0)
        self.headhunter.vacancy.assert_awaited_once_with("12345", role=DEFAULT_ROLE)

    async def test_backend_training_tracks_progress_under_selected_role(self):
        session = await self.service.start(11, "Статистика")
        await self.service.answer(11, 1, "Медиана устойчива.")
        active = await self.act("select_role", role="backend", expected_status=422)
        self.assertEqual(active["role"], DEFAULT_ROLE)
        await self.act("cancel", session_id=session.id, position=0)

        profile = await self.act("select_role", role="backend")
        self.assertEqual(profile["role"], "backend")
        self.assertEqual(profile["history"], [])
        self.assertIsNone(profile["training"]["report"])
        self.assertIn("HTTP и API", profile["training"]["modes"])
        self.assertNotIn("Статистика", profile["training"]["modes"])
        await self.act("start", topic="Статистика", expected_status=422)
        await self.act("start", topic="Смешанная тренировка", expected_status=503)
        self.assertIsNone(self.store.active(11))

        self.trainer.generate.return_value = Quiz(questions=[Question(
            topic="HTTP и API",
            prompt=f"Вопрос {index + 1}. Когда сервер возвращает HTTP 404?",
            reference_answer="Ресурс с таким идентификатором отсутствует.",
            criteria=["Объяснить отсутствие ресурса", "Отличить от ошибки сервера"],
        ) for index in range(5)])
        profile = await self.act("start", topic="HTTP и API", role="backend")
        session_id = profile["training"]["active"]["id"]
        self.assertEqual(self.trainer.generate.await_args.kwargs["role"], "backend")
        for position in range(5):
            profile = await self.act("answer", session_id=session_id, position=position, text="Ресурс не найден.")
            if position < 4:
                await self.act("next", session_id=session_id, position=position)

        self.assertEqual(self.trainer.grade.await_args.kwargs["role"], "backend")
        self.assertEqual(profile["completed"], 1)
        self.assertEqual(profile["history"][0]["id"], session_id)
        self.assertEqual(profile["topics"][0]["state"], "confirmed")
        report_id = profile["training"]["report"]["id"]
        await self.act("review", answer_id=report_id)
        self.assertEqual(self.trainer.review.await_args.kwargs["role"], "backend")
        profile = await self.act("select_role", role=DEFAULT_ROLE)
        self.assertEqual(profile["answers"], 1)
        self.assertEqual(profile["history"][0]["id"], session.id)
        self.assertEqual(profile["training"]["report"]["topic"], "Статистика")

    async def test_vacancy_search_is_cached_by_role_and_rejects_stale_card(self):
        backend = Vacancy("56789", "Junior Backend-разработчик", "Команда", "Москва",
                          "Создавать HTTP API, работать с данными и писать тесты.", ("HTTP и API",))
        self.headhunter.search.side_effect = [[self.headhunter.vacancy.return_value], [backend]]

        async def vacancy_ids(role, expected_status=200):
            response = await self.client.post(f"/api/vacancies?scope=all&role={role}", data=signed_data())
            self.assertEqual(response.status, expected_status)
            return [item["id"] for item in (await response.json()).get("items", [])]

        self.assertEqual(await vacancy_ids(DEFAULT_ROLE), ["12345"])
        await self.act("select_role", role="backend")
        self.assertEqual(await vacancy_ids("backend"), ["56789"])
        self.assertEqual(await vacancy_ids("backend"), ["56789"])
        self.assertEqual(await vacancy_ids(DEFAULT_ROLE, 409), [])
        await self.act("start_vacancy", vacancy_id="12345", role=DEFAULT_ROLE, expected_status=409)
        self.headhunter.vacancy.assert_not_awaited()
        self.assertEqual(self.headhunter.search.await_count, 2)

    async def test_manual_qa_vacancy_opens_qa_training_and_saves_progress(self):
        vacancy = Vacancy(
            "67890", "Manual QA Engineer (Backend, Junior)", "Команда", "Москва",
            "Проверять API, применять техники тест-дизайна и составлять баг-репорты при обнаружении ошибок.",
            ("Тестирование API", "Тест-дизайн", "Баг-репорты"),
        )
        self.headhunter.search.return_value = [vacancy]
        self.headhunter.vacancy.return_value = vacancy
        self.trainer.generate.return_value = Quiz(questions=[
            Question(
                topic="Тестирование API",
                prompt=prompt,
                reference_answer="Отправить запрос и проверить статус, структуру и корректность ответа.",
                criteria=["Описать входные данные", "Указать ожидаемый результат проверки"],
            ) for prompt in (
                "Как проверить GET-запрос для существующего ресурса?",
                "Как проверить POST-запрос без обязательного поля?",
                "Как проверить обработку запроса с неизвестным идентификатором?",
                "Какие проверки нужны для верхней границы лимита пагинации?",
                "Как проверить тело ответа при недопустимом значении поля статуса?",
            )
        ])

        profile = await self.act("select_role", role="qa")
        self.assertEqual(profile["role"], "qa")
        self.assertIn("Тест-дизайн", profile["training"]["modes"])
        self.assertIn("Баг-репорты", profile["training"]["modes"])
        self.assertNotIn("HTTP и API", profile["training"]["modes"])
        response = await self.client.post("/api/vacancies?scope=all&role=qa", data=signed_data())
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["items"][0]["id"], vacancy.id)
        self.headhunter.search.assert_awaited_once_with(None, False, role="qa")

        profile = await self.act("start_vacancy", vacancy_id=vacancy.id, role="qa")
        active = profile["training"]["active"]
        session_id = active["id"]
        self.assertEqual(active["topic"], "Тестирование API")
        self.headhunter.vacancy.assert_awaited_once_with(vacancy.id, role="qa")
        self.assertEqual(self.trainer.generate.await_args.kwargs["role"], "qa")
        self.assertIn(vacancy.title, self.trainer.generate.await_args.args[1])

        for position in range(5):
            profile = await self.act(
                "answer", session_id=session_id, position=position, text="Проверю статус и тело ответа.",
            )
            if position < 4:
                await self.act("next", session_id=session_id, position=position)

        self.assertEqual(self.trainer.grade.await_args.kwargs["role"], "qa")
        self.assertEqual(profile["completed"], 1)
        states = {topic["name"]: topic["state"] for topic in profile["topics"]}
        self.assertEqual(states["Тестирование API"], "confirmed")
        self.assertEqual(profile["history"][0]["id"], session_id)
        profile = await self.act("select_role", role="backend")
        self.assertEqual(profile["history"], [])

    async def test_skill_practice_completes_ten_questions_with_legacy_web_history(self):
        short_quiz = self.trainer.generate.return_value
        legacy = self.store.create(11, "Статистика", Quiz(questions=short_quiz.questions[:3]))
        legacy_id = legacy.id
        for position in range(3):
            self.store.save_answer(
                legacy, -(legacy_id * 3 + position + 1), "Старый ответ.", self.trainer.grade.return_value,
            )
            if position < 2:
                legacy = self.store.next_question(11)

        second_batch = Quiz(questions=[
            short_quiz.questions[0].model_copy(update={"prompt": f"Задание {index + 6}. Когда использовать медиану?"})
            for index in range(5)
        ])
        self.trainer.generate.side_effect = [short_quiz, second_batch]
        profile = await self.act("start", topic="Статистика", question_count=10)
        session_id = profile["training"]["active"]["id"]
        self.assertEqual(self.trainer.generate.await_count, 2)
        recent = self.trainer.generate.await_args.args[2]
        self.assertEqual(recent[-5:], [question.prompt for question in short_quiz.questions])

        for position in range(10):
            active = profile["training"]["active"]
            self.assertEqual((active["position"], active["total"], active["topic"]), (position, 10, "Статистика"))
            profile = await self.act("answer", session_id=session_id, position=position, text="Медиана устойчива.")
            if position == 7:
                await self.act(
                    "answer", session_id=session_id, position=position, text="Медиана устойчива.", expected_status=409,
                )
            if position < 9:
                profile = await self.act("next", session_id=session_id, position=position)

        self.assertIsNone(profile["training"]["active"])
        self.assertEqual(self.trainer.grade.await_count, 10)
        self.assertEqual(profile["completed"], 2)
        self.assertEqual([(row["answered"], row["total"]) for row in profile["history"]], [(10, 10), (3, 3)])
        self.assertEqual(len(profile["training"]["summary"]["questions"]), 10)

    async def test_skills_and_sql_results_follow_selected_role(self):
        analyst_quiz = make_sql_quiz([])
        previous = self.store.create(11, "SQL", analyst_quiz)
        self.store.save_answer(previous, 42, "Мой SQL-ответ.", self.trainer.grade.return_value)
        self.store.cancel(11)

        profile = await self.act("select_role", role="qa")
        counts = {topic["name"]: topic["count"] for topic in profile["topics"]}
        self.assertEqual(counts, {"Тест-дизайн": 0, "Тестирование API": 0, "Баг-репорты": 0, "SQL": 0})
        await self.act("start", topic="Статистика", question_count=10, expected_status=422)
        await self.act("start", topic="Смешанная тренировка", question_count=10, expected_status=422)
        self.trainer.generate.assert_not_awaited()

        self.service.question_banks["SQL"] = make_sql_quiz
        profile = await self.act("start", topic="SQL", question_count=10)
        active = profile["training"]["active"]
        self.assertEqual((active["topic"], active["total"]), ("SQL", 10))
        quiz = self.store.active(11).quiz
        self.assertEqual(len({question.prompt for question in quiz.questions}), 10)
        self.trainer.generate.assert_not_awaited()
        await self.act("cancel", session_id=active["id"], position=0)

        profile = await self.act("select_role", role=DEFAULT_ROLE)
        counts = {topic["name"]: topic["count"] for topic in profile["topics"]}
        self.assertEqual(counts, {"SQL": 1, "Статистика": 0, "A/B-тесты": 0, "Продуктовые метрики": 0})

    async def test_skill_practice_refuses_wrong_question_count_or_topic(self):
        valid = self.trainer.generate.return_value
        self.trainer.generate.side_effect = [valid, Quiz(questions=valid.questions[:3])]
        await self.act("start", topic="Статистика", question_count=10, expected_status=503)
        other_topic = Quiz(questions=[
            valid.questions[0].model_copy(update={
                "topic": "A/B-тесты", "prompt": f"Задание {index + 6}. Проверь эксперимент.",
            })
            for index in range(5)
        ])
        self.trainer.generate.side_effect = [valid, other_topic]
        await self.act("start", topic="Статистика", question_count=10, expected_status=503)
        self.assertIsNone(self.store.active(11))
